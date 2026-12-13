from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, Integer, JSON, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

JsonType = JSON().with_variant(JSONB(), "postgresql")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_uuid() -> str:
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    pass


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_ext: Mapped[str] = mapped_column(String(16), nullable=False)
    file_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_file_path: Mapped[str] = mapped_column(Text, nullable=False)
    cleaned_md_path: Mapped[str] = mapped_column(Text, nullable=False)
    cleaned_content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    raw_char_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cleaned_char_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    chunk_config: Mapped[dict[str, Any]] = mapped_column(JsonType, nullable=False, default=dict)
    parent_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    child_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="indexing")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    parent_chunks: Mapped[list["ParentChunk"]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ParentChunk.chunk_index",
    )
    child_chunks: Mapped[list["ChildChunk"]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ChildChunk.chunk_index",
    )


class ParentChunk(Base):
    __tablename__ = "parent_chunks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    doc_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    section_path: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    content: Mapped[str] = mapped_column(Text, nullable=False)
    char_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    metadata_: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JsonType, nullable=False, default=dict
    )

    document: Mapped["Document"] = relationship(back_populates="parent_chunks")
    child_chunks: Mapped[list["ChildChunk"]] = relationship(
        back_populates="parent_chunk",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ChildChunk.chunk_index",
    )


class ChildChunk(Base):
    __tablename__ = "child_chunks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    parent_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("parent_chunks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    doc_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    raw_content: Mapped[str] = mapped_column(Text, nullable=False)
    embedded_content: Mapped[str] = mapped_column(Text, nullable=False)
    char_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    parent_chunk: Mapped["ParentChunk"] = relationship(back_populates="child_chunks")
    document: Mapped["Document"] = relationship(back_populates="child_chunks")


class QueryTrace(Base):
    __tablename__ = "query_traces"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_query: Mapped[str] = mapped_column(Text, nullable=False)
    rewritten_queries: Mapped[list[dict[str, Any]]] = mapped_column(
        JsonType, nullable=False, default=list
    )
    retrieved_children: Mapped[list[dict[str, Any]]] = mapped_column(
        JsonType, nullable=False, default=list
    )
    recalled_parents: Mapped[list[dict[str, Any]]] = mapped_column(
        JsonType, nullable=False, default=list
    )
    reranked_parents: Mapped[list[dict[str, Any]]] = mapped_column(
        JsonType, nullable=False, default=list
    )
    route_decision: Mapped[str] = mapped_column(String(32), nullable=False, default="answered")
    final_answer: Mapped[str] = mapped_column(Text, nullable=False, default="")
    node_timings_ms: Mapped[dict[str, int]] = mapped_column(
        JsonType, nullable=False, default=dict
    )
    total_latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


Index("ix_query_traces_created_at", QueryTrace.created_at.desc())
