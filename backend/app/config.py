from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Project paths
    project_root: Path = PROJECT_ROOT

    # Cloud LLM (OpenAI-compatible)
    llm_api_key: str = ""
    llm_base_url: str = "https://api.deepseek.com/v1"
    llm_model: str = "deepseek-chat"
    # Fast model for query rewriting and "fast" answer mode; empty -> fall back to llm_model
    llm_fast_model: str = ""

    # Local answer cache (in-memory LRU + PostgreSQL persistence)
    answer_cache_enabled: bool = True
    answer_cache_lru_size: int = 512

    # PostgreSQL 16
    database_url: str = "postgresql+psycopg://hextech:hextech123@localhost:5432/hextech_rag"

    # Qdrant
    qdrant_mode: Literal["server", "local", "memory"] = "server"
    qdrant_url: str = "http://localhost:6333"
    qdrant_local_path: str = "./storage/qdrant"
    qdrant_collection: str = "hextech_children"
    embedding_dim: int = 1024

    # Local BGE models
    embedding_model: str = "BAAI/bge-m3"
    reranker_model: str = "BAAI/bge-reranker-v2-m3"
    model_device: str = "auto"
    model_use_fp16: bool = True

    # Chunking & retrieval defaults
    default_parent_chunk_size: int = 800
    default_parent_chunk_overlap: int = 100
    default_child_chunk_size: int = 200
    default_child_chunk_overlap: int = 30
    retrieve_child_top_k: int = 20
    rerank_parent_top_k: int = 4
    rerank_score_threshold: float = 0.35

    # Safety & size limits
    max_upload_size_bytes: int = 30 * 1024 * 1024
    max_webpage_size_bytes: int = 10 * 1024 * 1024

    @property
    def effective_fast_model(self) -> str:
        return (self.llm_fast_model or "").strip() or self.llm_model

    @property
    def data_dir(self) -> Path:
        return self.project_root / "data"

    @property
    def seed_docs_dir(self) -> Path:
        return self.data_dir / "seed_docs"

    @property
    def extracted_urls_dir(self) -> Path:
        return self.data_dir / "extracted_urls"

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def cleaned_dir(self) -> Path:
        return self.data_dir / "cleaned"

    @property
    def dictionary_snapshot_dir(self) -> Path:
        return self.data_dir / "dictionary_snapshot"

    @property
    def resolved_qdrant_local_path(self) -> Path:
        p = Path(self.qdrant_local_path)
        return p if p.is_absolute() else (self.project_root / p).resolve()

    def ensure_data_dirs(self) -> None:
        for path in (
            self.seed_docs_dir,
            self.extracted_urls_dir,
            self.uploads_dir,
            self.cleaned_dir,
            self.dictionary_snapshot_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_data_dirs()
    return settings
