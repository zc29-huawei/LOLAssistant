from __future__ import annotations

import re
from dataclasses import dataclass, field

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？；.!?\n])")


@dataclass
class ChildChunkDraft:
    chunk_index: int
    raw_content: str
    embedded_content: str


@dataclass
class ParentChunkDraft:
    chunk_index: int
    section_path: str
    content: str
    children: list[ChildChunkDraft] = field(default_factory=list)


def _split_text_with_overlap(text: str, max_size: int, overlap: int) -> list[str]:
    """Split text along sentence/paragraph boundaries with overlap."""
    text = text.strip()
    if not text:
        return []
    if len(text) <= max_size:
        return [text]

    raw_units = [u for u in _SENTENCE_SPLIT_RE.split(text) if u and u.strip()]
    units: list[str] = []
    for unit in raw_units:
        if len(unit) <= max_size:
            units.append(unit)
        else:
            # Hard-slice very long unit with overlap
            step = max(1, max_size - overlap)
            for start in range(0, len(unit), step):
                piece = unit[start : start + max_size].strip()
                if piece:
                    units.append(piece)

    chunks: list[str] = []
    current = ""
    for unit in units:
        candidate = f"{current}{unit}" if current else unit
        if len(candidate) <= max_size:
            current = candidate
        else:
            if current.strip():
                chunks.append(current.strip())
            if overlap > 0 and current:
                tail = current[-overlap:].lstrip()
                current = f"{tail}{unit}" if len(tail) + len(unit) <= max_size else unit
            else:
                current = unit
    if current.strip():
        chunks.append(current.strip())

    return chunks


def _extract_sections(markdown_text: str) -> list[tuple[str, str]]:
    """Parse Markdown into (section_path, section_text) blocks preserving heading hierarchy."""
    heading_stack: list[tuple[int, str]] = []
    sections: list[tuple[str, str]] = []
    buffer: list[str] = []
    current_path = ""

    def flush():
        nonlocal buffer
        body = "\n".join(buffer).strip()
        if body:
            sections.append((current_path, body))
        buffer = []

    for line in markdown_text.split("\n"):
        match = _HEADING_RE.match(line)
        if match:
            flush()
            level = len(match.group(1))
            title = match.group(2).strip()
            while heading_stack and heading_stack[-1][0] >= level:
                heading_stack.pop()
            heading_stack.append((level, title))
            current_path = " > ".join(item[1] for item in heading_stack)
            buffer.append(line)
        else:
            buffer.append(line)

    flush()
    if not sections and markdown_text.strip():
        sections.append(("", markdown_text.strip()))
    return sections


def split_parent_child(
    markdown_text: str,
    doc_title: str,
    parent_size: int = 800,
    parent_overlap: int = 100,
    child_size: int = 200,
    child_overlap: int = 30,
) -> list[ParentChunkDraft]:
    """Structure-aware Parent-Child chunking with contextual [doc_title | section_path] header injection."""
    parent_size = max(200, parent_size)
    parent_overlap = max(0, min(parent_overlap, parent_size // 2))
    child_size = max(80, min(child_size, parent_size))
    child_overlap = max(0, min(child_overlap, child_size // 2))

    sections = _extract_sections(markdown_text)

    # Merge tiny sibling sections only when they share the exact same section_path,
    # otherwise preserve section boundaries cleanly and split long sections.
    parent_drafts: list[ParentChunkDraft] = []
    parent_idx = 0

    for section_path, section_text in sections:
        parent_pieces = _split_text_with_overlap(section_text, parent_size, parent_overlap)
        for piece in parent_pieces:
            child_pieces = _split_text_with_overlap(piece, child_size, child_overlap)
            if not child_pieces:
                child_pieces = [piece]

            header = (
                f"[{doc_title} | {section_path}]"
                if section_path and section_path != doc_title
                else f"[{doc_title}]"
            )

            children: list[ChildChunkDraft] = []
            for c_idx, child_text in enumerate(child_pieces):
                raw_child = child_text.strip()
                if not raw_child:
                    continue
                children.append(
                    ChildChunkDraft(
                        chunk_index=c_idx,
                        raw_content=raw_child,
                        embedded_content=f"{header} {raw_child}",
                    )
                )

            if not children:
                continue

            parent_drafts.append(
                ParentChunkDraft(
                    chunk_index=parent_idx,
                    section_path=section_path or doc_title,
                    content=piece,
                    children=children,
                )
            )
            parent_idx += 1

    return parent_drafts
