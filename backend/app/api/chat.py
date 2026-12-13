from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.api.deps import AppServices

router = APIRouter(prefix="/api/chat", tags=["LangGraph Hextech Advisor"])


class AskRequest(BaseModel):
    query: str


@router.post("/ask")
def ask_advisor(payload: AskRequest, request: Request):
    query = payload.query.strip()
    if not query:
        raise HTTPException(status_code=400, detail="提问内容不能为空。")

    services: AppServices = request.app.state.services
    try:
        result = services.rag_graph.invoke({"user_query": query})
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"问答执行失败: {exc}") from exc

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
