from __future__ import annotations

import logging

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.api.deps import AppServices
from app.db.models import Document, ParentChunk
from app.ingestion.indexer import ChunkParams, DuplicateDocumentError
from app.ingestion.url_extractor import read_archive_file

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/documents", tags=["Stage 2: Documents & Ingestion"])


class IngestServerFileRequest(BaseModel):
    filename: str
    source: str = "extracted"  # "extracted" or "seed"
    parent_chunk_size: int = 800
    parent_chunk_overlap: int = 100
    child_chunk_size: int = 200
    child_chunk_overlap: int = 30
    force_overwrite: bool = False
    patch_version: str | None = None


def _serialize_document_summary(doc: Document) -> dict:
    cfg = doc.chunk_config or {}
    return {
        "id": doc.id,
        "filename": doc.filename,
        "title": cfg.get("title") or doc.filename,
        "file_ext": doc.file_ext,
        "file_hash": doc.file_hash,
        "source_url": doc.source_url,
        "patch_version": doc.patch_version or cfg.get("patch_version"),
        "hero_tags": cfg.get("hero_tags") or [],
        "augment_tags": cfg.get("augment_tags") or [],
        "raw_file_path": doc.raw_file_path,
        "cleaned_md_path": doc.cleaned_md_path,
        "raw_char_count": doc.raw_char_count,
        "cleaned_char_count": doc.cleaned_char_count,
        "chunk_config": cfg,
        "parent_count": doc.parent_count,
        "child_count": doc.child_count,
        "status": doc.status,
        "error_message": doc.error_message,
        "created_at": doc.created_at.isoformat() if doc.created_at else None,
    }


def _run_ingest_bytes(
    services: AppServices,
    filename: str,
    file_bytes: bytes,
    params: ChunkParams,
    force_overwrite: bool,
    patch_version: str | None = None,
) -> dict:
    with services.session_factory() as db:
        try:
            doc = services.indexer.ingest_bytes(
                db=db,
                filename=filename,
                file_bytes=file_bytes,
                chunk_params=params,
                force_overwrite=force_overwrite,
                patch_version=patch_version,
            )
            return _serialize_document_summary(doc)
        finally:
            # Knowledge base changed (or a previous doc was replaced): cached answers may be stale
            services.answer_cache.invalidate_all(f"文档入库 {filename}")


