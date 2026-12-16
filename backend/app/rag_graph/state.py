from __future__ import annotations

from typing import Any, Literal, TypedDict


class RAGGraphState(TypedDict, total=False):
    # Input
    user_query: str
    answer_mode: Literal["fast", "detailed"]
    match_context: dict[str, Any]

    # Query analysis & retry state
    search_query: str
    rewritten_queries: list[dict[str, Any]]
    retry_count: int
    retry_query_unchanged: bool
    detected_heroes: list[str]
    detected_augments: list[str]
    structured_facts: dict[str, Any]

    # Retrieval & parent hydration
    retrieved_children: list[dict[str, Any]]
    recalled_parents: list[dict[str, Any]]

    # Reranking & routing
    rerank_score_cache: dict[str, float]
    reranked_parents: list[dict[str, Any]]
    selected_parents: list[dict[str, Any]]
    route_decision: Literal[
        "answered", "retried_and_answered", "structured_grounded", "fallback_no_evidence"
    ]

    # Output & engineering observability
    final_answer: str
    citations: list[dict[str, Any]]
    node_timings_ms: dict[str, int]
    total_latency_ms: int
    trace_id: str
