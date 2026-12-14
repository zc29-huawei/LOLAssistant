from __future__ import annotations

import ipaddress
import re
import socket
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import chardet
import httpx
import trafilatura
import yaml

_ALLOWED_CONTENT_TYPES = (
    "text/html",
    "application/xhtml+xml",
    "text/plain",
    "application/xml",
    "text/xml",
)
_LOCAL_HOST_SUFFIXES = (".localhost", ".local", ".internal")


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


def _ensure_public_ip(ip_str: str) -> None:
    ip = ipaddress.ip_address(ip_str)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if (
        (not ip.is_global)
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        raise ValueError("安全拦截：禁止抓取本机回环、局域网或受保护内网地址。")


def _validate_public_http_url(url: str) -> None:
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("请输入合法的 http:// 或 https:// 网页链接。")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("安全拦截：URL 中不允许包含凭据信息。")

    hostname = parsed.hostname.strip().rstrip(".").lower()
    if hostname == "localhost" or any(hostname.endswith(sfx) for sfx in _LOCAL_HOST_SUFFIXES):
        raise ValueError("安全拦截：禁止抓取本机回环、局域网或受保护内网地址。")

    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        pass
    else:
        _ensure_public_ip(hostname)
        return

    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        addr_infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ValueError(f"无法解析目标域名: {hostname}") from exc

    if not addr_infos:
        raise ValueError(f"无法解析目标域名: {hostname}")

    for info in addr_infos:
        sockaddr = info[4]
        if sockaddr:
            _ensure_public_ip(str(sockaddr[0]))


def _decode_html_bytes(raw_bytes: bytes, declared_encoding: str | None) -> str:
    if declared_encoding:
        try:
            return raw_bytes.decode(declared_encoding)
        except (LookupError, UnicodeDecodeError):
            pass
    try:
        return raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        detected = chardet.detect(raw_bytes)
        encoding = detected.get("encoding") or "gb18030"
        return raw_bytes.decode(encoding, errors="replace")


def _fetch_html(
    url: str,
    max_bytes: int = 10 * 1024 * 1024,
    max_redirects: int = 5,
    transport: httpx.BaseTransport | None = None,
) -> str:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    current_url = url.strip()
    max_mb = max(1, max_bytes // (1024 * 1024))

    with httpx.Client(
        follow_redirects=False,
        timeout=20.0,
        headers=headers,
        transport=transport,
    ) as client:
        for _hop in range(max_redirects + 1):
            _validate_public_http_url(current_url)
            with client.stream("GET", current_url) as resp:
                if resp.is_redirect:
                    location = resp.headers.get("location")
                    if not location:
                        raise ValueError("网页重定向响应缺少 Location 地址。")
                    current_url = urljoin(current_url, location)
                    continue

                resp.raise_for_status()

                content_type = (resp.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
                if content_type and content_type not in _ALLOWED_CONTENT_TYPES:
                    raise ValueError(
                        f"目标链接不是网页 HTML（Content-Type: {content_type}），如为文档或图片请下载后通过阶段二本地上传。"
                    )

                content_length = resp.headers.get("content-length")
                if content_length and content_length.strip().isdigit():
                    if int(content_length.strip()) > max_bytes:
                        raise ValueError(f"目标网页体积超过上限（最大 {max_mb} MB）。")

                buf = bytearray()
                for chunk in resp.iter_bytes(chunk_size=65536):
                    buf.extend(chunk)
                    if len(buf) > max_bytes:
                        raise ValueError(f"目标网页体积超过上限（最大 {max_mb} MB）。")

                return _decode_html_bytes(bytes(buf), resp.encoding)

    raise ValueError("网页重定向次数过多。")


def extract_url_to_markdown(
    url: str,
    output_dir: Path,
    max_bytes: int = 10 * 1024 * 1024,
    transport: httpx.BaseTransport | None = None,
) -> ExtractedFileInfo:
    """Stage 1: Extract webpage content via Trafilatura and archive as local .md with YAML Frontmatter."""
    clean_url = url.strip()
    parsed = urlparse(clean_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("请输入合法的 http:// 或 https:// 网页链接。")

    html = _fetch_html(clean_url, max_bytes=max_bytes, transport=transport)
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
