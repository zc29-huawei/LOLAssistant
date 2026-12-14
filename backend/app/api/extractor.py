from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.api.deps import AppServices
from app.ingestion.url_extractor import (
    extract_url_to_markdown,
    list_markdown_archive,
    read_archive_file,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/extractor", tags=["Stage 1: URL Extractor"])


class ExtractUrlRequest(BaseModel):
    url: str


@router.post("/extract-url")
def extract_url(payload: ExtractUrlRequest, request: Request):
    services: AppServices = request.app.state.services
    logger.info("[Extractor] 开始提取网页 URL: %s", payload.url)
    try:
        info = extract_url_to_markdown(
            payload.url,
            services.settings.extracted_urls_dir,
            max_bytes=services.settings.max_webpage_size_bytes,
        )
    except ValueError as exc:
        logger.warning("[Extractor] URL 提取校验/正文失败 (%s): %s", payload.url, exc)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("[Extractor] 抓取网页异常 (%s)", payload.url)
        raise HTTPException(status_code=502, detail=f"抓取网页失败: {exc}") from exc

    logger.info(
        "[Extractor] 网页提取完成 | title=%s | chars=%d | saved=%s",
        info.title,
        info.char_count,
        info.local_path,
    )
    return {
        "filename": info.filename,
        "local_path": info.local_path,
        "title": info.title,
        "source_url": info.source_url,
        "extracted_at": info.extracted_at,
        "char_count": info.char_count,
        "preview": info.preview,
    }


@router.get("/files")
def list_extracted(request: Request):
    services: AppServices = request.app.state.services
    return {"files": list_markdown_archive(services.settings.extracted_urls_dir)}


@router.get("/seed-files")
def list_seed_files(request: Request):
    services: AppServices = request.app.state.services
    return {"files": list_markdown_archive(services.settings.seed_docs_dir)}


@router.get("/files/{filename}")
def get_extracted_file(
    filename: str,
    request: Request,
    source: str = Query("extracted", pattern="^(extracted|seed)$"),
    download: bool = Query(False),
):
    services: AppServices = request.app.state.services
    target_dir = (
        services.settings.extracted_urls_dir
        if source == "extracted"
        else services.settings.seed_docs_dir
    )
    try:
        path, content = read_archive_file(target_dir, filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if download:
        return FileResponse(path=str(path), filename=filename, media_type="text/markdown; charset=utf-8")
    return {
        "filename": filename,
        "local_path": str(path),
        "content": content,
        "char_count": len(content),
    }
