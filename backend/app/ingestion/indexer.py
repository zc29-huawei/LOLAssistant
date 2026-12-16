from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db.models import ChildChunk, Document, ParentChunk, new_uuid
from app.db.qdrant_store import QdrantStore
from app.dictionary.entity_tagger import EntityTagger
from app.ingestion.chunker import split_parent_child
from app.ingestion.cleaner import clean_markdown
from app.ingestion.parsers import parse_file
from app.models.bge_embedder import EmbedderProtocol

logger = logging.getLogger(__name__)


class DuplicateDocumentError(ValueError):
    def __init__(self, message: str, existing_doc_id: str):
        super().__init__(message)
        self.existing_doc_id = existing_doc_id


@dataclass
class ChunkParams:
    parent_chunk_size: int = 800
    parent_chunk_overlap: int = 100
    child_chunk_size: int = 200
    child_chunk_overlap: int = 30


def _safe_filename(name: str) -> str:
    base = Path(name).name
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", base)


class DocumentIndexer:
    """Orchestrates Stage 2 traceable ingestion across local archive, PostgreSQL, and Qdrant."""

    def __init__(
        self,
        qdrant_store: QdrantStore,
        embedder: EmbedderProtocol,
        settings: Settings | None = None,
        entity_tagger: EntityTagger | None = None,
    ):
        self.settings = settings or get_settings()
        self.qdrant_store = qdrant_store
        self.embedder = embedder
        self.entity_tagger = entity_tagger or EntityTagger()

    def ingest_bytes(
        self,
        db: Session,
        filename: str,
        file_bytes: bytes,
        chunk_params: ChunkParams | None = None,
        force_overwrite: bool = False,
        patch_version: str | None = None,
    ) -> Document:
        params = chunk_params or ChunkParams(
            parent_chunk_size=self.settings.default_parent_chunk_size,
            parent_chunk_overlap=self.settings.default_parent_chunk_overlap,
            child_chunk_size=self.settings.default_child_chunk_size,
            child_chunk_overlap=self.settings.default_child_chunk_overlap,
        )

        file_hash = hashlib.sha256(file_bytes).hexdigest()
        existing = db.scalar(select(Document).where(Document.file_hash == file_hash))
        if existing is not None:
            if existing.status == "ready" and not force_overwrite:
                raise DuplicateDocumentError(
                    f"相同内容文档已入库（{existing.filename}），如需按新参数重新切分请勾选“强制覆盖重入库”。",
                    existing_doc_id=existing.id,
                )
            logger.info(
                "[Indexer] 自动清理同哈希旧文档记录 | old_doc_id=%s | old_status=%s | force_overwrite=%s",
                existing.id,
                existing.status,
                force_overwrite,
            )
            self.delete_document(db, existing.id)

        self.settings.ensure_data_dirs()
        doc_id = new_uuid()
        safe_name = _safe_filename(filename)
        file_ext = Path(safe_name).suffix.lower()

        raw_path = self.settings.uploads_dir / f"{doc_id}_{safe_name}"
        cleaned_path = self.settings.cleaned_dir / f"{doc_id}.md"
        raw_path.write_bytes(file_bytes)

        try:
            logger.info("[Indexer] [1/5] 开始解析文件 | doc_id=%s | file=%s", doc_id, safe_name)
            parsed = parse_file(raw_path, safe_name)
            logger.info(
                "[Indexer] [2/5] 解析完成，开始清洗 | title=%s | parser=%s | raw_chars=%d",
                parsed.title,
                parsed.metadata.get("parser"),
                len(parsed.raw_text),
            )
            cleaned = clean_markdown(parsed.raw_text)
            cleaned_path.write_text(cleaned.cleaned_markdown, encoding="utf-8")

            logger.info(
                "[Indexer] [3/5] 清洗完成 (%d -> %d 字)，开始父子块切分",
                cleaned.raw_char_count,
                cleaned.cleaned_char_count,
            )
            parent_drafts = split_parent_child(
                markdown_text=cleaned.cleaned_markdown,
                doc_title=parsed.title,
                parent_size=params.parent_chunk_size,
                parent_overlap=params.parent_chunk_overlap,
                child_size=params.child_chunk_size,
                child_overlap=params.child_chunk_overlap,
            )
            if not parent_drafts:
                raise ValueError("切分后未生成任何有效父子块，请检查文档内容。")
            logger.info(
                "[Indexer] [4/5] 切分完成 | parents=%d | children=%d | 开始写入 PG",
                len(parent_drafts),
                sum(len(p.children) for p in parent_drafts),
            )
        except Exception:
            logger.exception("[Indexer] 解析/清洗/切分阶段失败 | file=%s", safe_name)
            # Clean up archived files if parse/clean/chunk fails before DB write
            raw_path.unlink(missing_ok=True)
            cleaned_path.unlink(missing_ok=True)
            raise

        rel_raw = self._rel_path(raw_path)
        rel_cleaned = self._rel_path(cleaned_path)

        frontmatter = (parsed.metadata or {}).get("frontmatter") or {}
        effective_patch = (
            (patch_version or "").strip()
            or str(frontmatter.get("patch_version") or frontmatter.get("version") or "").strip()
            or None
        )

        doc_heroes_union: set[str] = set()
        doc_augs_union: set[str] = set()

        doc = Document(
            id=doc_id,
            filename=safe_name,
            file_ext=file_ext,
            file_hash=file_hash,
            source_url=parsed.source_url,
            patch_version=effective_patch,
            raw_file_path=rel_raw,
            cleaned_md_path=rel_cleaned,
            cleaned_content=cleaned.cleaned_markdown,
            raw_char_count=cleaned.raw_char_count,
            cleaned_char_count=cleaned.cleaned_char_count,
            chunk_config={
                "parent_chunk_size": params.parent_chunk_size,
                "parent_chunk_overlap": params.parent_chunk_overlap,
                "child_chunk_size": params.child_chunk_size,
                "child_chunk_overlap": params.child_chunk_overlap,
                "title": parsed.title,
                "patch_version": effective_patch,
                "parser_meta": parsed.metadata,
            },
            parent_count=len(parent_drafts),
            child_count=sum(len(p.children) for p in parent_drafts),
            status="indexing",
        )
        db.add(doc)

        child_records_for_qdrant: list[dict[str, Any]] = []
        for p_draft in parent_drafts:
            parent_id = new_uuid()
            p_heroes, p_augs = self.entity_tagger.extract_entities(
                db, f"{parsed.title}\n{p_draft.section_path}\n{p_draft.content}"
            )
            doc_heroes_union.update(p_heroes)
            doc_augs_union.update(p_augs)
            parent_row = ParentChunk(
                id=parent_id,
                doc_id=doc_id,
                chunk_index=p_draft.chunk_index,
                section_path=p_draft.section_path,
                content=p_draft.content,
                char_count=len(p_draft.content),
                metadata_={
                    "doc_title": parsed.title,
                    "patch_version": effective_patch,
                    "hero_tags": p_heroes,
                    "augment_tags": p_augs,
                },
            )
            db.add(parent_row)

            for c_draft in p_draft.children:
                child_id = new_uuid()
                c_heroes, c_augs = self.entity_tagger.extract_entities(
                    db, c_draft.embedded_content
                )
                merged_c_heroes = sorted(set(c_heroes) | set(p_heroes))
                merged_c_augs = sorted(set(c_augs))
                child_row = ChildChunk(
                    id=child_id,
                    parent_id=parent_id,
                    doc_id=doc_id,
                    chunk_index=c_draft.chunk_index,
                    raw_content=c_draft.raw_content,
                    embedded_content=c_draft.embedded_content,
                    char_count=len(c_draft.raw_content),
                )
                db.add(child_row)
                child_records_for_qdrant.append(
                    {
                        "child_id": child_id,
                        "embedded_content": c_draft.embedded_content,
                        "payload": {
                            "doc_id": doc_id,
                            "parent_id": parent_id,
                            "doc_title": parsed.title,
                            "section_path": p_draft.section_path,
                            "chunk_index": c_draft.chunk_index,
                            "patch_version": effective_patch,
                            "hero_tags": merged_c_heroes,
                            "augment_tags": merged_c_augs,
                        },
                    }
                )

        doc.chunk_config = {
            **doc.chunk_config,
            "hero_tags": sorted(doc_heroes_union),
            "augment_tags": sorted(doc_augs_union),
        }
        db.commit()

        # Vectorize & upsert to Qdrant with failure compensation
        try:
            texts_to_embed = [item["embedded_content"] for item in child_records_for_qdrant]
            logger.info(
                "[Indexer] [5/5] 开始向量化并写入 Qdrant | doc_id=%s | children=%d",
                doc_id,
                len(texts_to_embed),
            )
            vectors = self.embedder.encode_texts(texts_to_embed)

            points_payload: list[dict[str, Any]] = []
            for item, vec in zip(child_records_for_qdrant, vectors):
                points_payload.append(
                    {
                        "child_id": item["child_id"],
                        "dense": vec.dense,
                        "sparse_indices": vec.sparse_indices,
                        "sparse_values": vec.sparse_values,
                        "payload": item["payload"],
                    }
                )
            self.qdrant_store.upsert_children(points_payload)

            doc.status = "ready"
            doc.error_message = None
            db.commit()
            db.refresh(doc)
            logger.info(
                "[Indexer] 文档入库全部完成 | doc_id=%s | title=%s | parents=%d | children=%d",
                doc.id,
                parsed.title,
                doc.parent_count,
                doc.child_count,
            )
            return doc
        except Exception as exc:
            logger.exception("Failed during vectorization/Qdrant upsert for doc_id=%s", doc_id)
            try:
                self.qdrant_store.delete_by_doc_id(doc_id)
            except Exception:
                logger.exception("Compensation Qdrant delete failed for doc_id=%s", doc_id)
            db.execute(delete(ChildChunk).where(ChildChunk.doc_id == doc_id))
            db.execute(delete(ParentChunk).where(ParentChunk.doc_id == doc_id))
            doc.status = "failed"
            doc.parent_count = 0
            doc.child_count = 0
            doc.error_message = str(exc)
            db.commit()
            raw_path.unlink(missing_ok=True)
            cleaned_path.unlink(missing_ok=True)
            raise

    def delete_document(self, db: Session, doc_id: str) -> bool:
        doc = db.get(Document, doc_id)
        if doc is None:
            return False

        # 1. Remove child vectors from Qdrant first
        self.qdrant_store.delete_by_doc_id(doc_id)

        raw_path = self.settings.project_root / doc.raw_file_path
        cleaned_path = self.settings.project_root / doc.cleaned_md_path

        # 2. Remove PG document (ON DELETE CASCADE cleans parent_chunks & child_chunks)
        db.delete(doc)
        db.commit()

        # 3. Clean up Stage 2 archive files (keep Stage 1 extracted_urls/ intact)
        raw_path.unlink(missing_ok=True)
        cleaned_path.unlink(missing_ok=True)
        return True

    def _rel_path(self, target: Path) -> str:
        try:
            return str(target.relative_to(self.settings.project_root)).replace("\\", "/")
        except ValueError:
            return str(target)
