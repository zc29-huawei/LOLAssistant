from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import chardet
import docx
import pymupdf
import yaml
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph

logger = logging.getLogger(__name__)

SUPPORTED_EXTENSIONS = {".md", ".txt", ".pdf", ".docx", ".png", ".jpg", ".jpeg", ".webp"}

_ocr_engine = None
_ocr_lock = threading.Lock()


@dataclass
class ParsedDocument:
    raw_text: str
    title: str
    source_url: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


def _get_ocr_engine():
    global _ocr_engine
    if _ocr_engine is not None:
        return _ocr_engine
    with _ocr_lock:
        if _ocr_engine is not None:
            return _ocr_engine
        from rapidocr_onnxruntime import RapidOCR

        _ocr_engine = RapidOCR()
        return _ocr_engine


def _run_rapid_ocr(image_input: str | bytes | Path) -> str:
    """Run local RapidOCR and merge text boxes on similar Y coordinates into readable lines."""
    ocr = _get_ocr_engine()
    result, _ = ocr(str(image_input) if isinstance(image_input, Path) else image_input)
    if not result:
        return ""

    # Each item in RapidOCR result is [box_points, text, confidence]
    positioned: list[tuple[float, float, str]] = []
    for item in result:
        box, text, _score = item[0], str(item[1]).strip(), item[2]
        if not text:
            continue
        ys = [pt[1] for pt in box]
        xs = [pt[0] for pt in box]
        y_center = sum(ys) / len(ys)
        x_left = min(xs)
        positioned.append((y_center, x_left, text))

    positioned.sort(key=lambda t: (t[0], t[1]))
    lines: list[list[tuple[float, float, str]]] = []
    y_tolerance = 18.0
    for entry in positioned:
        if not lines or abs(entry[0] - lines[-1][0][0]) > y_tolerance:
            lines.append([entry])
        else:
            lines[-1].append(entry)

    rendered_lines: list[str] = []
    for line in lines:
        line.sort(key=lambda t: t[1])
        rendered_lines.append(" ".join(seg[2] for seg in line))
    return "\n".join(rendered_lines)


def _decode_bytes(raw_bytes: bytes) -> str:
    try:
        return raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        detected = chardet.detect(raw_bytes)
        encoding = detected.get("encoding") or "gb18030"
        return raw_bytes.decode(encoding, errors="replace")


def _extract_yaml_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", text, flags=re.DOTALL)
    if not match:
        return {}, text
    try:
        meta = yaml.safe_load(match.group(1)) or {}
        if not isinstance(meta, dict):
            meta = {}
    except yaml.YAMLError:
        meta = {}
    return meta, match.group(2)


def _table_to_markdown(rows: list[list[str]]) -> str:
    clean_rows = [
        [re.sub(r"\s+", " ", (cell or "").strip()).replace("|", "\\|") for cell in row]
        for row in rows
        if any((cell or "").strip() for cell in row)
    ]
    if not clean_rows:
        return ""
    col_count = max(len(r) for r in clean_rows)
    padded = [r + [""] * (col_count - len(r)) for r in clean_rows]
    header = "| " + " | ".join(padded[0]) + " |"
    divider = "| " + " | ".join(["---"] * col_count) + " |"
    body = ["| " + " | ".join(r) + " |" for r in padded[1:]]
    return "\n".join([header, divider, *body])


def _parse_markdown_or_text(file_path: Path, original_filename: str) -> ParsedDocument:
    content = _decode_bytes(file_path.read_bytes())
    meta, body = _extract_yaml_frontmatter(content)
    title = str(meta.get("title") or "").strip()
    if not title:
        heading_match = re.search(r"^#\s+(.+)$", body, flags=re.MULTILINE)
        title = heading_match.group(1).strip() if heading_match else Path(original_filename).stem
    source_url = meta.get("source_url")
    return ParsedDocument(
        raw_text=body,
        title=title,
        source_url=str(source_url).strip() if source_url else None,
        metadata={"parser": "markdown_text", "frontmatter": meta},
    )


def _overlaps_any_table(
    b_rect: pymupdf.Rect,
    center: pymupdf.Point,
    table_entries: list[tuple[pymupdf.Rect, str]],
) -> bool:
    b_area = max(1.0, b_rect.get_area())
    for t_rect, _ in table_entries:
        if t_rect.contains(center):
            return True
        inter = b_rect & t_rect
        if not inter.is_empty and (inter.get_area() / b_area) > 0.5:
            return True
    return False


