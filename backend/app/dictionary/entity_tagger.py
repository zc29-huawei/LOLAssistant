from __future__ import annotations

import re
import threading

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Augment, Champion

_PATCH_RE = re.compile(r"(\d+)\.(\d+)")
_ASCII_RE = re.compile(r"^[a-zA-Z0-9 _'-]+$")


def parse_patch_tuple(patch: str | None) -> tuple[int, int]:
    """Parse patch strings like '26.24', '16.24.1', 'v16.5' -> (major, minor) or (0, 0)."""
    if not patch:
        return (0, 0)
    m = _PATCH_RE.search(str(patch))
    if not m:
        return (0, 0)
    return (int(m.group(1)), int(m.group(2)))


class EntityTagger:
    """Thread-safe entity extractor matching Champions and Augments against text using PG dictionaries."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._version = 1
        self._loaded_version = 0
        self._hero_terms: list[tuple[str, str, bool]] = []  # (term, champion_id, is_ascii)
        self._aug_terms: list[tuple[str, str, bool]] = []  # (term, augment_id, is_ascii)

    def bump_version(self) -> None:
        with self._lock:
            self._version += 1

    def _ensure_loaded(self, db: Session) -> None:
        if self._loaded_version == self._version and (self._hero_terms or self._aug_terms):
            return
        with self._lock:
            if self._loaded_version == self._version and (self._hero_terms or self._aug_terms):
                return

            hero_terms: list[tuple[str, str, bool]] = []
            seen_hero: set[tuple[str, str]] = set()
            for c in db.scalars(select(Champion)).all():
                candidates = [c.name_zh, c.title_zh, c.id, c.name_en, *(c.aliases or [])]
                for term in candidates:
                    t = str(term or "").strip()
                    if len(t) < 2:
                        continue
                    key = (t.lower(), c.id)
                    if key in seen_hero:
                        continue
                    seen_hero.add(key)
                    hero_terms.append((t, c.id, bool(_ASCII_RE.match(t))))

            aug_terms: list[tuple[str, str, bool]] = []
            seen_aug: set[tuple[str, str]] = set()
            for a in db.scalars(select(Augment)).all():
                candidates = [a.name_zh, a.name_en, *(a.aliases or [])]
                for term in candidates:
                    t = str(term or "").strip()
                    if len(t) < 2:
                        continue
                    key = (t.lower(), a.id)
                    if key in seen_aug:
                        continue
                    seen_aug.add(key)
                    aug_terms.append((t, a.id, bool(_ASCII_RE.match(t))))

            self._hero_terms = hero_terms
            self._aug_terms = aug_terms
            self._loaded_version = self._version

    @staticmethod
    def _match_terms(text: str, terms: list[tuple[str, str, bool]]) -> list[str]:
        if not text:
            return []
        matched: set[str] = set()
        lower_text = text.lower()
        for term, entity_id, is_ascii in terms:
            if entity_id in matched:
                continue
            if is_ascii:
                if re.search(rf"(?<![a-z0-9]){re.escape(term.lower())}(?![a-z0-9])", lower_text):
                    matched.add(entity_id)
            else:
                if term in text:
                    matched.add(entity_id)
        return sorted(matched)

    def extract_entities(self, db: Session, text: str) -> tuple[list[str], list[str]]:
        """Return (sorted_champion_ids, sorted_augment_ids) detected in text."""
        self._ensure_loaded(db)
        return (
            self._match_terms(text, self._hero_terms),
            self._match_terms(text, self._aug_terms),
        )
