"""Durable facts that describe an API-owned document object write."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum,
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


class ObjectWriteState(StrEnum):
    RESERVED = "reserved"
    OBJECT_VERIFIED = "object_verified"
    REFERENCED = "referenced"
    CLEANUP_PENDING = "cleanup_pending"
    CLEANED = "cleaned"
    MANUAL_REVIEW = "manual_review"


UNRESOLVED_OBJECT_WRITE_STATES = frozenset(
    {
        ObjectWriteState.RESERVED,
        ObjectWriteState.OBJECT_VERIFIED,
        ObjectWriteState.CLEANUP_PENDING,
        ObjectWriteState.MANUAL_REVIEW,
    }
)
RECONCILABLE_OBJECT_WRITE_STATES = frozenset(
    {
        ObjectWriteState.RESERVED,
        ObjectWriteState.OBJECT_VERIFIED,
        ObjectWriteState.CLEANUP_PENDING,
    }
)


@dataclass(frozen=True, slots=True)
class ObjectWriteIdentity:
    intent_id: UUID
    document_id: UUID
    ingestion_job_id: UUID
    tenant_id: UUID
    knowledge_base_id: UUID
    document_family_id: UUID
    version: int
    source_document_id: UUID | None
    object_key: str
    expected_checksum: str
    file_size_bytes: int
    mime_type: str


class DocumentObjectWriteIntent(Base):
    """A durable reservation for exactly one immutable document object mutation."""

    __tablename__ = "document_object_write_intents"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "knowledge_base_id",
            "document_family_id",
            "version",
            name="uq_document_object_write_tenant_kb_family_version",
        ),
        CheckConstraint("version >= 1", name="ck_document_object_write_version_positive"),
        CheckConstraint(
            "file_size_bytes >= 0", name="ck_document_object_write_file_size_nonnegative"
        ),
        CheckConstraint("attempt_count >= 0", name="ck_document_object_write_attempt_nonnegative"),
        CheckConstraint("failure_count >= 0", name="ck_document_object_write_failure_nonnegative"),
        CheckConstraint(
            "failure_count <= attempt_count",
            name="ck_document_object_write_failure_within_attempts",
        ),
        CheckConstraint(
            "(lease_owner IS NULL) = (lease_expires_at IS NULL)",
            name="ck_document_object_write_lease_consistency",
        ),
        CheckConstraint(
            "(state = 'referenced' AND referenced_at IS NOT NULL AND completed_at IS NOT NULL) "
            "OR ((state = 'cleaned' OR state = 'manual_review') "
            "AND referenced_at IS NULL AND completed_at IS NOT NULL) "
            "OR (state IN ('reserved', 'object_verified', 'cleanup_pending') "
            "AND referenced_at IS NULL AND completed_at IS NULL)",
            name="ck_document_object_write_terminal_timestamps",
        ),
        Index(
            "uq_document_object_write_unresolved_family",
            "tenant_id",
            "knowledge_base_id",
            "document_family_id",
            unique=True,
            postgresql_where=text(
                "state IN ('reserved'::document_object_write_state, "
                "'object_verified'::document_object_write_state, "
                "'cleanup_pending'::document_object_write_state, "
                "'manual_review'::document_object_write_state)"
            ),
        ),
        Index(
            "ix_document_object_write_due",
            "next_attempt_at",
            "created_at",
            postgresql_where=text(
                "state IN ('reserved'::document_object_write_state, "
                "'object_verified'::document_object_write_state, "
                "'cleanup_pending'::document_object_write_state)"
            ),
        ),
        Index("ix_document_object_write_tenant_created", "tenant_id", "created_at"),
        Index("ix_document_object_write_state_created", "state", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    document_id: Mapped[UUID] = mapped_column(nullable=False, unique=True)
    ingestion_job_id: Mapped[UUID] = mapped_column(nullable=False, unique=True)
    tenant_id: Mapped[UUID] = mapped_column(nullable=False)
    knowledge_base_id: Mapped[UUID] = mapped_column(nullable=False)
    document_family_id: Mapped[UUID] = mapped_column(nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    source_document_id: Mapped[UUID | None] = mapped_column(nullable=True)
    object_key: Mapped[str] = mapped_column(String(1024), nullable=False, unique=True)
    expected_checksum: Mapped[str] = mapped_column(String(128), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    mime_type: Mapped[str] = mapped_column(String(255), nullable=False)
    state: Mapped[ObjectWriteState] = mapped_column(
        Enum(
            ObjectWriteState,
            name="document_object_write_state",
            native_enum=True,
            values_callable=enum_values,
        ),
        nullable=False,
        default=ObjectWriteState.RESERVED,
        server_default=text("'reserved'"),
    )
    trace_id: Mapped[str] = mapped_column(String(255), nullable=False)
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    failure_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    lease_owner: Mapped[str | None] = mapped_column(String(255), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    object_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    referenced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cleanup_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
