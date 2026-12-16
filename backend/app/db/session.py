from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import Engine, create_engine, event, inspect, text
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.db.models import Base


def create_db_engine(database_url: str) -> Engine:
    connect_args: dict = {}
    if database_url.startswith("sqlite"):
        connect_args["check_same_thread"] = False

    engine = create_engine(
        database_url,
        pool_pre_ping=True,
        connect_args=connect_args,
    )

    if database_url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _set_sqlite_pragma(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return engine


def build_engine_and_session_factory(
    database_url: str,
) -> tuple[Engine, sessionmaker[Session]]:
    engine = create_db_engine(database_url)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    return engine, factory


_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def configure_database(database_url: str | None = None) -> sessionmaker[Session]:
    global _engine, _session_factory
    url = database_url or get_settings().database_url
    if _engine is not None:
        _engine.dispose()
    _engine, _session_factory = build_engine_and_session_factory(url)
    return _session_factory


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        configure_database()
    assert _engine is not None
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    global _session_factory
    if _session_factory is None:
        configure_database()
    assert _session_factory is not None
    return _session_factory


def ensure_schema_upgrades(engine: Engine) -> None:
    """Create missing tables and idempotently add new columns to pre-existing tables."""
    Base.metadata.create_all(bind=engine)
    inspector = inspect(engine)
    if inspector.has_table("documents"):
        col_names = {col["name"] for col in inspector.get_columns("documents")}
        if "patch_version" not in col_names:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE documents ADD COLUMN patch_version VARCHAR(32)"))


def init_db() -> None:
    ensure_schema_upgrades(get_engine())


def get_db() -> Generator[Session, None, None]:
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()
