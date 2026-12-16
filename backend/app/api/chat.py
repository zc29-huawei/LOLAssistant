from __future__ import annotations

import json
import logging
import time
from collections.abc import Iterator
from typing import Any, Literal

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.api.deps import AppServices
from app.cache.answer_cache import build_cache_key
from app.dictionary.ocr_matcher import match_ocr_text_to_entities

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/chat", tags=["LangGraph Hextech Advisor"])

_STAGE_LABELS = {
    "analyze_query": "Query 解析与术语规范化完成",
    "retrieve_children": "Qdrant 子块混合检索完成",
    "fetch_parents": "PG 父块关联去重完成",
    "rerank_parents": "本地 BGE 重排打分完成",
    "rewrite_query": "低分自动放宽改写完成，准备重试检索",
}


class AskRequest(BaseModel):
    query: str = ""
    answer_mode: Literal["fast", "detailed"] = "fast"
    # Optional structured match context (used by the quick-pick UI / live-game sync in later phases)
    hero: str | None = None
    candidates: list[str] = Field(default_factory=list)
    owned_augments: list[str] = Field(default_factory=list)
    enemy_profile: str = ""
    force_refresh: bool = False


class PreparedRequest(BaseModel):
    query: str
    match_context: dict[str, Any]
    cache_key: str


def _build_ask_response(
    query: str,
    answer_mode: str,
    result: dict[str, Any],
    rerank_threshold: float,
    augment_cards: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "trace_id": result.get("trace_id"),
        "user_query": query,
        "answer_mode": answer_mode,
        "route_decision": result.get("route_decision"),
        "final_answer": result.get("final_answer"),
        "citations": result.get("citations") or [],
        "total_latency_ms": result.get("total_latency_ms", 0),
        "cache_hit": False,
        "augment_cards": augment_cards or {"hero": None, "cards": []},
        "trace": {
            "rewritten_queries": result.get("rewritten_queries") or [],
            "retrieved_children": result.get("retrieved_children") or [],
            "recalled_parents": result.get("recalled_parents") or [],
            "reranked_parents": result.get("reranked_parents") or [],
            "node_timings_ms": result.get("node_timings_ms") or {},
            "rerank_threshold": rerank_threshold,
            "detected_heroes": result.get("detected_heroes") or [],
            "detected_augments": result.get("detected_augments") or [],
            "structured_facts": result.get("structured_facts") or {},
        },
    }


