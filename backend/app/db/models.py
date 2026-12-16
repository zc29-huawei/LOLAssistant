from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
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
    patch_version: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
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


class AnswerCache(Base):
    __tablename__ = "answer_cache"

    cache_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    answer_mode: Mapped[str] = mapped_column(String(16), nullable=False, default="fast")
    payload: Mapped[dict[str, Any]] = mapped_column(JsonType, nullable=False, default=dict)
    hit_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    last_hit_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Champion(Base):
    __tablename__ = "champions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    hero_numeric_id: Mapped[str | None] = mapped_column(String(16), nullable=True)
    name_zh: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    title_zh: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    name_en: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    roles: Mapped[list[str]] = mapped_column(JsonType, nullable=False, default=list)
    aliases: Mapped[list[str]] = mapped_column(JsonType, nullable=False, default=list)
    pinyin_full: Mapped[str] = mapped_column(String(128), nullable=False, default="", index=True)
    pinyin_initials: Mapped[str] = mapped_column(String(64), nullable=False, default="", index=True)
    aram_tier: Mapped[str | None] = mapped_column(String(16), nullable=True)
    aram_win_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    icon_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    patch_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class GameItem(Base):
    __tablename__ = "items"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name_zh: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    name_en: Mapped[str | None] = mapped_column(String(128), nullable=True)
    price: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    plain_desc: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tags: Mapped[list[str]] = mapped_column(JsonType, nullable=False, default=list)
    keywords: Mapped[str] = mapped_column(Text, nullable=False, default="")
    pinyin_initials: Mapped[str] = mapped_column(String(64), nullable=False, default="", index=True)
    icon_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class Augment(Base):
    __tablename__ = "augments"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    api_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    name_zh: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    name_en: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    rarity: Mapped[str] = mapped_column(String(16), nullable=False, default="silver", index=True)
    description_zh: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tags: Mapped[list[str]] = mapped_column(JsonType, nullable=False, default=list)
    aliases: Mapped[list[str]] = mapped_column(JsonType, nullable=False, default=list)
    pinyin_full: Mapped[str] = mapped_column(String(128), nullable=False, default="", index=True)
    pinyin_initials: Mapped[str] = mapped_column(String(64), nullable=False, default="", index=True)
    icon_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    patch_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    is_custom_override: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class HeroAugmentStat(Base):
    __tablename__ = "hero_augment_stats"
    __table_args__ = (
        UniqueConstraint("champion_id", "augment_id", name="uq_hero_augment_stat"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    champion_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    augment_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    tier: Mapped[str] = mapped_column(String(16), nullable=False, default="A")
    win_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    pick_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    synergy_note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="sync")
    patch_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )
