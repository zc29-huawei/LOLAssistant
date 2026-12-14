from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.db.qdrant_store import QdrantStore
from app.ingestion.indexer import DocumentIndexer
from app.models.bge_embedder import EmbedderProtocol
from app.models.bge_reranker import RerankerProtocol
from app.models.llm_client import LLMClientProtocol
from app.rag_graph.graph import build_rag_graph


@dataclass
class AppServices:
    settings: Settings
    engine: Engine
    session_factory: sessionmaker[Session]
    qdrant_store: QdrantStore
    embedder: EmbedderProtocol
    reranker: RerankerProtocol
    llm_client: LLMClientProtocol
    indexer: DocumentIndexer
    rag_graph: object


def create_services(
    settings: Settings,
    engine: Engine,
    session_factory: sessionmaker[Session],
    qdrant_store: QdrantStore,
    embedder: EmbedderProtocol,
    reranker: RerankerProtocol,
    llm_client: LLMClientProtocol,
) -> AppServices:
    indexer = DocumentIndexer(
        qdrant_store=qdrant_store,
        embedder=embedder,
        settings=settings,
    )
    rag_graph = build_rag_graph(
        session_factory=session_factory,
        qdrant_store=qdrant_store,
        embedder=embedder,
        reranker=reranker,
        llm_client=llm_client,
        settings=settings,
    )
    return AppServices(
        settings=settings,
        engine=engine,
        session_factory=session_factory,
        qdrant_store=qdrant_store,
        embedder=embedder,
        reranker=reranker,
        llm_client=llm_client,
        indexer=indexer,
        rag_graph=rag_graph,
    )
