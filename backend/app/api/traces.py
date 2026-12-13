from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request
from sqlalchemy import select

from app.api.deps import AppServices
from app.db.models import QueryTrace

router = APIRouter(prefix="/api/traces", tags=["Observability & Query Traces"])


@router.get("")
def list_traces(
    request: Request,
    route_decision: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
):
    services: AppServices = request.app.state.services
    with services.session_factory() as db:
        stmt = select(QueryTrace).order_by(QueryTrace.created_at.desc()).limit(limit)
        if route_decision:
            stmt = stmt.where(QueryTrace.route_decision == route_decision)
        rows = db.scalars(stmt).all()
        return {
            "traces": [
                {
                    "id": row.id,
                    "user_query": row.user_query,
                    "route_decision": row.route_decision,
                    "total_latency_ms": row.total_latency_ms,
                    "retrieved_children_count": len(row.retrieved_children or []),
                    "reranked_parents_count": len(row.reranked_parents or []),
                    "top_rerank_score": (
                        row.reranked_parents[0]["rerank_score"]
                        if row.reranked_parents
                        else None
                    ),
                    "created_at": row.created_at.isoformat() if row.created_at else None,
                }
                for row in rows
            ]
        }


@router.get("/{trace_id}")
def get_trace_detail(trace_id: str, request: Request):
    services: AppServices = request.app.state.services
    with services.session_factory() as db:
        row = db.get(QueryTrace, trace_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Trace 记录不存在。")
        return {
            "id": row.id,
            "user_query": row.user_query,
            "route_decision": row.route_decision,
            "final_answer": row.final_answer,
            "total_latency_ms": row.total_latency_ms,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "trace": {
                "rewritten_queries": row.rewritten_queries or [],
                "retrieved_children": row.retrieved_children or [],
                "recalled_parents": row.recalled_parents or [],
                "reranked_parents": row.reranked_parents or [],
                "node_timings_ms": row.node_timings_ms or {},
                "rerank_threshold": services.settings.rerank_score_threshold,
            },
        }
