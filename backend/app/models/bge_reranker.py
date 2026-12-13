from __future__ import annotations

import logging
from typing import Protocol

from app.config import Settings, get_settings
from app.models.bge_embedder import resolve_device

logger = logging.getLogger(__name__)


class RerankerProtocol(Protocol):
    def rerank(self, query: str, passages: list[str]) -> list[float]: ...


class BGEReranker:
    """Lazy wrapper around local BAAI/bge-reranker-v2-m3 with normalized [0, 1] relevance scores."""

    def __init__(self, settings: Settings | None = None):
        self.settings = settings or get_settings()
        self._model = None

    def _load(self):
        if self._model is not None:
            return self._model
        try:
            from FlagEmbedding import FlagReranker
        except ImportError as exc:
            raise RuntimeError(
                "未安装 FlagEmbedding / PyTorch，请先运行 backend\\scripts\\install_gpu_models.ps1 安装本地 Reranker 依赖。"
            ) from exc

        device, cuda_ok = resolve_device(self.settings.model_device)
        use_fp16 = bool(self.settings.model_use_fp16 and cuda_ok)
        logger.info("Loading reranker model %s on %s ...", self.settings.reranker_model, device)
        self._model = FlagReranker(
            self.settings.reranker_model,
            use_fp16=use_fp16,
            device=device,
        )
        return self._model

    def rerank(self, query: str, passages: list[str]) -> list[float]:
        if not passages:
            return []
        model = self._load()
        pairs = [[query, passage] for passage in passages]
        raw_scores = model.compute_score(pairs, normalize=True)

        # FlagReranker returns a scalar float when given a single pair, and a list otherwise
        if isinstance(raw_scores, (int, float)):
            return [float(raw_scores)]
        return [float(score) for score in raw_scores]
