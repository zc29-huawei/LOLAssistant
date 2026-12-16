from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select, text
from sqlalchemy.engine import make_url

from app.api.chat import router as chat_router
from app.api.deps import AppServices, create_services
from app.api.dictionary import router as dictionary_router
from app.api.documents import router as documents_router
from app.api.extractor import router as extractor_router
from app.api.live import router as live_router
from app.api.traces import router as traces_router
from app.config import Settings, get_settings
from app.db.models import Augment, Champion, HeroAugmentStat
from app.db.qdrant_store import QdrantStore
from app.db.session import build_engine_and_session_factory, ensure_schema_upgrades
from app.logging_config import setup_logging
from app.models.bge_embedder import BGEEmbedder, EmbedderProtocol
from app.models.bge_reranker import BGEReranker, RerankerProtocol
from app.models.llm_client import LLMClient, LLMClientProtocol

setup_logging()
logger = logging.getLogger(__name__)


def _mask_db_url(url: str) -> str:
    try:
        return make_url(url).render_as_string(hide_password=True)
    except Exception:
        return "<invalid-database-url>"


def create_app(
    settings: Settings | None = None,
    qdrant_store: QdrantStore | None = None,
    embedder: EmbedderProtocol | None = None,
    reranker: RerankerProtocol | None = None,
    llm_client: LLMClientProtocol | None = None,
    ocr_reader=None,
    live_client=None,
) -> FastAPI:
    setup_logging()
    cfg = settings or get_settings()
    cfg.ensure_data_dirs()

    engine, session_factory = build_engine_and_session_factory(cfg.database_url)
    store = qdrant_store or QdrantStore(settings=cfg)
    emb = embedder or BGEEmbedder(settings=cfg)
    rr = reranker or BGEReranker(settings=cfg)
    llm = llm_client or LLMClient(settings=cfg)

    services = create_services(
        settings=cfg,
        engine=engine,
        session_factory=session_factory,
        qdrant_store=store,
        embedder=emb,
        reranker=rr,
        llm_client=llm,
        ocr_reader=ocr_reader,
        live_client=live_client,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        logger.info("========== LOLassistent 后端启动中 ==========")
        logger.info(
            "配置概览 | DB=%s | Qdrant=%s(%s) | Device=%s | LLM=%s(已配置=%s)",
            _mask_db_url(cfg.database_url),
            cfg.qdrant_mode,
            cfg.qdrant_collection,
            emb.device_info(),
            cfg.llm_model,
            llm.is_configured(),
        )
        try:
            ensure_schema_upgrades(engine)
            logger.info("[Startup] 数据库表初始化与无损结构检查完成")
            with session_factory() as db:
                counts = services.dictionary_sync.ensure_seeded(db)
                services.entity_tagger.bump_version()
                logger.info(
                    "[Startup] 三引擎结构化词典就绪 | champions=%d | items=%d | augments=%d | stats=%d",
                    counts["champions"],
                    counts["items"],
                    counts["augments"],
                    counts["stats"],
                )
        except Exception:
            logger.exception("[Startup] 数据库初始化失败（请检查 PostgreSQL 服务是否启动）")
        try:
            store.ensure_collection()
            logger.info("[Startup] Qdrant Collection '%s' 就绪", cfg.qdrant_collection)
        except Exception:
            logger.exception("[Startup] Qdrant Collection 初始化失败（请检查 Qdrant 服务是否启动）")
        try:
            yield
        finally:
            store.close()
            engine.dispose()
            logger.info("========== LOLassistent 后端已停止 ==========")

    app = FastAPI(
        title="LOLassistent — 海克斯大乱斗 RAG 决策助手",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.services = services

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def log_requests_middleware(request: Request, call_next):
        if not request.url.path.startswith("/api"):
            return await call_next(request)
        t0 = time.perf_counter()
        query_str = f"?{request.url.query}" if request.url.query else ""
        logger.info(">>> [API START] %s %s%s", request.method, request.url.path, query_str)
        try:
            response = await call_next(request)
        except Exception:
            elapsed_ms = int((time.perf_counter() - t0) * 1000)
            logger.exception(
                "!!! [API UNHANDLED ERROR] %s %s (%dms)",
                request.method,
                request.url.path,
                elapsed_ms,
            )
            raise
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        if response.status_code >= 500:
            logger.error(
                "<<< [API ERROR] %s %s -> %d (%dms)",
                request.method,
                request.url.path,
                response.status_code,
                elapsed_ms,
            )
        elif response.status_code >= 400:
            logger.warning(
                "<<< [API WARN ] %s %s -> %d (%dms)",
                request.method,
                request.url.path,
                response.status_code,
                elapsed_ms,
            )
        else:
            logger.info(
                "<<< [API DONE ] %s %s -> %d (%dms)",
                request.method,
                request.url.path,
                response.status_code,
                elapsed_ms,
            )
        return response

    app.include_router(extractor_router)
    app.include_router(documents_router)
    app.include_router(dictionary_router)
    app.include_router(live_router)
    app.include_router(chat_router)
    app.include_router(traces_router)

    @app.get("/api/health", tags=["System"])
    def health():
        svc: AppServices = app.state.services
        db_ok = False
        db_error = None
        dict_counts = {"champions": 0, "augments": 0, "stats": 0}
        try:
            with svc.session_factory() as db:
                db.execute(text("SELECT 1"))
                dict_counts["champions"] = int(db.scalar(select(func.count(Champion.id))) or 0)
                dict_counts["augments"] = int(db.scalar(select(func.count(Augment.id))) or 0)
                dict_counts["stats"] = int(db.scalar(select(func.count(HeroAugmentStat.id))) or 0)
            db_ok = True
        except Exception as exc:
            db_error = str(exc)

        qdrant_status = svc.qdrant_store.health_check()
        return {
            "status": "ok" if (db_ok and qdrant_status.get("ok")) else "degraded",
            "database": {
                "ok": db_ok,
                "dialect": svc.engine.dialect.name,
                "error": db_error,
            },
            "qdrant": qdrant_status,
            "dictionary": dict_counts,
            "models": {
                "embedding_model": svc.settings.embedding_model,
                "reranker_model": svc.settings.reranker_model,
                "device": svc.embedder.device_info(),
                "llm_model": svc.settings.llm_model,
                "llm_fast_model": svc.settings.effective_fast_model,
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


_default_app: FastAPI | None = None


def __getattr__(name: str):
    global _default_app
    if name == "app":
        if _default_app is None:
            _default_app = create_app()
        return _default_app
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
