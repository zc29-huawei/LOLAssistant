from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.db.models import ChildChunk, Document, ParentChunk, QueryTrace
from app.db.qdrant_store import QdrantStore
from app.models.bge_embedder import EmbedderProtocol
from app.models.bge_reranker import RerankerProtocol
from app.models.llm_client import LLMClientProtocol
from app.rag_graph.prompts import (
    ADVICE_DETAILED_SYSTEM_PROMPT,
    ADVICE_FAST_SYSTEM_PROMPT,
    LOL_ALIAS_MAP,
    QUERY_NORMALIZE_SYSTEM,
    QUERY_RETRY_SYSTEM,
)
from app.rag_graph.state import RAGGraphState

logger = logging.getLogger(__name__)


def _norm_query(text: str) -> str:
    return " ".join((text or "").split()).lower()


def _apply_alias_expansion(query: str) -> tuple[str, list[str]]:
    expanded_terms: list[str] = []
    for alias, canonical in LOL_ALIAS_MAP.items():
        if alias in query and canonical not in query:
            expanded_terms.append(f"{alias}->{canonical}")
    if not expanded_terms:
        return query.strip(), []
    additions = " ".join(LOL_ALIAS_MAP[t.split("->")[0]] for t in expanded_terms)
    return f"{query.strip()} {additions}", expanded_terms