@router.post("/upload")
async def upload_document(
    request: Request,
    file: UploadFile = File(...),
    parent_chunk_size: int = Form(800),
    parent_chunk_overlap: int = Form(100),
    child_chunk_size: int = Form(200),
    child_chunk_overlap: int = Form(30),
    force_overwrite: bool = Form(False),
    patch_version: str = Form(""),
):
    services: AppServices = request.app.state.services
    max_bytes = services.settings.max_upload_size_bytes
    try:
        if not file.filename:
            raise HTTPException(status_code=400, detail="上传文件缺少文件名。")
        file_bytes = await file.read(max_bytes + 1)
    finally:
        await file.close()

    if len(file_bytes) > max_bytes:
        max_mb = max(1, max_bytes // (1024 * 1024))
        raise HTTPException(
            status_code=413,
            detail=f"上传文件超过大小上限（最大 {max_mb} MB）。",
        )
    if not file_bytes:
        raise HTTPException(status_code=400, detail="上传文件为空。")

    params = ChunkParams(
        parent_chunk_size=parent_chunk_size,
        parent_chunk_overlap=parent_chunk_overlap,
        child_chunk_size=child_chunk_size,
        child_chunk_overlap=child_chunk_overlap,
    )

    logger.info(
        "[Documents] 开始上传入库 | filename=%s | size=%d bytes | parent=%d/%d | child=%d/%d | overwrite=%s",
        file.filename,
        len(file_bytes),
        parent_chunk_size,
        parent_chunk_overlap,
        child_chunk_size,
        child_chunk_overlap,
        force_overwrite,
    )

    try:
        return await run_in_threadpool(
            _run_ingest_bytes,
            services,
            file.filename,
            file_bytes,
            params,
            force_overwrite,
            patch_version.strip() or None,
        )
    except DuplicateDocumentError as exc:
        logger.warning("[Documents] 重复文档拦截 (%s): %s", file.filename, exc)
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        logger.warning("[Documents] 文档解析/切分校验失败 (%s): %s", file.filename, exc)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("[Documents] 文档上传入库异常 (%s)", file.filename)
        raise HTTPException(status_code=500, detail=f"文档入库失败: {exc}") from exc


@router.post("/ingest-server-file")
def ingest_server_file(payload: IngestServerFileRequest, request: Request):
    """Developer convenience: submit an already-extracted or seed local .md file through the unified Stage 2 pipeline."""
    services: AppServices = request.app.state.services
    target_dir = (
        services.settings.extracted_urls_dir
        if payload.source == "extracted"
        else services.settings.seed_docs_dir
    )
    try:
        path, _ = read_archive_file(target_dir, payload.filename)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    max_bytes = services.settings.max_upload_size_bytes
    if path.stat().st_size > max_bytes:
        max_mb = max(1, max_bytes // (1024 * 1024))
        raise HTTPException(
            status_code=413,
            detail=f"归档文件超过大小上限（最大 {max_mb} MB）。",
        )

    params = ChunkParams(
        parent_chunk_size=payload.parent_chunk_size,
        parent_chunk_overlap=payload.parent_chunk_overlap,
        child_chunk_size=payload.child_chunk_size,
        child_chunk_overlap=payload.child_chunk_overlap,
    )
    logger.info(
        "[Documents] 开始归档文件入库 | source=%s | filename=%s | overwrite=%s",
        payload.source,
        payload.filename,
        payload.force_overwrite,
    )
    with services.session_factory() as db:
        try:
            doc = services.indexer.ingest_bytes(
                db=db,
                filename=path.name,
                file_bytes=path.read_bytes(),
                chunk_params=params,
                force_overwrite=payload.force_overwrite,
                patch_version=payload.patch_version,
            )
            return _serialize_document_summary(doc)
        except DuplicateDocumentError as exc:
            logger.warning("[Documents] 重复文档拦截 (%s): %s", payload.filename, exc)
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            logger.warning("[Documents] 归档文件校验失败 (%s): %s", payload.filename, exc)
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            logger.exception("[Documents] 归档文件入库异常 (%s)", payload.filename)
            raise HTTPException(status_code=500, detail=f"文档入库失败: {exc}") from exc
        finally:
            services.answer_cache.invalidate_all(f"归档入库 {payload.filename}")


@router.get("")
def list_documents(request: Request):
    services: AppServices = request.app.state.services
    with services.session_factory() as db:
        docs = db.scalars(select(Document).order_by(Document.created_at.desc())).all()
        return {"documents": [_serialize_document_summary(d) for d in docs]}


@router.get("/{doc_id}")
def get_document_detail(doc_id: str, request: Request):
    services: AppServices = request.app.state.services
    with services.session_factory() as db:
        doc = db.scalar(
            select(Document)
            .where(Document.id == doc_id)
            .options(selectinload(Document.parent_chunks).selectinload(ParentChunk.child_chunks))
        )
        if doc is None:
            raise HTTPException(status_code=404, detail="文档不存在。")

        summary = _serialize_document_summary(doc)
        summary["cleaned_content"] = doc.cleaned_content
        summary["parent_chunks"] = [
            {
                "id": p.id,
                "chunk_index": p.chunk_index,
                "section_path": p.section_path,
                "content": p.content,
                "char_count": p.char_count,
                "patch_version": (p.metadata_ or {}).get("patch_version"),
                "hero_tags": (p.metadata_ or {}).get("hero_tags") or [],
                "augment_tags": (p.metadata_ or {}).get("augment_tags") or [],
                "child_chunks": [
                    {
                        "id": c.id,
                        "chunk_index": c.chunk_index,
                        "raw_content": c.raw_content,
                        "embedded_content": c.embedded_content,
                        "char_count": c.char_count,
                    }
                    for c in p.child_chunks
                ],
            }
            for p in doc.parent_chunks
        ]
        return summary


@router.delete("/{doc_id}")
def delete_document(doc_id: str, request: Request):
    services: AppServices = request.app.state.services
    logger.info("[Documents] 开始级联删除文档 doc_id=%s", doc_id)
    with services.session_factory() as db:
        try:
            deleted = services.indexer.delete_document(db, doc_id)
        except Exception as exc:
            logger.exception("[Documents] 级联删除文档异常 doc_id=%s", doc_id)
            raise HTTPException(status_code=500, detail=f"删除文档失败: {exc}") from exc
        if not deleted:
            logger.warning("[Documents] 删除失败，文档不存在 doc_id=%s", doc_id)
            raise HTTPException(status_code=404, detail="文档不存在。")
        logger.info("[Documents] 级联删除完成 doc_id=%s", doc_id)
        services.answer_cache.invalidate_all(f"删除文档 {doc_id}")
        return {"deleted": True, "doc_id": doc_id}
