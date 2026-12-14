from __future__ import annotations

import re
from dataclasses import dataclass, field

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？；.!?\n])")


@dataclass
class _RawSection:
    stack: tuple[tuple[int, str], ...]
    section_path: str
    text: str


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


def _extract_sections(markdown_text: str) -> list[_RawSection]:
    """Parse Markdown into non-empty sections preserving heading hierarchy and ignoring headings in code fences."""
    heading_stack: list[tuple[int, str]] = []
    sections: list[_RawSection] = []
    current_heading_line: str | None = None
    body_lines: list[str] = []
    fence_char: str | None = None
    fence_len = 0

    def flush():
        nonlocal body_lines
        body = "\n".join(body_lines).strip()
        if body:
            section_text = f"{current_heading_line}\n{body}" if current_heading_line else body
            stack_snapshot = tuple(heading_stack)
            section_path = " > ".join(item[1] for item in stack_snapshot)
            sections.append(
                _RawSection(
                    stack=stack_snapshot,
                    section_path=section_path,
                    text=section_text,
                )
            )
        body_lines = []

    for line in markdown_text.split("\n"):
        fence_match = _FENCE_RE.match(line)
        if fence_match:
            marker = fence_match.group(1)
            if fence_char is None:
                fence_char = marker[0]
                fence_len = len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len:
                fence_char = None
                fence_len = 0
            body_lines.append(line)
            continue

        if fence_char is None:
            match = _HEADING_RE.match(line)
            if match:
                flush()
                level = len(match.group(1))
                title = match.group(2).strip()
                while heading_stack and heading_stack[-1][0] >= level:
                    heading_stack.pop()
                heading_stack.append((level, title))
                current_heading_line = line
                continue

        body_lines.append(line)

    flush()
    if not sections and markdown_text.strip():
        stack_snapshot = tuple(heading_stack)
        sections.append(
            _RawSection(
                stack=stack_snapshot,
                section_path=" > ".join(item[1] for item in stack_snapshot),
                text=markdown_text.strip(),
            )
        )
    return sections


def _major_group(stack: tuple[tuple[int, str], ...]) -> tuple[tuple[int, str], ...]:
    if not stack:
        return ()
    for idx, (lvl, _title) in enumerate(stack):
        if lvl >= 2:
            return stack[: idx + 1]
    return stack[:1]


def _finalize_merged_group(
    group_key: tuple[tuple[int, str], ...],
    members: list[_RawSection],
) -> tuple[str, str]:
    merged_text = "\n\n".join(m.text for m in members)
    if not group_key:
        return (members[0].section_path, merged_text)
    base_titles = [t for _, t in group_key]
    unique_subs: list[str] = []
    for m in members:
        sub = " > ".join(t for _, t in m.stack[len(group_key) :])
        if sub and sub not in unique_subs:
            unique_subs.append(sub)
    if not unique_subs:
        merged_path = " > ".join(base_titles)
    elif len(unique_subs) == 1:
        merged_path = " > ".join([*base_titles, unique_subs[0]])
    else:
        merged_path = " > ".join([*base_titles, " / ".join(unique_subs)])
    return (merged_path, merged_text)


def _merge_short_sections(sections: list[_RawSection], parent_size: int) -> list[tuple[str, str]]:
    """Aggregate short consecutive subsections under the same H1/H2 chapter up to parent_size."""
    if not sections:
        return []
    merged: list[tuple[str, str]] = []
    acc_group = _major_group(sections[0].stack)
    acc_members: list[_RawSection] = [sections[0]]
    acc_len = len(sections[0].text)

    for sec in sections[1:]:
        sec_group = _major_group(sec.stack)
        if acc_group and sec_group == acc_group and (acc_len + 2 + len(sec.text)) <= parent_size:
            acc_members.append(sec)
            acc_len += 2 + len(sec.text)
        else:
            merged.append(_finalize_merged_group(acc_group, acc_members))
            acc_group = sec_group
            acc_members = [sec]
            acc_len = len(sec.text)

    merged.append(_finalize_merged_group(acc_group, acc_members))
    return merged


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

    raw_sections = _extract_sections(markdown_text)
    sections = _merge_short_sections(raw_sections, parent_size)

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
