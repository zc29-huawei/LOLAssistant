from __future__ import annotations

import copy
import hashlib
import json
import logging
import threading
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import AnswerCache

logger = logging.getLogger(__name__)

CACHEABLE_ROUTES = {"answered", "retried_and_answered", "structured_grounded"}


def _norm_text(text: str) -> str:
    return " ".join((text or "").split()).lower()


def build_cache_key(
    *,
    answer_mode: str,
    query: str,
    structured: bool,
    hero_ids: list[str] | None = None,
    candidate_ids: list[str] | None = None,
    owned_ids: list[str] | None = None,
    enemy_profile: str = "",
) -> str:
    """Build a stable SHA-256 cache key.

    - Structured requests (hero + candidate augments supplied): the key ignores the candidate
      order and phrasing, and instead uses sorted entities + owned augments + enemy profile bucket.
    - Free-text requests: the key is the whitespace/case-normalised query text.
    """
    if structured:
        material: dict[str, Any] = {
            "v": 1,
            "mode": answer_mode,
            "kind": "structured",
            "heroes": sorted(set(hero_ids or [])),
            "candidates": sorted(set(candidate_ids or [])),
            "owned": sorted(set(owned_ids or [])),
            "enemy": _norm_text(enemy_profile),
        }
    else:
        material = {
            "v": 1,
            "mode": answer_mode,
            "kind": "text",
            "query": _norm_text(query),
            "owned": sorted(set(owned_ids or [])),
            "enemy": _norm_text(enemy_profile),
        }
    raw = json.dumps(material, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class AnswerCacheService:
    """Two-level answer cache: process-local LRU (L1) backed by PostgreSQL table `answer_cache` (L2)."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        enabled: bool = True,
        lru_size: int = 512,
    ):
        self.session_factory = session_factory
        self.enabled = enabled
        self.lru_size = max(1, int(lru_size))
        self._lru: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._lock = threading.Lock()

    # ---- L1 helpers -------------------------------------------------
    def _l1_get(self, key: str) -> dict[str, Any] | None:
        with self._lock:
            payload = self._lru.get(key)
            if payload is not None:
                self._lru.move_to_end(key)
            return payload

    def _l1_put(self, key: str, payload: dict[str, Any]) -> None:
        with self._lock:
            self._lru[key] = payload
            self._lru.move_to_end(key)
            while len(self._lru) > self.lru_size:
                self._lru.popitem(last=False)

    # ---- public API -------------------------------------------------
    def get(self, key: str) -> tuple[dict[str, Any], str] | None:
        """Return (payload_copy, level) where level is 'memory' or 'postgres'; None on miss."""
        if not self.enabled:
            return None
        payload = self._l1_get(key)
        if payload is not None:
            self._touch(key)
            return copy.deepcopy(payload), "memory"
        try:
            with self.session_factory() as db:
                row = db.get(AnswerCache, key)
                if row is None:
                    return None
                payload = dict(row.payload or {})
                row.hit_count = int(row.hit_count or 0) + 1
                row.last_hit_at = datetime.now(timezone.utc)
                db.commit()
        except Exception:
            logger.exception("[Cache] 读取 PG 缓存失败，按未命中处理")
            return None
        self._l1_put(key, payload)
        return copy.deepcopy(payload), "postgres"

    def _touch(self, key: str) -> None:
        try:
            with self.session_factory() as db:
                db.execute(
                    update(AnswerCache)
                    .where(AnswerCache.cache_key == key)
                    .values(
                        hit_count=AnswerCache.hit_count + 1,
                        last_hit_at=datetime.now(timezone.utc),
                    )
                )
                db.commit()
        except Exception:
            logger.debug("[Cache] 更新命中计数失败（忽略）", exc_info=True)

    def put(self, key: str, answer_mode: str, payload: dict[str, Any]) -> bool:
        """Store a response payload. Only grounded routes are cacheable."""
        if not self.enabled:
            return False
        if payload.get("route_decision") not in CACHEABLE_ROUTES:
            return False
        if not (payload.get("final_answer") or "").strip():
            return False
        stored = copy.deepcopy(payload)
        stored.pop("cache_hit", None)
        stored.pop("cache_level", None)
        try:
            with self.session_factory() as db:
                row = db.get(AnswerCache, key)
                if row is None:
                    db.add(AnswerCache(cache_key=key, answer_mode=answer_mode, payload=stored))
                else:
                    row.answer_mode = answer_mode
                    row.payload = stored
                    row.hit_count = 0
                    row.last_hit_at = None
                    row.created_at = datetime.now(timezone.utc)
                db.commit()
        except Exception:
            logger.exception("[Cache] 写入 PG 缓存失败")
            return False
        self._l1_put(key, stored)
        return True

    def invalidate_all(self, reason: str = "") -> int:
        """Drop every cached answer (called whenever knowledge base / dictionary / stats change)."""
        with self._lock:
            self._lru.clear()
        deleted = 0
        try:
            with self.session_factory() as db:
                deleted = int(db.scalar(select(func.count(AnswerCache.cache_key))) or 0)
                db.execute(delete(AnswerCache))
                db.commit()
        except Exception:
            logger.exception("[Cache] 清空 PG 缓存失败")
        logger.info("[Cache] 已清空问答缓存 | 条目=%d | 原因=%s", deleted, reason or "-")
        return deleted

    def stats(self) -> dict[str, Any]:
        with self._lock:
            l1 = len(self._lru)
        total = 0
        hits = 0
        try:
            with self.session_factory() as db:
                total = int(db.scalar(select(func.count(AnswerCache.cache_key))) or 0)
                hits = int(db.scalar(select(func.coalesce(func.sum(AnswerCache.hit_count), 0))) or 0)
        except Exception:
            logger.debug("[Cache] 统计失败", exc_info=True)
        return {"enabled": self.enabled, "memory_entries": l1, "persisted_entries": total, "total_hits": hits}
