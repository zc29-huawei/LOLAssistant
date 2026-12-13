from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
import trafilatura
import yaml


@dataclass
class ExtractedFileInfo:
    filename: str
    local_path: str
    title: str
    source_url: str
    extracted_at: str
    char_count: int
    preview: str


def _sanitize_filename(name: str, max_len: int = 60) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", name).strip(" ._")
    cleaned = re.sub(r"\s+", "_", cleaned)
    if not cleaned:
        cleaned = "extracted_guide"
    return cleaned[:max_len]


def _parse_frontmatter(content: str) -> tuple[dict[str, Any], str]:
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", content, flags=re.DOTALL)
    if not match:
        return {}, content
    try:
        meta = yaml.safe_load(match.group(1)) or {}
        if not isinstance(meta, dict):
            meta = {}
    except yaml.YAMLError:
        meta = {}
    return meta, match.group(2)


def _fetch_html(url: str) -> str:
    downloaded = trafilatura.fetch_url(url)
    if downloaded:
        return downloaded

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    with httpx.Client(follow_redirects=True, timeout=20.0, headers=headers) as client:
        resp = client.get(url)
        resp.raise_for_status()
        return resp.text


def extract_url_to_markdown(url: str, output_dir: Path) -> ExtractedFileInfo:
    """Stage 1: Extract webpage content via Trafilatura and archive as local .md with YAML Frontmatter."""
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("请输入合法的 http:// 或 https:// 网页链接。")

    html = _fetch_html(url.strip())
    if not html or not html.strip():
        raise ValueError("未能获取到网页 HTML 内容，请检查链接是否可访问或存在反爬限制。")

    metadata = trafilatura.extract_metadata(html)
    body = trafilatura.extract(
        html,
        url=url.strip(),
        output_format="markdown",
        include_tables=True,
        include_formatting=True,
        include_links=False,
    )
    if not body or not body.strip():
        raise ValueError("网页正文提取为空，该页面可能是纯前端动态渲染或受访问限制，建议手动另存后通过本地文档上传。")

    title = (metadata.title if metadata and metadata.title else "") or parsed.netloc
    extracted_at = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")

    frontmatter = yaml.safe_dump(
        {
            "title": title,
            "source_url": url.strip(),
            "extracted_at": extracted_at,
        },
        allow_unicode=True,
        sort_keys=False,
    ).strip()

    full_markdown = f"---\n{frontmatter}\n---\n\n# {title}\n\n{body.strip()}\n"

    output_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"{timestamp}_{_sanitize_filename(title)}.md"
    target_path = output_dir / filename
    target_path.write_text(full_markdown, encoding="utf-8")

    return ExtractedFileInfo(
        filename=filename,
        local_path=str(target_path),
        title=title,
        source_url=url.strip(),
        extracted_at=extracted_at,
        char_count=len(full_markdown),
        preview=full_markdown[:800],
    )


def list_markdown_archive(directory: Path) -> list[dict[str, Any]]:
    """List saved .md files in extracted_urls/ or seed_docs/ sorted newest first."""
    if not directory.exists():
        return []
    items: list[dict[str, Any]] = []
    files = sorted(
        (p for p in directory.iterdir() if p.is_file() and p.suffix.lower() in {".md", ".txt"}),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for path in files:
        content = path.read_text(encoding="utf-8", errors="replace")
        meta, _ = _parse_frontmatter(content)
        stat = path.stat()
        items.append(
            {
                "filename": path.name,
                "local_path": str(path),
                "title": str(meta.get("title") or path.stem),
                "source_url": meta.get("source_url"),
                "extracted_at": meta.get("extracted_at")
                or datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(timespec="seconds"),
                "size_bytes": stat.st_size,
                "char_count": len(content),
            }
        )
    return items


def read_archive_file(directory: Path, filename: str) -> tuple[Path, str]:
    """Safely read a single file from an archive directory (prevents path traversal)."""
    if Path(filename).name != filename or ".." in filename:
        raise ValueError("非法文件名。")
    target = (directory / filename).resolve()
    if target.parent != directory.resolve() or not target.is_file():
        raise FileNotFoundError(f"未找到归档文件: {filename}")
    return target, target.read_text(encoding="utf-8", errors="replace")