def _parse_pdf(file_path: Path, original_filename: str) -> ParsedDocument:
    pages_md: list[str] = []
    ocr_pages = 0
    with pymupdf.open(file_path) as pdf:
        page_count = len(pdf)
        for idx, page in enumerate(pdf, start=1):
            parts: list[str] = []

            table_entries: list[tuple[pymupdf.Rect, str]] = []
            try:
                finder = page.find_tables()
                for tbl in finder.tables:
                    md_tbl = tbl.to_markdown()
                    if md_tbl and md_tbl.strip():
                        table_entries.append((pymupdf.Rect(tbl.bbox), md_tbl.strip()))
            except Exception:
                pass

            if table_entries:
                positioned_items: list[tuple[float, float, str]] = []
                for block in page.get_text("blocks"):
                    x0, y0, x1, y1, block_text, _block_no, block_type = block[:7]
                    if block_type != 0:
                        continue
                    cleaned_block = str(block_text or "").strip()
                    if not cleaned_block:
                        continue
                    b_rect = pymupdf.Rect(x0, y0, x1, y1)
                    center = pymupdf.Point((x0 + x1) / 2.0, (y0 + y1) / 2.0)
                    if _overlaps_any_table(b_rect, center, table_entries):
                        continue
                    positioned_items.append((float(y0), float(x0), cleaned_block))

                for t_rect, md_tbl in table_entries:
                    positioned_items.append((float(t_rect.y0), float(t_rect.x0), md_tbl))

                positioned_items.sort(key=lambda item: (item[0], item[1]))
                parts = [item[2] for item in positioned_items]
            else:
                text = (page.get_text("text") or "").strip()
                if len(text) < 20:
                    # Scanned / image-heavy page fallback to local RapidOCR
                    pix = page.get_pixmap(dpi=200)
                    ocr_text = _run_rapid_ocr(pix.tobytes("png"))
                    if ocr_text.strip():
                        parts.append(ocr_text.strip())
                        ocr_pages += 1
                else:
                    parts.append(text)

            if parts:
                pages_md.append(f"## 第 {idx} 页\n\n" + "\n\n".join(parts))

    return ParsedDocument(
        raw_text="\n\n".join(pages_md),
        title=Path(original_filename).stem,
        source_url=None,
        metadata={"parser": "pymupdf", "page_count": page_count, "ocr_fallback_pages": ocr_pages},
    )


def _parse_docx(file_path: Path, original_filename: str) -> ParsedDocument:
    doc = docx.Document(str(file_path))
    blocks: list[str] = []
    detected_title = ""

    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            para = Paragraph(child, doc)
            text = para.text.strip()
            if not text:
                continue
            style_name = (para.style.name if para.style else "") or ""
            lower_style = style_name.lower()
            if "heading 1" in lower_style or style_name == "标题 1" or lower_style == "title":
                blocks.append(f"# {text}")
                if not detected_title:
                    detected_title = text
            elif "heading 2" in lower_style or style_name == "标题 2":
                blocks.append(f"## {text}")
            elif "heading 3" in lower_style or style_name == "标题 3":
                blocks.append(f"### {text}")
            else:
                blocks.append(text)
        elif isinstance(child, CT_Tbl):
            table = Table(child, doc)
            rows = [[cell.text for cell in row.cells] for row in table.rows]
            md_tbl = _table_to_markdown(rows)
            if md_tbl:
                blocks.append(md_tbl)

    return ParsedDocument(
        raw_text="\n\n".join(blocks),
        title=detected_title or Path(original_filename).stem,
        source_url=None,
        metadata={"parser": "python-docx"},
    )


def _parse_image(file_path: Path, original_filename: str) -> ParsedDocument:
    ocr_text = _run_rapid_ocr(file_path)
    return ParsedDocument(
        raw_text=ocr_text,
        title=Path(original_filename).stem,
        source_url=None,
        metadata={"parser": "rapidocr"},
    )


def parse_file(file_path: Path, original_filename: str) -> ParsedDocument:
    ext = Path(original_filename).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ValueError(
            f"不支持的文件格式 '{ext}'。当前支持：{', '.join(sorted(SUPPORTED_EXTENSIONS))}"
        )

    if ext in {".md", ".txt"}:
        parsed = _parse_markdown_or_text(file_path, original_filename)
    elif ext == ".pdf":
        parsed = _parse_pdf(file_path, original_filename)
    elif ext == ".docx":
        parsed = _parse_docx(file_path, original_filename)
    else:
        parsed = _parse_image(file_path, original_filename)

    if not parsed.raw_text.strip():
        raise ValueError(f"文件 '{original_filename}' 解析后内容为空，无法执行切分与入库。")
    return parsed
