from __future__ import annotations

import re
from dataclasses import dataclass

_BOILERPLATE_PATTERNS = [
    re.compile(r"^\s*(免责声明|版权声明|本文由.*发布|未经允许禁止转载|关注公众号|点赞投币收藏).*$", re.IGNORECASE),
    re.compile(r"^\s*[-_=~*]{6,}\s*$"),
]

_CJK_CHAR = re.compile(r"[\u4e00-\u9fff]")
_SENTENCE_END = re.compile(r"[。！？；：.!?:]$")
_STRUCTURAL_LINE = re.compile(r"^\s*(#{1,6}\s|[-*+]\s|\d+[.、)]\s|\||```|>)")


@dataclass
class CleanedDocument:
    cleaned_markdown: str
    raw_char_count: int
    cleaned_char_count: int


def clean_markdown(raw_text: str) -> CleanedDocument:
    """Clean extracted text/Markdown while preserving headings, lists, and Markdown tables."""
    raw_char_count = len(raw_text)

    # Normalize line endings & strip null/zero-width control characters
    text = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\u200b\u200c\u200d\ufeff]", "", text)

    # Remove boilerplate lines and trailing spaces
    filtered_lines: list[str] = []
    for line in text.split("\n"):
        stripped = line.rstrip()
        if any(pat.match(stripped) for pat in _BOILERPLATE_PATTERNS):
            continue
        # Collapse runs of spaces inside normal text (keep indentation for markdown lists)
        if not stripped.startswith("|") and not stripped.startswith("```"):
            stripped = re.sub(r"[ \t]{2,}", " ", stripped)
        filtered_lines.append(stripped)

    # Smoothly merge OCR-broken lines between consecutive CJK sentences
    merged_lines: list[str] = []
    in_code_block = False
    for line in filtered_lines:
        if line.strip().startswith("```"):
            in_code_block = not in_code_block
            merged_lines.append(line)
            continue

        if (
            not in_code_block
            and merged_lines
            and line.strip()
            and merged_lines[-1].strip()
            and not _STRUCTURAL_LINE.match(line)
            and not _STRUCTURAL_LINE.match(merged_lines[-1])
            and not _SENTENCE_END.search(merged_lines[-1].strip())
            and _CJK_CHAR.search(merged_lines[-1].strip()[-1])
            and _CJK_CHAR.search(line.strip()[0])
        ):
            merged_lines[-1] = merged_lines[-1].rstrip() + line.lstrip()
        else:
            merged_lines.append(line)

    cleaned = "\n".join(merged_lines)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()

    return CleanedDocument(
        cleaned_markdown=cleaned,
        raw_char_count=raw_char_count,
        cleaned_char_count=len(cleaned),
    )