def _sse_event(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _prepare_request(payload: AskRequest, services: AppServices) -> PreparedRequest:
    hero_text = (payload.hero or "").strip()
    candidates = [c.strip() for c in payload.candidates if c and c.strip()]
    owned = [o.strip() for o in payload.owned_augments if o and o.strip()]
    enemy = payload.enemy_profile.strip()

    query = payload.query.strip()
    if not query and (hero_text or candidates):
        subject = hero_text or "我的英雄"
        query = (
            f"{subject}刷出{'、'.join(candidates)}，选哪个？"
            if candidates
            else f"{subject}在海克斯大乱斗里怎么选海克斯和出装？"
        )
    if not query:
        raise HTTPException(status_code=400, detail="提问内容不能为空。")

    structured = bool(hero_text or candidates)
    hero_ids: list[str] = []
    cand_ids: list[str] = []
    owned_ids: list[str] = []
    tagger = services.entity_tagger
    with services.session_factory() as db:
        if hero_text:
            hero_ids, _ = tagger.extract_entities(db, hero_text)
        if candidates:
            _, cand_ids = tagger.extract_entities(db, " ".join(candidates))
        if owned:
            _, owned_ids = tagger.extract_entities(db, " ".join(owned))

    # Unresolvable names must not collapse onto the same key: fall back to raw names.
    if structured:
        hero_key = hero_ids or ([hero_text] if hero_text else [])
        cand_key = cand_ids or candidates
    else:
        hero_key, cand_key = [], []
    cache_key = build_cache_key(
        answer_mode=payload.answer_mode,
        query=query,
        structured=structured,
        hero_ids=hero_key,
        candidate_ids=cand_key,
        owned_ids=owned_ids or owned,
        enemy_profile=enemy,
    )
    match_context = {
        "hero": hero_text,
        "candidates": candidates,
        "owned": owned,
        "enemy_profile": enemy,
    }
    return PreparedRequest(query=query, match_context=match_context, cache_key=cache_key)


def _lookup_cache(
    services: AppServices, payload: AskRequest, prepared: PreparedRequest
) -> tuple[dict[str, Any], str] | None:
    if payload.force_refresh:
        return None
    return services.answer_cache.get(prepared.cache_key)


def _maybe_store_cache(
    services: AppServices,
    payload: AskRequest,
    prepared: PreparedRequest,
    response: dict[str, Any],
) -> None:
    if not services.llm_client.is_configured():
        return  # degraded (no-LLM) summaries must never be cached as real answers
    if services.answer_cache.put(prepared.cache_key, payload.answer_mode, response):
        logger.info("[Chat][Cache] 已写入问答缓存 | key=%s | route=%s", prepared.cache_key[:12], response.get("route_decision"))


def _as_cache_hit(cached: dict[str, Any], level: str, elapsed_ms: int) -> dict[str, Any]:
    out = dict(cached)
    out["cache_hit"] = True
    out["cache_level"] = level
    out["cache_original_latency_ms"] = cached.get("total_latency_ms", 0)
    out["total_latency_ms"] = elapsed_ms
    return out


@router.post("/ask")
def ask_advisor(payload: AskRequest, request: Request):
    services: AppServices = request.app.state.services
    prepared = _prepare_request(payload, services)
    query = prepared.query

    t0 = time.perf_counter()
    cached = _lookup_cache(services, payload, prepared)
    if cached is not None:
        hit_payload, level = cached
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        logger.info(
            "[Chat][Cache] 命中问答缓存(%s) | mode=%s | key=%s | %dms",
            level,
            payload.answer_mode,
            prepared.cache_key[:12],
            elapsed_ms,
        )
        return _as_cache_hit(hit_payload, level, elapsed_ms)

    logger.info(
        "[Chat] 开始执行 LangGraph 问答 | mode=%s | query=%s",
        payload.answer_mode,
        query,
    )
    cards = services.rag_nodes.build_augment_cards(
        query=query,
        hero_text=prepared.match_context["hero"],
        candidate_texts=prepared.match_context["candidates"],
    )
    try:
        result = services.rag_graph.invoke(
            {
                "user_query": query,
                "answer_mode": payload.answer_mode,
                "match_context": prepared.match_context,
                "node_timings_ms": {"augment_cards": cards["elapsed_ms"]},
            }
        )
    except Exception as exc:
        logger.exception("[Chat] LangGraph 问答执行异常 | query=%s", query)
        raise HTTPException(status_code=500, detail=f"问答执行失败: {exc}") from exc

    logger.info(
        "[Chat] LangGraph 问答完成 | mode=%s | route=%s | citations=%d | total=%dms | trace_id=%s",
        payload.answer_mode,
        result.get("route_decision"),
        len(result.get("citations") or []),
        result.get("total_latency_ms", 0),
        result.get("trace_id"),
    )

    response = _build_ask_response(
        query=query,
        answer_mode=payload.answer_mode,
        result=result,
        rerank_threshold=services.settings.rerank_score_threshold,
        augment_cards=cards,
    )
    _maybe_store_cache(services, payload, prepared, response)
    return response


@router.post("/ask-stream")
def ask_advisor_stream(payload: AskRequest, request: Request):
    services: AppServices = request.app.state.services
    prepared = _prepare_request(payload, services)
    query = prepared.query

    def event_stream() -> Iterator[str]:
        logger.info(
            "[Chat][SSE] 开始流式 LangGraph 问答 | mode=%s | force_refresh=%s | query=%s",
            payload.answer_mode,
            payload.force_refresh,
            query,
        )
        t_req = time.perf_counter()
        try:
            # ---- Level 0: answer cache -------------------------------------------------
            cached = _lookup_cache(services, payload, prepared)
            if cached is not None:
                hit_payload, level = cached
                elapsed_ms = int((time.perf_counter() - t_req) * 1000)
                logger.info(
                    "[Chat][Cache] 命中问答缓存(%s) | mode=%s | key=%s | %dms",
                    level,
                    payload.answer_mode,
                    prepared.cache_key[:12],
                    elapsed_ms,
                )
                yield _sse_event(
                    "stage",
                    {"node": "cache", "label": f"命中本地问答缓存（{'内存' if level == 'memory' else 'PostgreSQL'}），秒回"},
                )
                yield _sse_event("augment_cards", hit_payload.get("augment_cards") or {"hero": None, "cards": []})
                yield _sse_event(
                    "citations",
                    {
                        "route_decision": hit_payload.get("route_decision"),
                        "citations": hit_payload.get("citations") or [],
                    },
                )
                yield _sse_event("delta", {"text": hit_payload.get("final_answer") or ""})
                yield _sse_event("done", _as_cache_hit(hit_payload, level, elapsed_ms))
                return

            # ---- Level 1: 50ms rule-only first-screen cards ----------------------------------
            cards = services.rag_nodes.build_augment_cards(
                query=query,
                hero_text=prepared.match_context["hero"],
                candidate_texts=prepared.match_context["candidates"],
            )
            yield _sse_event("augment_cards", cards)

            state: dict[str, Any] = {
                "user_query": query,
                "answer_mode": payload.answer_mode,
                "match_context": prepared.match_context,
                "node_timings_ms": {"augment_cards": cards["elapsed_ms"]},
            }
            yield _sse_event(
                "stage",
                {"node": "start", "label": "正在解析提问并检索知识库..."},
            )
            for update in services.retrieval_graph.stream(state, stream_mode="updates"):
                for node_name, node_output in update.items():
                    if isinstance(node_output, dict):
                        state.update(node_output)
                    yield _sse_event(
                        "stage",
                        {
                            "node": node_name,
                            "label": _STAGE_LABELS.get(node_name, f"{node_name} 完成"),
                        },
                    )

            selected = state.get("selected_parents") or []
            structured_augs = (state.get("structured_facts") or {}).get("augments") or []
            if selected or structured_augs:
                system_prompt, user_prompt, max_tokens, citations, route_decision = (
                    services.rag_nodes.prepare_advice_context(state)
                )
                yield _sse_event(
                    "citations",
                    {
                        "route_decision": route_decision,
                        "citations": citations,
                    },
                )
                gen_model = services.rag_nodes.advice_model(payload.answer_mode)
                yield _sse_event(
                    "stage",
                    {
                        "node": "generate_advice",
                        "label": (
                            f"极速实战模式生成中（{gen_model}）..."
                            if payload.answer_mode == "fast"
                            else f"详细解析模式生成中（{gen_model}）..."
                        ),
                    },
                )

                t_gen = time.perf_counter()
                parts: list[str] = []
                empty_llm_response = False
                for token in services.rag_nodes.stream_advice_tokens(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    max_tokens=max_tokens,
                    citations=citations,
                    model=gen_model,
                ):
                    if not token:
                        continue
                    parts.append(token)
                    yield _sse_event("delta", {"text": token})

                gen_ms = int((time.perf_counter() - t_gen) * 1000)
                timings = dict(state.get("node_timings_ms") or {})
                timings["generate_advice"] = gen_ms
                final_text = "".join(parts).strip()
                if not final_text:
                    empty_llm_response = True
                    final_text = (
                        "> **提示**：本次云端大模型未返回正文内容（通常为思考/推理类模型思考过程耗尽输出上限或上游接口异常）。"
                        "请点击右上角 **「强制重算」** 重试，或将 `.env` 中的 `LLM_FAST_MODEL` 切换为非思考快模型（如 `qwen-turbo` / `qwen-plus`）。"
                    )
                    yield _sse_event("delta", {"text": final_text})
                state["final_answer"] = final_text
                state["citations"] = citations
                state["route_decision"] = route_decision
                state["node_timings_ms"] = timings
            else:
                empty_llm_response = False
                fb_out = services.rag_nodes.generate_fallback(state)
                state.update(fb_out)
                yield _sse_event(
                    "citations",
                    {
                        "route_decision": state["route_decision"],
                        "citations": [],
                    },
                )
                yield _sse_event("delta", {"text": state["final_answer"]})

            trace_out = services.rag_nodes.persist_trace(state)
            state.update(trace_out)

            logger.info(
                "[Chat][SSE] 流式问答完成 | mode=%s | route=%s | citations=%d | total=%dms | trace_id=%s",
                payload.answer_mode,
                state.get("route_decision"),
                len(state.get("citations") or []),
                state.get("total_latency_ms", 0),
                state.get("trace_id"),
            )
            response = _build_ask_response(
                query=query,
                answer_mode=payload.answer_mode,
                result=state,
                rerank_threshold=services.settings.rerank_score_threshold,
                augment_cards=cards,
            )
            if not empty_llm_response:
                _maybe_store_cache(services, payload, prepared, response)
            yield _sse_event("done", response)
        except Exception as exc:
            logger.exception("[Chat][SSE] 流式问答执行异常 | query=%s", query)
            yield _sse_event("error", {"detail": f"问答执行失败: {exc}"})

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/cache/stats")
def get_cache_stats(request: Request):
    services: AppServices = request.app.state.services
    return services.answer_cache.stats()


@router.delete("/cache")
def clear_answer_cache(request: Request):
    services: AppServices = request.app.state.services
    deleted = services.answer_cache.invalidate_all("手动清空")
    return {"cleared": deleted}


_ALLOWED_OCR_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
_MAX_OCR_IMAGE_BYTES = 10 * 1024 * 1024


@router.post("/ocr-augments")
async def ocr_augments_from_screenshot(request: Request, file: UploadFile = File(...)):
    """Recognize 3 candidate Hextech augments (and hero if present) from a user-pasted screenshot."""
    services: AppServices = request.app.state.services
    filename = (file.filename or "clipboard.png").strip()
    content_type = (file.content_type or "").lower()
    suffix = ("." + filename.rsplit(".", 1)[-1].lower()) if "." in filename else ""
    if not content_type.startswith("image/") and suffix not in _ALLOWED_OCR_IMAGE_EXTS:
        raise HTTPException(status_code=400, detail="请上传或粘贴 PNG / JPG / WEBP 格式的选牌截图。")

    raw_bytes = await file.read(_MAX_OCR_IMAGE_BYTES + 1)
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="图片内容为空。")
    if len(raw_bytes) > _MAX_OCR_IMAGE_BYTES:
        raise HTTPException(status_code=413, detail="截图文件过大，请控制在 10MB 以内。")

    t0 = time.perf_counter()
    try:
        raw_text = services.ocr_reader(raw_bytes)
    except Exception as exc:
        logger.exception("[Chat][OCR] RapidOCR 识别失败 | filename=%s", filename)
        raise HTTPException(status_code=500, detail=f"截图 OCR 识别失败: {exc}") from exc

    with services.session_factory() as db:
        matched = match_ocr_text_to_entities(
            db=db,
            raw_text=raw_text,
            entity_tagger=services.entity_tagger,
            max_candidates=3,
        )
    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    logger.info(
        "[Chat][OCR] 截图识牌完成 (%dms) | 识别海克斯=%s | 识别英雄=%s",
        elapsed_ms,
        [c["name_zh"] for c in matched["candidates"]],
        matched["detected_hero"]["name_zh"] if matched["detected_hero"] else None,
    )
    return {**matched, "elapsed_ms": elapsed_ms}