class RAGGraphNodes:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        qdrant_store: QdrantStore,
        embedder: EmbedderProtocol,
        reranker: RerankerProtocol,
        llm_client: LLMClientProtocol,
        settings: Settings,
    ):
        self.session_factory = session_factory
        self.qdrant_store = qdrant_store
        self.embedder = embedder
        self.reranker = reranker
        self.llm_client = llm_client
        self.settings = settings

    def analyze_query(self, state: RAGGraphState) -> dict[str, Any]:
        t0 = time.perf_counter()
        user_query = state["user_query"].strip()
        logger.info("[RAG][analyze_query] 开始解析提问 | user_query=%s", user_query)
        expanded_query, matched_aliases = _apply_alias_expansion(user_query)

        final_search_query = expanded_query
        method = "alias_rules"

        if self.llm_client.is_configured():
            try:
                llm_rewritten = self.llm_client.chat(
                    system_prompt=QUERY_NORMALIZE_SYSTEM,
                    user_prompt=f"玩家提问：{user_query}\n规则补全参考：{expanded_query}",
                    temperature=0.0,
                )
                if llm_rewritten:
                    final_search_query = llm_rewritten.splitlines()[0].strip()
                    method = "llm+alias_rules"
            except Exception as exc:
                logger.exception("[RAG][analyze_query] LLM 改写失败，降级使用规则别名扩展: %s", exc)

        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        logger.info(
            "[RAG][analyze_query] 完成 (%dms) | method=%s | search_query=%s",
            elapsed_ms,
            method,
            final_search_query,
        )
        timings = dict(state.get("node_timings_ms") or {})
        timings["analyze_query"] = elapsed_ms

        return {
            "search_query": final_search_query,
            "retry_count": 0,
            "rewritten_queries": [
                {
                    "attempt": 1,
                    "stage": "analyze_query",
                    "method": method,
                    "original": user_query,
                    "rewritten": final_search_query,
                    "matched_aliases": matched_aliases,
                }
            ],
            "node_timings_ms": timings,
        }

    def retrieve_children(self, state: RAGGraphState) -> dict[str, Any]:
        t0 = time.perf_counter()
        search_query = state["search_query"]
        logger.info(
            "[RAG][retrieve_children] 开始 Qdrant 混合检索 | attempt=%d | query=%s",
            state.get("retry_count", 0) + 1,
            search_query,
        )
        encoded = self.embedder.encode_texts([search_query])[0]

        hits = self.qdrant_store.hybrid_search_children(
            dense_vec=encoded.dense,
            sparse_indices=encoded.sparse_indices,
            sparse_values=encoded.sparse_values,
            top_k=self.settings.retrieve_child_top_k,
        )

        # Hydrate child raw/embedded snippets from PG (ready documents only)
        child_ids = [h["child_id"] for h in hits]
        child_map: dict[str, ChildChunk] = {}
        if child_ids:
            with self.session_factory() as db:
                rows = db.scalars(
                    select(ChildChunk)
                    .join(Document, ChildChunk.doc_id == Document.id)
                    .where(ChildChunk.id.in_(child_ids), Document.status == "ready")
                ).all()
                child_map = {row.id: row for row in rows}

        enriched_hits: list[dict[str, Any]] = []
        for h in hits:
            c_row = child_map.get(h["child_id"])
            if c_row is None:
                continue
            enriched_hits.append(
                {
                    "rank": len(enriched_hits) + 1,
                    "child_id": h["child_id"],
                    "parent_id": h["parent_id"],
                    "doc_id": h["doc_id"],
                    "doc_title": h["doc_title"],
                    "section_path": h["section_path"],
                    "rrf_score": h["rrf_score"],
                    "raw_content": c_row.raw_content,
                    "embedded_content": c_row.embedded_content,
                }
            )

        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        logger.info(
            "[RAG][retrieve_children] 完成 (%dms) | 命中子块=%d | Top1 RRF=%.4f",
            elapsed_ms,
            len(enriched_hits),
            enriched_hits[0]["rrf_score"] if enriched_hits else 0.0,
        )
        timings = dict(state.get("node_timings_ms") or {})
        key = (
            "retrieve_children"
            if state.get("retry_count", 0) == 0
            else f"retrieve_children_retry_{state['retry_count']}"
        )
        timings[key] = elapsed_ms

        return {
            "retrieved_children": enriched_hits,
            "node_timings_ms": timings,
        }

    def fetch_parents(self, state: RAGGraphState) -> dict[str, Any]:
        t0 = time.perf_counter()
        retrieved_children = state.get("retrieved_children") or []

        # Preserve order of first appearance (highest child RRF score) while aggregating child hits
        parent_order: list[str] = []
        parent_child_hits: dict[str, list[dict[str, Any]]] = {}
        for child in retrieved_children:
            pid = child.get("parent_id")
            if not pid:
                continue
            if pid not in parent_child_hits:
                parent_order.append(pid)
                parent_child_hits[pid] = []
            parent_child_hits[pid].append(
                {
                    "child_id": child["child_id"],
                    "rrf_score": child["rrf_score"],
                    "raw_content": child.get("raw_content", ""),
                }
            )

        recalled_parents: list[dict[str, Any]] = []
        if parent_order:
            with self.session_factory() as db:
                rows = db.execute(
                    select(ParentChunk, Document)
                    .join(Document, ParentChunk.doc_id == Document.id)
                    .where(ParentChunk.id.in_(parent_order), Document.status == "ready")
                ).all()
                row_map = {p.id: (p, d) for p, d in rows}

            for pid in parent_order:
                if pid not in row_map:
                    continue
                parent_row, doc_row = row_map[pid]
                hits_for_parent = parent_child_hits[pid]
                doc_title = (doc_row.chunk_config or {}).get("title") or doc_row.filename
                recalled_parents.append(
                    {
                        "parent_id": parent_row.id,
                        "doc_id": doc_row.id,
                        "doc_title": doc_title,
                        "filename": doc_row.filename,
                        "source_url": doc_row.source_url,
                        "section_path": parent_row.section_path,
                        "content": parent_row.content,
                        "char_count": parent_row.char_count,
                        "pre_rerank_rank": len(recalled_parents) + 1,
                        "hit_children_count": len(hits_for_parent),
                        "best_child_rrf_score": max(c["rrf_score"] for c in hits_for_parent),
                        "hit_children": hits_for_parent,
                    }
                )

        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        logger.info(
            "[RAG][fetch_parents] 完成 (%dms) | 去重召回父块=%d",
            elapsed_ms,
            len(recalled_parents),
        )
        timings = dict(state.get("node_timings_ms") or {})
        key = (
            "fetch_parents"
            if state.get("retry_count", 0) == 0
            else f"fetch_parents_retry_{state['retry_count']}"
        )
        timings[key] = elapsed_ms

        return {
            "recalled_parents": recalled_parents,
            "node_timings_ms": timings,
        }

    def rerank_parents(self, state: RAGGraphState) -> dict[str, Any]:
        t0 = time.perf_counter()
        recalled_parents = state.get("recalled_parents") or []
        user_query = state["user_query"]
        threshold = self.settings.rerank_score_threshold
        top_k = self.settings.rerank_parent_top_k

        score_cache: dict[str, float] = dict(state.get("rerank_score_cache") or {})
        reranked: list[dict[str, Any]] = []
        cache_hits = 0
        if recalled_parents:
            uncached_parents = [p for p in recalled_parents if p["parent_id"] not in score_cache]
            cache_hits = len(recalled_parents) - len(uncached_parents)
            if uncached_parents:
                passages = [p["content"] for p in uncached_parents]
                new_scores = self.reranker.rerank(user_query, passages)
                for parent, score in zip(uncached_parents, new_scores):
                    score_cache[parent["parent_id"]] = float(score)

            scored_pairs = [(p, score_cache[p["parent_id"]]) for p in recalled_parents]
            scored_pairs.sort(key=lambda pair: pair[1], reverse=True)

            for post_rank, (parent, score) in enumerate(scored_pairs, start=1):
                entry = dict(parent)
                entry["rerank_score"] = round(float(score), 4)
                entry["post_rerank_rank"] = post_rank
                entry["rank_delta"] = entry["pre_rerank_rank"] - post_rank
                entry["passed_threshold"] = bool(score >= threshold)
                reranked.append(entry)

        selected = [p for p in reranked if p["passed_threshold"]][:top_k]

        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        top_score = reranked[0]["rerank_score"] if reranked else 0.0
        logger.info(
            "[RAG][rerank_parents] 完成 (%dms) | 候选父块=%d (缓存命中=%d) | 达标入选=%d | Top1=%.4f (阈值=%.2f)",
            elapsed_ms,
            len(reranked),
            cache_hits,
            len(selected),
            top_score,
            threshold,
        )
        timings = dict(state.get("node_timings_ms") or {})
        key = (
            "rerank_parents"
            if state.get("retry_count", 0) == 0
            else f"rerank_parents_retry_{state['retry_count']}"
        )
        timings[key] = elapsed_ms

        return {
            "rerank_score_cache": score_cache,
            "reranked_parents": reranked,
            "selected_parents": selected,
            "node_timings_ms": timings,
        }

    def route_after_rerank(self, state: RAGGraphState) -> str:
        selected = state.get("selected_parents") or []
        if selected:
            logger.info("[RAG][router] 路由 -> generate_advice (达标证据=%d)", len(selected))
            return "generate_advice"
        if state.get("retry_count", 0) < 1:
            logger.warning("[RAG][router] 未命中达标证据，路由 -> rewrite_query (触发第 1 次改写重试)")
            return "rewrite_query"
        logger.warning("[RAG][router] 重试后仍无达标证据，路由 -> generate_fallback (防幻觉兜底)")
        return "generate_fallback"

    def rewrite_query(self, state: RAGGraphState) -> dict[str, Any]:
        t0 = time.perf_counter()
        user_query = state["user_query"]
        prev_query = state.get("search_query", user_query)
        retry_count = state.get("retry_count", 0) + 1

        broadened = f"海克斯大乱斗 海克斯选择 出装 {user_query}"
        method = "broaden_fallback"
        if self.llm_client.is_configured():
            try:
                rewritten = self.llm_client.chat(
                    system_prompt=QUERY_RETRY_SYSTEM,
                    user_prompt=f"原问题：{user_query}\n上次未命中的检索词：{prev_query}",
                    temperature=0.2,
                )
                if rewritten:
                    broadened = rewritten.splitlines()[0].strip()
                    method = "llm_broaden"
            except Exception as exc:
                logger.warning("LLM retry rewrite failed: %s", exc)

        history = list(state.get("rewritten_queries") or [])
        tried = {_norm_query(prev_query)}
        for item in history:
            if item.get("rewritten"):
                tried.add(_norm_query(str(item["rewritten"])))

        unchanged = (not broadened.strip()) or (_norm_query(broadened) in tried)
        history.append(
            {
                "attempt": retry_count + 1,
                "stage": "rewrite_query",
                "method": method,
                "original": prev_query,
                "rewritten": broadened,
                "skipped_duplicate": unchanged,
            }
        )

        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        timings = dict(state.get("node_timings_ms") or {})
        timings[f"rewrite_query_{retry_count}"] = elapsed_ms

        return {
            "search_query": broadened,
            "retry_count": retry_count,
            "retry_query_unchanged": unchanged,
            "rewritten_queries": history,
            "node_timings_ms": timings,
        }

    def route_after_rewrite(self, state: RAGGraphState) -> str:
        if state.get("retry_query_unchanged"):
            logger.warning(
                "[RAG][router] 改写后检索词未变化，跳过重复检索与重排 -> generate_fallback"
            )
            return "generate_fallback"
        return "retrieve_children"

    def prepare_advice_context(
        self, state: RAGGraphState
    ) -> tuple[str, str, int | None, list[dict[str, Any]], str]:
        user_query = state["user_query"]
        selected_parents = state.get("selected_parents") or []
        answer_mode = state.get("answer_mode") or "fast"

        evidence_blocks: list[str] = []
        citations: list[dict[str, Any]] = []
        for idx, p in enumerate(selected_parents, start=1):
            evidence_blocks.append(
                f"【证据 {idx}】来源文档：《{p['doc_title']}》 | 章节：{p['section_path']} | "
                f"重排得分：{p['rerank_score']:.4f}\n{p['content']}"
            )
            citations.append(
                {
                    "index": idx,
                    "parent_id": p["parent_id"],
                    "doc_id": p["doc_id"],
                    "doc_title": p["doc_title"],
                    "filename": p["filename"],
                    "source_url": p.get("source_url"),
                    "section_path": p["section_path"],
                    "rerank_score": p["rerank_score"],
                    "snippet": p["content"][:240],
                }
            )

        evidence_text = "\n\n---\n\n".join(evidence_blocks)
        user_prompt = f"玩家问题：{user_query}\n\n【知识库参考证据】\n{evidence_text}"
        if answer_mode == "detailed":
            system_prompt = ADVICE_DETAILED_SYSTEM_PROMPT
            max_tokens: int | None = None
        else:
            system_prompt = ADVICE_FAST_SYSTEM_PROMPT
            max_tokens = 900

        route_decision = (
            "retried_and_answered" if state.get("retry_count", 0) > 0 else "answered"
        )
        return system_prompt, user_prompt, max_tokens, citations, route_decision

    @staticmethod
    def _build_unconfigured_llm_summary(citations: list[dict[str, Any]]) -> str:
        summary_lines = [
            "> **提示**：尚未在 `.env` 中配置 `LLM_API_KEY`，当前已完整跑通「混合检索 → PG 父块召回 → 本地 Rerank 重排」链路，以下直接展示高分参考证据原文，配置 API Key 后将由大模型生成完整总结建议。",
            "",
        ]
        for c in citations:
            summary_lines.append(
                f"- **[{c['index']}] 《{c['doc_title']}》 · {c['section_path']}**（重排得分 `{c['rerank_score']:.4f}`）\n  {c['snippet']}..."
            )
        return "\n".join(summary_lines)

    def stream_advice_tokens(
        self,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int | None,
        citations: list[dict[str, Any]],
    ) -> Iterator[str]:
        if not self.llm_client.is_configured():
            yield self._build_unconfigured_llm_summary(citations)
            return

        stream_fn = getattr(self.llm_client, "stream_chat", None)
        if callable(stream_fn):
            if max_tokens is not None:
                yield from stream_fn(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    temperature=0.2,
                    max_tokens=max_tokens,
                )
            else:
                yield from stream_fn(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    temperature=0.2,
                )
            return

        # Fallback for mock clients implementing only synchronous chat()
        if max_tokens is not None:
            yield self.llm_client.chat(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                temperature=0.2,
                max_tokens=max_tokens,
            )
        else:
            yield self.llm_client.chat(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                temperature=0.2,
            )

    def generate_advice(self, state: RAGGraphState) -> dict[str, Any]:
        t0 = time.perf_counter()
        selected_parents = state.get("selected_parents") or []
        answer_mode = state.get("answer_mode") or "fast"
        system_prompt, user_prompt, max_tokens, citations, route_decision = (
            self.prepare_advice_context(state)
        )

        logger.info(
            "[RAG][generate_advice] 开始生成海克斯建议 | mode=%s | 证据父块=%d | llm_configured=%s",
            answer_mode,
            len(selected_parents),
            self.llm_client.is_configured(),
        )
        if self.llm_client.is_configured():
            if max_tokens is not None:
                try:
                    answer = self.llm_client.chat(
                        system_prompt=system_prompt,
                        user_prompt=user_prompt,
                        temperature=0.2,
                        max_tokens=max_tokens,
                    )
                except TypeError:
                    answer = self.llm_client.chat(
                        system_prompt=system_prompt,
                        user_prompt=user_prompt,
                        temperature=0.2,
                    )
            else:
                answer = self.llm_client.chat(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    temperature=0.2,
                )
        else:
            answer = self._build_unconfigured_llm_summary(citations)

        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        timings = dict(state.get("node_timings_ms") or {})
        timings["generate_advice"] = elapsed_ms

        return {
            "final_answer": answer,
            "citations": citations,
            "route_decision": route_decision,
            "node_timings_ms": timings,
        }

    def generate_fallback(self, state: RAGGraphState) -> dict[str, Any]:
        t0 = time.perf_counter()
        user_query = state["user_query"]
        threshold = self.settings.rerank_score_threshold
        reranked = state.get("reranked_parents") or []
        best_score = reranked[0]["rerank_score"] if reranked else 0.0

        answer = (
            f"### 知识库未命中强相关攻略（防幻觉兜底）\n\n"
            f"针对你的问题 **「{user_query}」**，系统已完成子块混合检索、父块召回、本地重排以及 1 次自动改写重试，"
            f"但知识库中最高重排相关度仅为 `{best_score:.4f}`（低于设定的可信阈值 `{threshold:.2f}`）。\n\n"
            f"为了防止编造虚假的海克斯效果或误导决策，本次不强行输出专项推荐，给你两条建议：\n"
            f"1. **通用海克斯决策原则**：优先选择能直接放大核心输出技能机制（如技能暴击、大招无敌、攻击特效联动、高额技能急速）的强化；若三选一完全不契合英雄定位，果断使用刷新。\n"
            f"2. **补充知识库语料**：请切换到顶部 **「RAG 知识库工程工作台」**，通过 URL 提取落盘或本地上传该英雄/海克斯的攻略文档（支持 MD / PDF / Word / 图片）后再提问。"
        )

        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        timings = dict(state.get("node_timings_ms") or {})
        timings["generate_fallback"] = elapsed_ms

        return {
            "final_answer": answer,
            "citations": [],
            "route_decision": "fallback_no_evidence",
            "node_timings_ms": timings,
        }

    def persist_trace(self, state: RAGGraphState) -> dict[str, Any]:
        timings = dict(state.get("node_timings_ms") or {})
        total_latency_ms = sum(int(v) for v in timings.values())

        trace = QueryTrace(
            user_query=state["user_query"],
            rewritten_queries=state.get("rewritten_queries") or [],
            retrieved_children=state.get("retrieved_children") or [],
            recalled_parents=state.get("recalled_parents") or [],
            reranked_parents=state.get("reranked_parents") or [],
            route_decision=state.get("route_decision") or "answered",
            final_answer=state.get("final_answer") or "",
            node_timings_ms=timings,
            total_latency_ms=total_latency_ms,
        )
        with self.session_factory() as db:
            db.add(trace)
            db.commit()
            db.refresh(trace)
            trace_id = trace.id

        logger.info(
            "[RAG][persist_trace] Trace 已落库 | trace_id=%s | route=%s | total=%dms",
            trace_id,
            trace.route_decision,
            total_latency_ms,
        )
        return {
            "trace_id": trace_id,
            "total_latency_ms": total_latency_ms,
        }
