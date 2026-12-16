from __future__ import annotations

import re

from pypinyin import Style, lazy_pinyin

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_CLEAN_TEXT_RE = re.compile(r"[\s·•\-—_()（）\[\]【】《》:：,，.。!！?？/\\'\"]+")
_STAT_TAG_RE = re.compile(r"\[/?[a-zA-Z0-9_:-]+\]")
_BR_TAG_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def normalize_slug(raw: str) -> str:
    return _NON_ALNUM_RE.sub("_", (raw or "").strip().lower()).strip("_")


def to_pinyin_pair(text: str) -> tuple[str, str]:
    """Return (full_pinyin, pinyin_initials) in lowercase ASCII for fast prefix/initial search."""
    cleaned = _CLEAN_TEXT_RE.sub("", (text or "").strip())
    if not cleaned:
        return "", ""
    full = "".join(lazy_pinyin(cleaned, style=Style.NORMAL)).lower()
    initials = "".join(lazy_pinyin(cleaned, style=Style.FIRST_LETTER)).lower()
    full = _NON_ALNUM_RE.sub("", full)
    initials = _NON_ALNUM_RE.sub("", initials)
    return full, initials


def clean_effect_markup(raw: str | None) -> str:
    """Strip Riot/ARAM-Mayhem inline stat tags and HTML tags while keeping readable text."""
    if not raw:
        return ""
    text = _BR_TAG_RE.sub("\n", str(raw))
    text = _STAT_TAG_RE.sub("", text)
    text = _HTML_TAG_RE.sub("", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()
