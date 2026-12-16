from __future__ import annotations

import difflib
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Augment, Champion
from app.dictionary.entity_tagger import EntityTagger

_SEP_RE = re.compile(r"[\s,，。、|｜/\\:：;；\-—_~·•\[\]()（）【】「」]+")
_NON_WORD_RE = re.compile(r"[^\u4e00-\u9fffA-Za-z0-9]+")


def _clean_text(text: str) -> str:
    return _NON_WORD_RE.sub("", text).lower()


def _extract_segments(raw_text: str) -> list[tuple[int, str, str]]:
    """Split OCR text into candidate segments with (char_pos, original, cleaned)."""
    segments: list[tuple[int, str, str]] = []
    seen: set[str] = set()
    cursor = 0
    for line in raw_text.splitlines():
        line_pos = raw_text.find(line, cursor)
        if line_pos < 0:
            line_pos = cursor
        cursor = line_pos + len(line)
        stripped = line.strip()
        if not stripped:
            continue
        # Whole line (useful when OCR inserts a space inside a 4-char augment name)
        cleaned_line = _clean_text(stripped)
        if 2 <= len(cleaned_line) <= 12 and cleaned_line not in seen:
            seen.add(cleaned_line)
            segments.append((line_pos, stripped, cleaned_line))
        # Individual tokens separated by spaces/punctuation
        token_cursor = line_pos
        for tok in _SEP_RE.split(stripped):
            tok = tok.strip()
            if not tok:
                continue
            t_pos = raw_text.find(tok, token_cursor)
            if t_pos < 0:
                t_pos = token_cursor
            token_cursor = t_pos + len(tok)
            cleaned_tok = _clean_text(tok)
            if 2 <= len(cleaned_tok) <= 12 and cleaned_tok not in seen:
                seen.add(cleaned_tok)
                segments.append((t_pos, tok, cleaned_tok))
    return segments


def match_ocr_text_to_entities(
    db: Session,
    raw_text: str,
    entity_tagger: EntityTagger,
    max_candidates: int = 3,
    fuzzy_threshold: float = 0.66,
) -> dict[str, Any]:
    """Match RapidOCR output against the official augments & champions dictionary.

    Two-stage matching:
    1. Exact / alias substring match in visual appearance order (confidence = 1.0).
    2. Fuzzy SequenceMatcher recovery for minor OCR character typos (e.g. '珠光护平' -> '珠光护手').
    """
    text = (raw_text or "").strip()
    if not text:
        return {"raw_text": "", "candidates": [], "detected_hero": None}

    augments = list(db.scalars(select(Augment)).all())
    # Map augment_id -> (pos, confidence, matched_text, Augment)
    matched: dict[str, tuple[int, float, str, Augment]] = {}

    # Stage 1: exact name_zh or alias occurrence (case-insensitive, space-tolerant per line)
    lower_raw = text.lower()
    compact_lines = [
        (m.start(), m.group(0), _clean_text(m.group(0)))
        for m in re.finditer(r"[^\r\n]+", text)
    ]

    for aug in augments:
        terms = [aug.name_zh, *(aug.aliases or [])]
        best_pos: int | None = None
        best_term = ""
        for term in terms:
            t_clean = _clean_text(str(term))
            if len(t_clean) < 2:
                continue
            pos = lower_raw.find(str(term).lower())
            if pos >= 0:
                if best_pos is None or pos < best_pos:
                    best_pos = pos
                    best_term = str(term)
            else:
                for line_pos, _orig_line, cleaned_line in compact_lines:
                    if t_clean in cleaned_line:
                        if best_pos is None or line_pos < best_pos:
                            best_pos = line_pos
                            best_term = str(term)
                        break
        if best_pos is not None:
            matched[aug.id] = (best_pos, 1.0, best_term, aug)

    # Stage 2: fuzzy typo recovery on remaining OCR segments if we have < max_candidates exact hits
    if len(matched) < max_candidates:
        segments = _extract_segments(text)
        # Skip segments that already contain an exact-matched augment name
        exact_names = [_clean_text(item[3].name_zh) for item in matched.values()]
        for pos, orig_seg, clean_seg in segments:
            if any(en and en in clean_seg for en in exact_names):
                continue
            best_aug: Augment | None = None
            best_ratio = 0.0
            for aug in augments:
                if aug.id in matched:
                    continue
                target = _clean_text(aug.name_zh)
                if len(target) < 2:
                    continue
                # Avoid comparing wildly different lengths (e.g. a 12-char sentence vs a 2-char name)
                if abs(len(clean_seg) - len(target)) > max(2, len(target) // 2):
                    continue
                ratio = difflib.SequenceMatcher(None, clean_seg, target).ratio()
                if ratio > best_ratio:
                    best_ratio = ratio
                    best_aug = aug
            if best_aug is not None and best_ratio >= fuzzy_threshold:
                prev = matched.get(best_aug.id)
                if prev is None or best_ratio > prev[1]:
                    matched[best_aug.id] = (pos, round(best_ratio, 3), orig_seg, best_aug)

    # Sort: exact/high-confidence (>=0.85) first in visual order, then remaining by confidence desc & pos
    ordered = sorted(
        matched.values(),
        key=lambda item: (0 if item[1] >= 0.85 else 1, -item[1] if item[1] < 0.85 else 0.0, item[0]),
    )[:max_candidates]

    candidates = [
        {
            "id": aug.id,
            "name_zh": aug.name_zh,
            "rarity": aug.rarity,
            "description_zh": aug.description_zh,
            "confidence": conf,
            "matched_text": matched_text,
        }
        for _pos, conf, matched_text, aug in ordered
    ]

    # Hero detection (optional if hero portrait/name appears in screenshot)
    detected_hero = None
    hero_ids, _ = entity_tagger.extract_entities(db, text)
    if hero_ids:
        champ = db.get(Champion, hero_ids[0])
        if champ is not None:
            detected_hero = {
                "id": champ.id,
                "name_zh": champ.name_zh,
                "title_zh": champ.title_zh,
                "aram_tier": champ.aram_tier,
                "aram_win_rate": champ.aram_win_rate,
            }

    return {
        "raw_text": text,
        "candidates": candidates,
        "detected_hero": detected_hero,
    }
