from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app.api.chat import router as chat_router
from app.api.deps import AppServices, create_services
from app.api.documents import router as documents_router
from app.api.extractor import router as extractor_router
from app.api.traces import router as traces_router
from app.config import Settings, get_settings
from app.db.models import Base
from app.db.qdrant_store import QdrantStore
from app.db.session import configure_database, get_engine
from app.models.bge_embedder import BGEEmbedder, EmbedderProtocol
from app.models.bge_reranker import BGEReranker, RerankerProtocol
from app.models.llm_client import LLMClient, LLMClientProtocol

logger = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    qdrant_store: QdrantStore | None = None,
    embedder: EmbedderProtocol | None = None,
    reranker: RerankerProtocol | None = None,
    llm_client: LLMClientProtocol | None = None,
) -> FastAPI:
    cfg = settings or get_settings()
    cfg.ensure_data_dirs()

    session_factory = configure_database(cfg.database_url)
    store = qdrant_store or QdrantStore(settings=cfg)
    emb = embedder or BGEEmbedder(settings=cfg)
    rr = reranker or BGEReranker(settings=cfg)
    llm = llm_client or LLMClient(settings=cfg)

    services = create_services(
        settings=cfg,
        session_factory=session_factory,
        qdrant_store=store,
        embedder=emb,
        reranker=rr,
        llm_client=llm,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            Base.metadata.create_all(bind=get_engine())
        except Exception as exc:
            logger.warning("Database initialization deferred/failed on startup: %s", exc)
        try:
            store.ensure_collection()
        except Exception as exc:
            logger.warning("Qdrant collection initialization deferred/failed on startup: %s", exc)
        yield

    app = FastAPI(
        title="LOLassistent — 海克斯大乱斗 RAG 决策助手",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.services = services

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(extractor_router)
    app.include_router(documents_router)
    app.include_router(chat_router)
    app.include_router(traces_router)

    @app.get("/api/health", tags=["System"])
    def health():
        svc: AppServices = app.state.services
        db_ok = False
        db_error = None
        try:
            with svc.session_factory() as db:
                db.execute(text("SELECT 1"))
            db_ok = True
        except Exception as exc:
            db_error = str(exc)

        qdrant_status = svc.qdrant_store.health_check()
        return {
            "status": "ok" if (db_ok and qdrant_status.get("ok")) else "degraded",
            "database": {
                "ok": db_ok,
                "dialect": svc.session_factory.kw["bind"].dialect.name,
                "error": db_error,
            },
            "qdrant": qdrant_status,
            "models": {
                "embedding_model": svc.settings.embedding_model,
                "reranker_model": svc.settings.reranker_model,
                "device": svc.embedder.device_info(),
                "llm_model": svc.settings.llm_model,
                "llm_configured": svc.llm_client.is_configured(),
            },
        }

    # Serve built frontend automatically when frontend/dist exists
    frontend_dist = cfg.project_root / "frontend" / "dist"
    assets_dir = frontend_dist / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="frontend-assets")

    index_html = frontend_dist / "index.html"
    if index_html.is_file():
        @app.get("/", include_in_schema=False)
        def serve_index():
            return FileResponse(str(index_html))

    return app


app = create_app()
