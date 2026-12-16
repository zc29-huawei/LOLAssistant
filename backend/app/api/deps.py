from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.cache.answer_cache import AnswerCacheService
from app.db.qdrant_store import QdrantStore
from app.dictionary.entity_tagger import EntityTagger
from app.dictionary.sync_service import DictionarySyncService
from app.ingestion.indexer import DocumentIndexer
from app.ingestion.parsers import _run_rapid_ocr
from app.live_client.service import LiveClientService
from app.models.bge_embedder import EmbedderProtocol
from app.models.bge_reranker import RerankerProtocol
from app.models.llm_client import LLMClientProtocol
from app.rag_graph.graph import build_rag_graph, build_retrieval_graph
from app.rag_graph.nodes import RAGGraphNodes


@dataclass
class AppServices:
    settings: Settings
    engine: Engine
    session_factory: sessionmaker[Session]
    qdrant_store: QdrantStore
    embedder: EmbedderProtocol
    reranker: RerankerProtocol
    llm_client: LLMClientProtocol
    entity_tagger: EntityTagger
    dictionary_sync: DictionarySyncService
    answer_cache: AnswerCacheService
    indexer: DocumentIndexer
    rag_nodes: RAGGraphNodes
    retrieval_graph: object
    rag_graph: object
    ocr_reader: Callable[[bytes], str]
    live_client: LiveClientService


def create_services(
    settings: Settings,
    engine: Engine,
    session_factory: sessionmaker[Session],
    qdrant_store: QdrantStore,
    embedder: EmbedderProtocol,
    reranker: RerankerProtocol,
    llm_client: LLMClientProtocol,
    ocr_reader: Callable[[bytes], str] | None = None,
    live_client: LiveClientService | None = None,
) -> AppServices:
    entity_tagger = EntityTagger()
    dictionary_sync = DictionarySyncService(settings=settings)
    answer_cache = AnswerCacheService(
        session_factory=session_factory,
        enabled=settings.answer_cache_enabled,
        lru_size=settings.answer_cache_lru_size,
    )
    indexer = DocumentIndexer(
        qdrant_store=qdrant_store,
        embedder=embedder,
        settings=settings,
        entity_tagger=entity_tagger,
    )
    rag_nodes = RAGGraphNodes(
        session_factory=session_factory,
        qdrant_store=qdrant_store,
        embedder=embedder,
        reranker=reranker,
        llm_client=llm_client,
        settings=settings,
        entity_tagger=entity_tagger,
    )
    retrieval_graph = build_retrieval_graph(nodes=rag_nodes)
    rag_graph = build_rag_graph(
        session_factory=session_factory,
        qdrant_store=qdrant_store,
        embedder=embedder,
        reranker=reranker,
        llm_client=llm_client,
        settings=settings,
        nodes=rag_nodes,
    )
    return AppServices(
        settings=settings,
        engine=engine,
        session_factory=session_factory,
        qdrant_store=qdrant_store,
        embedder=embedder,
        reranker=reranker,
        llm_client=llm_client,
        entity_tagger=entity_tagger,
        dictionary_sync=dictionary_sync,
        answer_cache=answer_cache,
        indexer=indexer,
        rag_nodes=rag_nodes,
        retrieval_graph=retrieval_graph,
        rag_graph=rag_graph,
        ocr_reader=ocr_reader or _run_rapid_ocr,
        live_client=live_client or LiveClientService(),
    )
