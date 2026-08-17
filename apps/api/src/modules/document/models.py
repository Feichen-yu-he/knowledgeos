"""Document metadata model with version lineage and explicit soft-deletion semantics."""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from modules._types import enum_values
from repositories.base import Base


class DocumentStatus(StrEnum):
    UPLOADED = "uploaded"
    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"
    DELETED = "deleted"


class DocumentSourceType(StrEnum):
    UPLOAD = "upload"
    CONNECTOR = "connector"


class Document(Base):
    """Versioned source-document metadata; original binary data remains in object storage."""

    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_documents_tenant_id"),
        UniqueConstraint(
            "tenant_id",
            "knowledge_base_id",
            "document_family_id",
            "version",
            name="uq_documents_tenant_kb_family_version",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "knowledge_base_id"],
            ["knowledge_bases.tenant_id", "knowledge_bases.id"],
            name="fk_documents_knowledge_base_same_tenant",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "created_by_user_id"],
            ["users.tenant_id", "users.id"],
            name="fk_documents_creator_same_tenant",
            ondelete="RESTRICT",
        ),
        CheckConstraint("version >= 1", name="ck_documents_version_positive"),
        CheckConstraint("file_size_bytes >= 0", name="ck_documents_file_size_nonnegative"),
        CheckConstraint(
            "security_level >= 0 AND security_level <= 3",
            name="ck_documents_security_level_range",
        ),
        CheckConstraint(
            "effective_date IS NULL OR expiry_date IS NULL OR expiry_date >= effective_date",
            name="ck_documents_expiry_after_effective",
        ),
        CheckConstraint(
            "(status = 'deleted' AND deleted_at IS NOT NULL) "
            "OR (status <> 'deleted' AND deleted_at IS NULL)",
            name="ck_documents_soft_delete_consistency",
        ),
        Index("ix_documents_tenant_kb_status", "tenant_id", "knowledge_base_id", "status"),
        Index("ix_documents_tenant_family", "tenant_id", "document_family_id"),
        Index(
            "uq_documents_tenant_kb_family_current",
            "tenant_id",
            "knowledge_base_id",
            "document_family_id",
            unique=True,
            postgresql_where=text("is_current"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    knowledge_base_id: Mapped[UUID] = mapped_column(nullable=False)
    document_family_id: Mapped[UUID] = mapped_column(nullable=False, default=uuid4)
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    # A replacement is first stored as a non-current candidate.  The worker only promotes it
    # after its chunks and vectors are durable, so a failed update never removes the old evidence.
    is_current: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    status: Mapped[DocumentStatus] = mapped_column(
        Enum(DocumentStatus, name="document_status", native_enum=True, values_callable=enum_values),
        nullable=False,
        server_default=text("'uploaded'"),
    )
    source_type: Mapped[DocumentSourceType] = mapped_column(
        Enum(
            DocumentSourceType,
            name="document_source_type",
            native_enum=True,
            values_callable=enum_values,
        ),
        nullable=False,
        server_default=text("'upload'"),
    )
    original_filename: Mapped[str] = mapped_column(String(512), nullable=False)
    object_key: Mapped[str] = mapped_column(String(1024), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(255), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    # Sprint 0 stores a lowercase SHA-256 hexadecimal digest in this field.
    checksum: Mapped[str] = mapped_column(String(128), nullable=False)
    # Third-stage data engineering: document-level quality score (0..1) and a
    # SimHash fingerprint for semantic deduplication.
    quality_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    # P1-3 document-level security rank (0=public..3=restricted); users may
    # retrieve documents whose level is at or below their own.
    security_level: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    # P2-1 governance metadata: responsible party and the authoritative period.
    owner: Mapped[str | None] = mapped_column(String(255), nullable=True)
    effective_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    expiry_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_by_user_id: Mapped[UUID] = mapped_column(nullable=False)
    failure_reason: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
