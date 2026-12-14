from __future__ import annotations

import logging
import threading
import time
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
        self._lock = threading.Lock()

    def _load(self):
        if self._model is not None:
            return self._model
        with self._lock:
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
            t0 = time.perf_counter()
            logger.info("[Reranker] 开始加载本地重排模型 %s | device=%s ...", self.settings.reranker_model, device)
            model = FlagReranker(
                self.settings.reranker_model,
                use_fp16=use_fp16,
                device=device,
            )
            self._model = model
            logger.info(
                "[Reranker] 本地重排模型加载完成 | model=%s | elapsed=%dms",
                self.settings.reranker_model,
                int((time.perf_counter() - t0) * 1000),
            )
            return self._model

    def rerank(self, query: str, passages: list[str]) -> list[float]:
        if not passages:
            return []
        model = self._load()
        t0 = time.perf_counter()
        logger.info("[Reranker] 开始重排打分 | passages=%d", len(passages))
        pairs = [[query, passage] for passage in passages]
        raw_scores = model.compute_score(pairs, normalize=True)

        # FlagReranker returns a scalar float when given a single pair, and a list otherwise
        if isinstance(raw_scores, (int, float)):
            scores = [float(raw_scores)]
        else:
            scores = [float(score) for score in raw_scores]
        logger.info(
            "[Reranker] 重排打分完成 | passages=%d | max_score=%.4f | elapsed=%dms",
            len(passages),
            max(scores) if scores else 0.0,
            int((time.perf_counter() - t0) * 1000),
        )
        return scores
