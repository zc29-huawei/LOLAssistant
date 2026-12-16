from __future__ import annotations

import json
import logging
import time
from collections.abc import Iterator
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.api.deps import AppServices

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
    query: str
    answer_mode: Literal["fast", "detailed"] = "fast"


def _build_ask_response(
    query: str,
    answer_mode: str,
    result: dict[str, Any],
    rerank_threshold: float,
) -> dict[str, Any]:
    return {
        "trace_id": result.get("trace_id"),
        "user_query": query,
        "answer_mode": answer_mode,
        "route_decision": result.get("route_decision"),
        "final_answer": result.get("final_answer"),
        "citations": result.get("citations") or [],
        "total_latency_ms": result.get("total_latency_ms", 0),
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


@router.post("/ask")
def ask_advisor(payload: AskRequest, request: Request):
    query = payload.query.strip()
    if not query:
        raise HTTPException(status_code=400, detail="提问内容不能为空。")

    services: AppServices = request.app.state.services
    logger.info(
        "[Chat] 开始执行 LangGraph 问答 | mode=%s | query=%s",
        payload.answer_mode,
        query,
    )
    try:
        result = services.rag_graph.invoke(
            {"user_query": query, "answer_mode": payload.answer_mode}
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

    return _build_ask_response(
        query=query,
        answer_mode=payload.answer_mode,
        result=result,
        rerank_threshold=services.settings.rerank_score_threshold,
    )


@router.post("/ask-stream")
def ask_advisor_stream(payload: AskRequest, request: Request):
    query = payload.query.strip()
    if not query:
        raise HTTPException(status_code=400, detail="提问内容不能为空。")

    services: AppServices = request.app.state.services

    def event_stream() -> Iterator[str]:
        logger.info(
            "[Chat][SSE] 开始流式 LangGraph 问答 | mode=%s | query=%s",
            payload.answer_mode,
            query,
        )
        state: dict[str, Any] = {
            "user_query": query,
            "answer_mode": payload.answer_mode,
        }
        try:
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
                yield _sse_event(
                    "stage",
                    {
                        "node": "generate_advice",
                        "label": (
                            "极速实战模式生成中..."
                            if payload.answer_mode == "fast"
                            else "详细解析模式生成中..."
                        ),
                    },
                )

                t_gen = time.perf_counter()
                parts: list[str] = []
                for token in services.rag_nodes.stream_advice_tokens(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    max_tokens=max_tokens,
                    citations=citations,
                ):
                    if not token:
                        continue
                    parts.append(token)
                    yield _sse_event("delta", {"text": token})

                gen_ms = int((time.perf_counter() - t_gen) * 1000)
                timings = dict(state.get("node_timings_ms") or {})
                timings["generate_advice"] = gen_ms
                state["final_answer"] = "".join(parts).strip()
                state["citations"] = citations
                state["route_decision"] = route_decision
                state["node_timings_ms"] = timings
            else:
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
            yield _sse_event(
                "done",
                _build_ask_response(
                    query=query,
                    answer_mode=payload.answer_mode,
                    result=state,
                    rerank_threshold=services.settings.rerank_score_threshold,
                ),
            )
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
