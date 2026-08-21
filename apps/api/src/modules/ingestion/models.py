"""Persistent ingestion-job model; execution belongs to the independent data worker."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from modules._types import enum_values
from repositories.base import Base


class IngestionJobType(StrEnum):
    INGEST = "ingest"
    REPROCESS = "reprocess"
    DELETE = "delete"


class IngestionJobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class IngestionJob(Base):
    """A durable request for a future parser/indexing worker to process a document."""

    __tablename__ = "ingestion_jobs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "document_id"],
            ["documents.tenant_id", "documents.id"],
            name="fk_ingestion_jobs_document_same_tenant",
            ondelete="RESTRICT",
        ),
        CheckConstraint("progress BETWEEN 0 AND 100", name="ck_ingestion_jobs_progress_range"),
        CheckConstraint("retry_count >= 0", name="ck_ingestion_jobs_retry_count_nonnegative"),
        CheckConstraint("max_retries >= 0", name="ck_ingestion_jobs_max_retries_nonnegative"),
        CheckConstraint(
            "retry_count <= max_retries",
            name="ck_ingestion_jobs_retry_count_within_max",
        ),
        Index("ix_ingestion_jobs_tenant_document", "tenant_id", "document_id"),
        Index("ix_ingestion_jobs_tenant_status", "tenant_id", "status"),
        Index(
            "uq_ingestion_jobs_active_document",
            "tenant_id",
            "document_id",
            unique=True,
            postgresql_where=text(
                "status IN ('queued'::ingestion_job_status, 'running'::ingestion_job_status)"
            ),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(nullable=False, index=True)
    document_id: Mapped[UUID] = mapped_column(nullable=False)
    job_type: Mapped[IngestionJobType] = mapped_column(
        Enum(
            IngestionJobType,
            name="ingestion_job_type",
            native_enum=True,
            values_callable=enum_values,
        ),
        nullable=False,
        server_default=text("'ingest'"),
    )
    status: Mapped[IngestionJobStatus] = mapped_column(
        Enum(
            IngestionJobStatus,
            name="ingestion_job_status",
            native_enum=True,
            values_callable=enum_values,
        ),
        nullable=False,
        server_default=text("'queued'"),
    )
    current_stage: Mapped[str] = mapped_column(
        String(64), nullable=False, server_default=text("'queued'")
    )
    progress: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    retry_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    max_retries: Mapped[int] = mapped_column(
        Integer, nullable=False, default=3, server_default=text("3")
    )
    error_code: Mapped[str | None] = mapped_column(String(128), nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
