"""Short PostgreSQL transactions for ingestion outbox leasing and delivery state."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from modules.document.models import Document
from modules.ingestion.models import IngestionJob, IngestionJobStatus
from modules.ingestion.outbox import (
    IngestionJobOutbox,
    build_ingestion_outbox,
    recovery_trace_id,
)
from modules.ingestion.relay import ClaimedOutbox


@dataclass(frozen=True, slots=True)
class OutboxMetrics:
    backlog_count: int
    never_published_count: int
    failure_count: int
    oldest_created_at: datetime | None
    last_error: str | None


class PostgresOutboxRepository:
    """Persist outbox state without holding a transaction during Redis I/O."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self.session_factory = session_factory

    async def claim_due(
        self,
        *,
        owner: str,
        now: datetime,
        lease_expires_at: datetime,
        batch_size: int,
    ) -> list[ClaimedOutbox]:
        async with self.session_factory.begin() as session:
            rows = list(
                (
                    await session.scalars(
                        select(IngestionJobOutbox)
                        .join(IngestionJob, IngestionJob.id == IngestionJobOutbox.job_id)
                        .where(
                            IngestionJobOutbox.completed_at.is_(None),
                            IngestionJobOutbox.next_attempt_at <= now,
                            IngestionJob.status == IngestionJobStatus.QUEUED,
                            or_(
                                IngestionJobOutbox.lease_owner.is_(None),
                                IngestionJobOutbox.lease_expires_at <= now,
                            ),
                        )
                        .order_by(
                            IngestionJobOutbox.next_attempt_at,
                            IngestionJobOutbox.created_at,
                            IngestionJobOutbox.job_id,
                        )
                        .with_for_update(skip_locked=True)
                        .limit(batch_size)
                    )
                ).all()
            )
            for row in rows:
                row.lease_owner = owner
                row.lease_expires_at = lease_expires_at
            return [
                ClaimedOutbox(
                    job_id=row.job_id,
                    payload=dict(row.payload),
                    failure_count=row.failure_count,
                )
                for row in rows
            ]

    async def record_failed(
        self,
        *,
        job_id: UUID,
        owner: str,
        attempted_at: datetime,
        next_attempt_at: datetime,
        error: str,
    ) -> None:
        async with self.session_factory.begin() as session:
            await session.execute(
                update(IngestionJobOutbox)
                .where(
                    IngestionJobOutbox.job_id == job_id,
                    IngestionJobOutbox.lease_owner == owner,
                    IngestionJobOutbox.completed_at.is_(None),
                )
                .values(
                    attempt_count=IngestionJobOutbox.attempt_count + 1,
                    failure_count=IngestionJobOutbox.failure_count + 1,
                    last_attempt_at=attempted_at,
                    last_error=error,
                    next_attempt_at=next_attempt_at,
                    lease_owner=None,
                    lease_expires_at=None,
                )
            )

    async def record_published(
        self,
        *,
        job_id: UUID,
        owner: str,
        attempted_at: datetime,
        next_attempt_at: datetime,
        stream_id: str,
    ) -> None:
        async with self.session_factory.begin() as session:
            await session.execute(
                update(IngestionJobOutbox)
                .where(
                    IngestionJobOutbox.job_id == job_id,
                    IngestionJobOutbox.lease_owner == owner,
                    IngestionJobOutbox.completed_at.is_(None),
                )
                .values(
                    attempt_count=IngestionJobOutbox.attempt_count + 1,
                    last_attempt_at=attempted_at,
                    first_published_at=func.coalesce(
                        IngestionJobOutbox.first_published_at, attempted_at
                    ),
                    last_published_at=attempted_at,
                    last_stream_id=stream_id,
                    next_attempt_at=next_attempt_at,
                    lease_owner=None,
                    lease_expires_at=None,
                )
            )

    async def mark_completed(self, *, now: datetime) -> int:
        job_left_queue = (
            select(IngestionJob.id)
            .where(
                IngestionJob.id == IngestionJobOutbox.job_id,
                IngestionJob.status != IngestionJobStatus.QUEUED,
            )
            .exists()
        )
        async with self.session_factory.begin() as session:
            result = await session.execute(
                update(IngestionJobOutbox)
                .where(IngestionJobOutbox.completed_at.is_(None), job_left_queue)
                .values(
                    completed_at=now,
                    lease_owner=None,
                    lease_expires_at=None,
                )
            )
            return int(result.rowcount or 0)

    async def backfill_queued(self, *, batch_size: int) -> int:
        async with self.session_factory.begin() as session:
            rows = (
                await session.execute(
                    select(IngestionJob, Document.security_level)
                    .join(
                        Document,
                        (Document.id == IngestionJob.document_id)
                        & (Document.tenant_id == IngestionJob.tenant_id),
                    )
                    .outerjoin(
                        IngestionJobOutbox,
                        IngestionJobOutbox.job_id == IngestionJob.id,
                    )
                    .where(
                        IngestionJob.status == IngestionJobStatus.QUEUED,
                        IngestionJobOutbox.job_id.is_(None),
                    )
                    .order_by(IngestionJob.created_at, IngestionJob.id)
                    .with_for_update(of=IngestionJob, skip_locked=True)
                    .limit(batch_size)
                )
            ).all()
            values: list[dict[str, object]] = []
            for job, security_level in rows:
                outbox = build_ingestion_outbox(
                    job=job,
                    security_level=security_level,
                    trace_id=recovery_trace_id(job.id),
                    occurred_at=job.created_at,
                )
                values.append(
                    {
                        "job_id": outbox.job_id,
                        "tenant_id": outbox.tenant_id,
                        "payload": outbox.payload,
                        "next_attempt_at": job.created_at,
                        "created_at": job.created_at,
                    }
                )
            if not values:
                return 0
            inserted = await session.scalars(
                postgres_insert(IngestionJobOutbox)
                .values(values)
                .on_conflict_do_nothing(index_elements=[IngestionJobOutbox.job_id])
                .returning(IngestionJobOutbox.job_id)
            )
            return len(inserted.all())

    async def metrics(self) -> OutboxMetrics:
        async with self.session_factory() as session:
            aggregate = (
                await session.execute(
                    select(
                        func.count(IngestionJobOutbox.job_id),
                        func.count(IngestionJobOutbox.job_id).filter(
                            IngestionJobOutbox.first_published_at.is_(None)
                        ),
                        func.coalesce(func.sum(IngestionJobOutbox.failure_count), 0),
                        func.min(IngestionJobOutbox.created_at),
                    ).where(IngestionJobOutbox.completed_at.is_(None))
                )
            ).one()
            last_error = await session.scalar(
                select(IngestionJobOutbox.last_error)
                .where(IngestionJobOutbox.last_error.is_not(None))
                .order_by(
                    IngestionJobOutbox.last_attempt_at.desc().nullslast(),
                    IngestionJobOutbox.created_at.desc(),
                )
                .limit(1)
            )
            return OutboxMetrics(
                backlog_count=int(aggregate[0]),
                never_published_count=int(aggregate[1]),
                failure_count=int(aggregate[2]),
                oldest_created_at=aggregate[3],
                last_error=last_error,
            )
