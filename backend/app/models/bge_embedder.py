from __future__ import annotations

import logging
import threading
import time
import zlib
from dataclasses import dataclass
from typing import Protocol

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)


@dataclass
class EncodedVector:
    dense: list[float]
    sparse_indices: list[int]
    sparse_values: list[float]


class EmbedderProtocol(Protocol):
    def encode_texts(self, texts: list[str]) -> list[EncodedVector]: ...
    def device_info(self) -> str: ...


def resolve_device(preferred: str = "auto") -> tuple[str, bool]:
    """Return (device, cuda_available)."""
    try:
        import torch

        cuda_ok = bool(torch.cuda.is_available())
    except ImportError:
        cuda_ok = False

    if preferred == "auto":
        return ("cuda" if cuda_ok else "cpu", cuda_ok)
    if preferred.startswith("cuda") and not cuda_ok:
        logger.warning("Requested CUDA device '%s' but CUDA is unavailable; falling back to CPU.", preferred)
        return ("cpu", False)
    return (preferred, cuda_ok and preferred.startswith("cuda"))


def _convert_lexical_weights(raw_weights: dict[str, float]) -> tuple[list[int], list[float]]:
    """Convert BGEM3FlagModel lexical_weights (token_id str -> float) to deduplicated Qdrant SparseVector arrays."""
    merged: dict[int, float] = {}
    for token_key, weight in (raw_weights or {}).items():
        w = float(weight)
        if w <= 0.0:
            continue
        if isinstance(token_key, int):
            idx = token_key
        elif isinstance(token_key, str) and token_key.isdigit():
            idx = int(token_key)
        else:
            idx = zlib.crc32(str(token_key).encode("utf-8")) & 0x7FFFFFFF
        if idx < 0:
            idx = abs(idx)
        prev = merged.get(idx)
        if prev is None or w > prev:
            merged[idx] = w

    if not merged:
        return [], []
    sorted_items = sorted(merged.items(), key=lambda pair: pair[0])
    indices = [idx for idx, _ in sorted_items]
    values = [val for _, val in sorted_items]
    return indices, values


class BGEEmbedder:
    """Lazy wrapper around local BAAI/bge-m3 outputting both Dense (1024d) and Sparse lexical vectors."""

    def __init__(self, settings: Settings | None = None):
        self.settings = settings or get_settings()
        self._model = None
        self._device: str | None = None
        self._lock = threading.Lock()

    def _load(self):
        if self._model is not None:
            return self._model
        with self._lock:
            if self._model is not None:
                return self._model
            try:
                from FlagEmbedding import BGEM3FlagModel
            except ImportError as exc:
                raise RuntimeError(
                    "未安装 FlagEmbedding / PyTorch，请先运行 backend\\scripts\\install_gpu_models.ps1 安装本地 BGE 模型依赖。"
                ) from exc

            device, cuda_ok = resolve_device(self.settings.model_device)
            use_fp16 = bool(self.settings.model_use_fp16 and cuda_ok)
            device_label = f"{device} ({'fp16' if use_fp16 else 'fp32'})"
            t0 = time.perf_counter()
            logger.info("[Embedder] 开始加载本地向量模型 %s | device=%s ...", self.settings.embedding_model, device_label)
            model = BGEM3FlagModel(
                self.settings.embedding_model,
                use_fp16=use_fp16,
                device=device,
            )
            self._device = device_label
            self._model = model
            logger.info(
                "[Embedder] 本地向量模型加载完成 | model=%s | elapsed=%dms",
                self.settings.embedding_model,
                int((time.perf_counter() - t0) * 1000),
            )
            return self._model

    def device_info(self) -> str:
        if self._device:
            return self._device
        device, cuda_ok = resolve_device(self.settings.model_device)
        return f"{device} ({'fp16' if (self.settings.model_use_fp16 and cuda_ok) else 'fp32'}) [lazy]"

    def encode_texts(self, texts: list[str], batch_size: int = 16) -> list[EncodedVector]:
        if not texts:
            return []
        model = self._load()
        t0 = time.perf_counter()
        logger.info("[Embedder] 开始编码文本 | count=%d | batch_size=%d", len(texts), batch_size)
        output = model.encode(
            texts,
            batch_size=batch_size,
            max_length=1024,
            return_dense=True,
            return_sparse=True,
            return_colbert_vecs=False,
        )
        logger.info(
            "[Embedder] 向量编码完成 | count=%d | elapsed=%dms",
            len(texts),
            int((time.perf_counter() - t0) * 1000),
        )
        dense_vecs = output["dense_vecs"]
        lexical_weights = output["lexical_weights"]

        results: list[EncodedVector] = []
        for idx in range(len(texts)):
            dense_list = [float(x) for x in dense_vecs[idx].tolist()]
            s_indices, s_values = _convert_lexical_weights(lexical_weights[idx])
            results.append(
                EncodedVector(
                    dense=dense_list,
                    sparse_indices=s_indices,
                    sparse_values=s_values,
                )
            )
        return results
