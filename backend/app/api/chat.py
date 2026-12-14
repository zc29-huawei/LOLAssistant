from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.api.deps import AppServices

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/chat", tags=["LangGraph Hextech Advisor"])


class AskRequest(BaseModel):
    query: str


@router.post("/ask")
def ask_advisor(payload: AskRequest, request: Request):
    query = payload.query.strip()
    if not query:
        raise HTTPException(status_code=400, detail="提问内容不能为空。")

    services: AppServices = request.app.state.services
    logger.info("[Chat] 开始执行 LangGraph 问答 | query=%s", query)
    try:
        result = services.rag_graph.invoke({"user_query": query})
    except Exception as exc:
        logger.exception("[Chat] LangGraph 问答执行异常 | query=%s", query)
        raise HTTPException(status_code=500, detail=f"问答执行失败: {exc}") from exc

    logger.info(
        "[Chat] LangGraph 问答完成 | route=%s | citations=%d | total=%dms | trace_id=%s",
        result.get("route_decision"),
        len(result.get("citations") or []),
        result.get("total_latency_ms", 0),
        result.get("trace_id"),
    )

    return {
        "trace_id": result.get("trace_id"),
        "user_query": query,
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
            "rerank_threshold": services.settings.rerank_score_threshold,
        },
    }
