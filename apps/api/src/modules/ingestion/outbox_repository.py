"""Short PostgreSQL transactions for ingestion outbox leasing and delivery state."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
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
        lease_seconds: float,
        batch_size: int,
    ) -> list[ClaimedOutbox]:
        async with self.session_factory.begin() as session:
            database_clock = _database_clock()
            due_outbox = (
                select(IngestionJobOutbox.job_id)
                .join(IngestionJob, IngestionJob.id == IngestionJobOutbox.job_id)
                .where(
                    IngestionJobOutbox.completed_at.is_(None),
                    IngestionJobOutbox.next_attempt_at <= database_clock.c.value,
                    IngestionJob.status == IngestionJobStatus.QUEUED,
                    or_(
                        IngestionJobOutbox.lease_owner.is_(None),
                        IngestionJobOutbox.lease_expires_at <= database_clock.c.value,
                    ),
                )
                .order_by(
                    IngestionJobOutbox.next_attempt_at,
                    IngestionJobOutbox.created_at,
                    IngestionJobOutbox.job_id,
                )
                .with_for_update(
                    of=(IngestionJobOutbox, IngestionJob),
                    skip_locked=True,
                )
                .limit(batch_size)
                .cte("due_outbox")
            )
            rows = (
                await session.execute(
                    update(IngestionJobOutbox)
                    .where(IngestionJobOutbox.job_id.in_(select(due_outbox.c.job_id)))
                    .values(
                        lease_owner=owner,
                        lease_expires_at=database_clock.c.value + timedelta(seconds=lease_seconds),
                    )
                    .returning(
                        IngestionJobOutbox.job_id,
                        IngestionJobOutbox.payload,
                        IngestionJobOutbox.failure_count,
                    )
                )
            ).all()
            return [
                ClaimedOutbox(
                    job_id=job_id,
                    payload=dict(payload),
                    failure_count=failure_count,
                )
                for job_id, payload, failure_count in rows
            ]

    async def record_failed(
        self,
        *,
        job_id: UUID,
        owner: str,
        retry_delay_seconds: float,
        error: str,
    ) -> bool:
        async with self.session_factory.begin() as session:
            database_clock = _database_clock()
            result = await session.execute(
                update(IngestionJobOutbox)
                .where(
                    IngestionJobOutbox.job_id == job_id,
                    IngestionJobOutbox.lease_owner == owner,
                    IngestionJobOutbox.lease_expires_at > database_clock.c.value,
                    IngestionJobOutbox.completed_at.is_(None),
                )
                .values(
                    attempt_count=IngestionJobOutbox.attempt_count + 1,
                    failure_count=IngestionJobOutbox.failure_count + 1,
                    last_attempt_at=database_clock.c.value,
                    last_error=error,
                    next_attempt_at=database_clock.c.value + timedelta(seconds=retry_delay_seconds),
                    lease_owner=None,
                    lease_expires_at=None,
                )
            )
            return result.rowcount == 1

    async def record_published(
        self,
        *,
        job_id: UUID,
        owner: str,
        republish_delay_seconds: float,
        stream_id: str,
    ) -> bool:
        async with self.session_factory.begin() as session:
            database_clock = _database_clock()
            result = await session.execute(
                update(IngestionJobOutbox)
                .where(
                    IngestionJobOutbox.job_id == job_id,
                    IngestionJobOutbox.lease_owner == owner,
                    IngestionJobOutbox.lease_expires_at > database_clock.c.value,
                    IngestionJobOutbox.completed_at.is_(None),
                )
                .values(
                    attempt_count=IngestionJobOutbox.attempt_count + 1,
                    last_attempt_at=database_clock.c.value,
                    first_published_at=func.coalesce(
                        IngestionJobOutbox.first_published_at, database_clock.c.value
                    ),
                    last_published_at=database_clock.c.value,
                    last_stream_id=stream_id,
                    next_attempt_at=database_clock.c.value
                    + timedelta(seconds=republish_delay_seconds),
                    lease_owner=None,
                    lease_expires_at=None,
                )
            )
            return result.rowcount == 1

    async def mark_completed(self) -> int:
        job_left_queue = (
            select(IngestionJob.id)
            .where(
                IngestionJob.id == IngestionJobOutbox.job_id,
                IngestionJob.status != IngestionJobStatus.QUEUED,
            )
            .exists()
        )
        async with self.session_factory.begin() as session:
            database_clock = _database_clock()
            result = await session.execute(
                update(IngestionJobOutbox)
                .where(
                    IngestionJobOutbox.completed_at.is_(None),
                    job_left_queue,
                    or_(
                        IngestionJobOutbox.lease_owner.is_(None),
                        IngestionJobOutbox.lease_expires_at <= database_clock.c.value,
                    ),
                )
                .values(
                    completed_at=database_clock.c.value,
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
                .where(
                    IngestionJobOutbox.completed_at.is_(None),
                    IngestionJobOutbox.last_error.is_not(None),
                )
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


def _database_clock():
    return select(func.clock_timestamp().label("value")).cte("database_clock")
