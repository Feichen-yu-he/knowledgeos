"""Persistent parsed-document chunk facts; content remains authoritative in PostgreSQL."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from repositories.base import Base


class DocumentChunk(Base):
    """One stable ordinal segment of one concrete versioned document record."""

    __tablename__ = "document_chunks"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "document_id", "ordinal", name="uq_document_chunks_tenant_document_ordinal"
        ),
        # Required before message_citations can reference chunks with a
        # same-tenant composite foreign key on (tenant_id, id).
        UniqueConstraint("tenant_id", "id", name="uq_document_chunks_tenant_id"),
        ForeignKeyConstraint(
            ["tenant_id", "document_id"],
            ["documents.tenant_id", "documents.id"],
            name="fk_document_chunks_document_same_tenant",
            ondelete="CASCADE",
        ),
        # Parent-Child chunking: a child points at a parent chunk in the same
        # tenant (the parent holds the larger structural unit).
        ForeignKeyConstraint(
            ["tenant_id", "parent_chunk_id"],
            ["document_chunks.tenant_id", "document_chunks.id"],
            name="fk_document_chunks_parent_same_tenant",
            ondelete="SET NULL",
        ),
        CheckConstraint("ordinal >= 0", name="ck_document_chunks_ordinal_nonnegative"),
        CheckConstraint(
            "page_number IS NULL OR page_number > 0",
            name="ck_document_chunks_page_number_positive",
        ),
        CheckConstraint(
            "char_start IS NULL OR char_start >= 0",
            name="ck_document_chunks_char_start_nonnegative",
        ),
        CheckConstraint(
            "char_end IS NULL OR char_end >= 0",
            name="ck_document_chunks_char_end_nonnegative",
        ),
        CheckConstraint(
            "char_start IS NULL OR char_end IS NULL OR char_end >= char_start",
            name="ck_document_chunks_char_range_valid",
        ),
        Index("ix_document_chunks_tenant_document", "tenant_id", "document_id"),
        Index("ix_document_chunks_document_ordinal", "document_id", "ordinal"),
        Index("ix_document_chunks_search_vector", "search_vector", postgresql_using="gin"),
        Index("ix_document_chunks_parent_chunk_id", "parent_chunk_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(nullable=False, index=True)
    document_id: Mapped[UUID] = mapped_column(nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    # Keyword-search columns (second stage): the worker persists the normalized
    # jieba-tokenized search_text; PostgreSQL derives the search_vector from it
    # with the 'simple' config so the vector can never drift from the text.
    # Nullable because existing rows are only backfilled once the worker runs.
    search_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    search_vector: Mapped[str | None] = mapped_column(
        TSVECTOR,
        Computed("to_tsvector('simple'::regconfig, search_text)", persisted=True),
        nullable=True,
    )
    title: Mapped[str | None] = mapped_column(String(512), nullable=True)
    section_path: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    char_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    char_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    parent_chunk_id: Mapped[UUID | None] = mapped_column(nullable=True)
    quality_score: Mapped[float | None] = mapped_column(nullable=True)
    metadata_json: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
