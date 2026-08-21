"""Transactional outbox facts for ingestion-job routing events."""

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from modules.ingestion.models import IngestionJob, IngestionJobType
from repositories.base import Base

INGESTION_EVENT_VERSION = "2"
INGESTION_QUEUED_EVENT_TYPE = "ingestion_job.queued"


@dataclass(frozen=True, slots=True)
class IngestionJobQueuedEvent:
    """The strongly typed form of packages/contracts/ingestion-job-event.v2.json."""

    job_id: UUID
    tenant_id: UUID
    document_id: UUID
    job_type: IngestionJobType
    security_level: int
    occurred_at: datetime
    trace_id: str

    def as_stream_fields(self) -> dict[str, str]:
        return {
            "event_version": INGESTION_EVENT_VERSION,
            "event_type": INGESTION_QUEUED_EVENT_TYPE,
            "job_id": str(self.job_id),
            "tenant_id": str(self.tenant_id),
            "document_id": str(self.document_id),
            "job_type": self.job_type.value,
            "security_level": str(self.security_level),
            "occurred_at": self.occurred_at.astimezone(UTC).isoformat().replace("+00:00", "Z"),
            "trace_id": self.trace_id,
        }


class IngestionJobOutbox(Base):
    """Durable, retryable delivery state for one ingestion job's queued event."""

    __tablename__ = "ingestion_job_outbox"
    __table_args__ = (
        CheckConstraint("attempt_count >= 0", name="ck_ingestion_outbox_attempt_nonnegative"),
        CheckConstraint("failure_count >= 0", name="ck_ingestion_outbox_failure_nonnegative"),
        CheckConstraint(
            "failure_count <= attempt_count",
            name="ck_ingestion_outbox_failure_within_attempts",
        ),
        CheckConstraint(
            "(lease_owner IS NULL) = (lease_expires_at IS NULL)",
            name="ck_ingestion_outbox_lease_consistency",
        ),
        CheckConstraint(
            "(first_published_at IS NULL AND last_published_at IS NULL) "
            "OR (first_published_at IS NOT NULL AND last_published_at >= first_published_at)",
            name="ck_ingestion_outbox_publish_timestamps",
        ),
        Index(
            "ix_ingestion_job_outbox_due",
            "next_attempt_at",
            "created_at",
            postgresql_where=text("completed_at IS NULL"),
        ),
        Index("ix_ingestion_job_outbox_tenant_created", "tenant_id", "created_at"),
    )

    job_id: Mapped[UUID] = mapped_column(
        ForeignKey("ingestion_jobs.id", ondelete="RESTRICT"), primary_key=True
    )
    tenant_id: Mapped[UUID] = mapped_column(nullable=False, index=True)
    payload: Mapped[dict[str, str]] = mapped_column(JSONB, nullable=False)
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
    first_published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_stream_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


def build_ingestion_outbox(
    *, job: IngestionJob, security_level: int, trace_id: str, occurred_at: datetime
) -> IngestionJobOutbox:
    normalized_trace_id = trace_id.strip()[:255] or recovery_trace_id(job.id)
    event = IngestionJobQueuedEvent(
        job_id=job.id,
        tenant_id=job.tenant_id,
        document_id=job.document_id,
        job_type=job.job_type,
        security_level=security_level,
        occurred_at=occurred_at,
        trace_id=normalized_trace_id,
    )
    return IngestionJobOutbox(
        job_id=job.id,
        tenant_id=job.tenant_id,
        payload=event.as_stream_fields(),
        next_attempt_at=occurred_at,
    )


def recovery_trace_id(job_id: UUID) -> str:
    return f"ingestion-outbox-recovery:{job_id}"


def stage_ingestion_outbox(
    session: AsyncSession,
    *,
    job: IngestionJob,
    security_level: int,
    trace_id: str,
    occurred_at: datetime,
) -> IngestionJobOutbox:
    outbox = build_ingestion_outbox(
        job=job,
        security_level=security_level,
        trace_id=trace_id,
        occurred_at=occurred_at,
    )
    session.add(outbox)
    return outbox
