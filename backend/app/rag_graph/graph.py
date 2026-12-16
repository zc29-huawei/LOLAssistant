from __future__ import annotations

from langgraph.graph import END, START, StateGraph
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.db.qdrant_store import QdrantStore
from app.models.bge_embedder import EmbedderProtocol
from app.models.bge_reranker import RerankerProtocol
from app.models.llm_client import LLMClientProtocol
from app.rag_graph.nodes import RAGGraphNodes
from app.rag_graph.state import RAGGraphState


def build_rag_graph(
    session_factory: sessionmaker[Session],
    qdrant_store: QdrantStore,
    embedder: EmbedderProtocol,
    reranker: RerankerProtocol,
    llm_client: LLMClientProtocol,
    settings: Settings,
    nodes: RAGGraphNodes | None = None,
):
    nodes = nodes or RAGGraphNodes(
        session_factory=session_factory,
        qdrant_store=qdrant_store,
        embedder=embedder,
        reranker=reranker,
        llm_client=llm_client,
        settings=settings,
    )

    builder = StateGraph(RAGGraphState)
    builder.add_node("analyze_query", nodes.analyze_query)
    builder.add_node("retrieve_children", nodes.retrieve_children)
    builder.add_node("fetch_parents", nodes.fetch_parents)
    builder.add_node("rerank_parents", nodes.rerank_parents)
    builder.add_node("rewrite_query", nodes.rewrite_query)
    builder.add_node("generate_advice", nodes.generate_advice)
    builder.add_node("generate_fallback", nodes.generate_fallback)
    builder.add_node("persist_trace", nodes.persist_trace)

    builder.add_edge(START, "analyze_query")
    builder.add_edge("analyze_query", "retrieve_children")
    builder.add_edge("retrieve_children", "fetch_parents")
    builder.add_edge("fetch_parents", "rerank_parents")

    builder.add_conditional_edges(
        "rerank_parents",
        nodes.route_after_rerank,
        {
            "generate_advice": "generate_advice",
            "rewrite_query": "rewrite_query",
            "generate_fallback": "generate_fallback",
        },
    )
    builder.add_conditional_edges(
        "rewrite_query",
        nodes.route_after_rewrite,
        {
            "retrieve_children": "retrieve_children",
            "generate_advice": "generate_advice",
            "generate_fallback": "generate_fallback",
        },
    )
    builder.add_edge("generate_advice", "persist_trace")
    builder.add_edge("generate_fallback", "persist_trace")
    builder.add_edge("persist_trace", END)

    return builder.compile()


def build_retrieval_graph(nodes: RAGGraphNodes):
    """Compile the pre-generation subgraph (query analysis -> hybrid search -> rerank -> optional retry)."""
    builder = StateGraph(RAGGraphState)
    builder.add_node("analyze_query", nodes.analyze_query)
    builder.add_node("retrieve_children", nodes.retrieve_children)
    builder.add_node("fetch_parents", nodes.fetch_parents)
    builder.add_node("rerank_parents", nodes.rerank_parents)
    builder.add_node("rewrite_query", nodes.rewrite_query)

    builder.add_edge(START, "analyze_query")
    builder.add_edge("analyze_query", "retrieve_children")
    builder.add_edge("retrieve_children", "fetch_parents")
    builder.add_edge("fetch_parents", "rerank_parents")

    builder.add_conditional_edges(
        "rerank_parents",
        nodes.route_after_rerank,
        {
            "generate_advice": END,
            "rewrite_query": "rewrite_query",
            "generate_fallback": END,
        },
    )
    builder.add_conditional_edges(
        "rewrite_query",
        nodes.route_after_rewrite,
        {
            "retrieve_children": "retrieve_children",
            "generate_advice": END,
            "generate_fallback": END,
        },
    )

    return builder.compile()
