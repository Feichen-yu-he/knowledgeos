"""Short PostgreSQL transactions for leased document object-write recovery."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from uuid import UUID

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from modules.document.models import Document
from modules.document.object_write import (
    DocumentObjectWriteIntent,
    ObjectWriteIdentity,
    ObjectWriteState,
)
from modules.ingestion.models import IngestionJob, IngestionJobType
from modules.ingestion.outbox import (
    INGESTION_EVENT_VERSION,
    INGESTION_QUEUED_EVENT_TYPE,
    IngestionJobOutbox,
)

_RECONCILABLE_STATES = (
    ObjectWriteState.RESERVED,
    ObjectWriteState.OBJECT_VERIFIED,
    ObjectWriteState.CLEANUP_PENDING,
)
_UNRESOLVED_STATES = (*_RECONCILABLE_STATES, ObjectWriteState.MANUAL_REVIEW)


@dataclass(frozen=True, slots=True)
class ClaimedObjectWrite:
    identity: ObjectWriteIdentity
    state: ObjectWriteState
    cleanup_after: datetime
    failure_count: int
    database_now: datetime
    attempt_count: int = 0


class ReferenceStatus(StrEnum):
    ABSENT = "absent"
    EXACT = "exact"
    CONFLICT = "conflict"


@dataclass(frozen=True, slots=True)
class ReferenceInspection:
    status: ReferenceStatus
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class ObjectWriteMetrics:
    backlog_count: int
    manual_review_count: int
    failure_count: int
    oldest_unresolved_at: datetime | None
    last_error: str | None


class PostgresObjectWriteRepository:
    """Own recovery claims, authoritative reference reads, and leased writeback."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self.session_factory = session_factory

    async def claim_due(
        self,
        *,
        owner: str,
        lease_seconds: float,
        batch_size: int,
    ) -> list[ClaimedObjectWrite]:
        async with self.session_factory.begin() as session:
            database_clock = _database_clock()
            due_intents = (
                select(
                    DocumentObjectWriteIntent.id.label("intent_id"),
                    database_clock.c.value.label("database_now"),
                )
                .where(
                    DocumentObjectWriteIntent.state.in_(_RECONCILABLE_STATES),
                    DocumentObjectWriteIntent.cleanup_after.is_not(None),
                    DocumentObjectWriteIntent.next_attempt_at <= database_clock.c.value,
                    or_(
                        DocumentObjectWriteIntent.lease_owner.is_(None),
                        DocumentObjectWriteIntent.lease_expires_at <= database_clock.c.value,
                    ),
                )
                .order_by(
                    DocumentObjectWriteIntent.next_attempt_at,
                    DocumentObjectWriteIntent.created_at,
                    DocumentObjectWriteIntent.id,
                )
                .with_for_update(of=DocumentObjectWriteIntent, skip_locked=True)
                .limit(batch_size)
                .cte("due_object_write_intents")
            )
            rows = (
                await session.execute(
                    update(DocumentObjectWriteIntent)
                    .where(DocumentObjectWriteIntent.id == due_intents.c.intent_id)
                    .values(
                        lease_owner=owner,
                        lease_expires_at=due_intents.c.database_now
                        + timedelta(seconds=lease_seconds),
                    )
                    .returning(
                        DocumentObjectWriteIntent.id,
                        DocumentObjectWriteIntent.document_id,
                        DocumentObjectWriteIntent.ingestion_job_id,
                        DocumentObjectWriteIntent.tenant_id,
                        DocumentObjectWriteIntent.knowledge_base_id,
                        DocumentObjectWriteIntent.document_family_id,
                        DocumentObjectWriteIntent.version,
                        DocumentObjectWriteIntent.source_document_id,
                        DocumentObjectWriteIntent.object_key,
                        DocumentObjectWriteIntent.expected_checksum,
                        DocumentObjectWriteIntent.file_size_bytes,
                        DocumentObjectWriteIntent.mime_type,
                        DocumentObjectWriteIntent.state,
                        DocumentObjectWriteIntent.cleanup_after,
                        DocumentObjectWriteIntent.failure_count,
                        DocumentObjectWriteIntent.attempt_count,
                        due_intents.c.database_now,
                        DocumentObjectWriteIntent.next_attempt_at,
                        DocumentObjectWriteIntent.created_at,
                    )
                )
            ).all()
            rows.sort(key=lambda row: (row.next_attempt_at, row.created_at, row.id))
            return [
                ClaimedObjectWrite(
                    identity=ObjectWriteIdentity(
                        intent_id=row.id,
                        document_id=row.document_id,
                        ingestion_job_id=row.ingestion_job_id,
                        tenant_id=row.tenant_id,
                        knowledge_base_id=row.knowledge_base_id,
                        document_family_id=row.document_family_id,
                        version=row.version,
                        source_document_id=row.source_document_id,
                        object_key=row.object_key,
                        expected_checksum=row.expected_checksum,
                        file_size_bytes=row.file_size_bytes,
                        mime_type=row.mime_type,
                    ),
                    state=row.state,
                    cleanup_after=row.cleanup_after,
                    failure_count=row.failure_count,
                    database_now=row.database_now,
                    attempt_count=row.attempt_count,
                )
                for row in rows
            ]

    async def inspect_reference(self, *, intent_id: UUID) -> ReferenceInspection:
        async with self.session_factory() as session:
            intent = await session.get(DocumentObjectWriteIntent, intent_id)
            if intent is None:
                return ReferenceInspection(
                    ReferenceStatus.CONFLICT,
                    "object write intent is absent",
                )
            identity = _identity_from_intent(intent)
            document = await session.get(Document, identity.document_id)
            job = await session.get(IngestionJob, identity.ingestion_job_id)
            outbox = await session.get(IngestionJobOutbox, identity.ingestion_job_id)
            object_key_references = list(
                (
                    await session.scalars(
                        select(Document)
                        .where(Document.object_key == identity.object_key)
                        .order_by(Document.id)
                    )
                ).all()
            )

        if any(reference.id != identity.document_id for reference in object_key_references):
            return ReferenceInspection(
                ReferenceStatus.CONFLICT,
                "another document references the intent object key",
            )
        if document is None and job is None and outbox is None:
            return ReferenceInspection(ReferenceStatus.ABSENT)
        if document is None or job is None or outbox is None:
            return ReferenceInspection(
                ReferenceStatus.CONFLICT,
                "document reference facts are incomplete",
            )
        if not _reference_matches(
            identity=identity,
            document=document,
            job=job,
            outbox=outbox,
        ):
            return ReferenceInspection(
                ReferenceStatus.CONFLICT,
                "document reference facts conflict with the object write intent",
            )
        return ReferenceInspection(ReferenceStatus.EXACT)

    async def renew_lease_for_delete(
        self,
        *,
        intent_id: UUID,
        owner: str,
        lease_seconds: float,
    ) -> bool:
        """Renew only a current live lease immediately before destructive storage work."""
        database_clock = _database_clock()
        return await self._record_state(
            intent_id=intent_id,
            owner=owner,
            database_clock=database_clock,
            values={
                "lease_expires_at": database_clock.c.value + timedelta(seconds=lease_seconds),
            },
        )

    async def record_referenced(self, *, intent_id: UUID, owner: str) -> bool:
        database_clock = _database_clock()
        return await self._record_state(
            intent_id=intent_id,
            owner=owner,
            database_clock=database_clock,
            values={
                "state": ObjectWriteState.REFERENCED,
                "referenced_at": database_clock.c.value,
                "cleanup_after": None,
                "completed_at": database_clock.c.value,
                "last_error": None,
                "lease_owner": None,
                "lease_expires_at": None,
            },
        )

    async def defer_until_grace(
        self,
        *,
        intent_id: UUID,
        owner: str,
        cleanup_after: datetime,
    ) -> bool:
        database_clock = _database_clock()
        return await self._record_state(
            intent_id=intent_id,
            owner=owner,
            database_clock=database_clock,
            values={
                "state": ObjectWriteState.CLEANUP_PENDING,
                "next_attempt_at": cleanup_after,
                "cleanup_after": cleanup_after,
                "lease_owner": None,
                "lease_expires_at": None,
            },
        )

    async def record_cleaned(self, *, intent_id: UUID, owner: str) -> bool:
        database_clock = _database_clock()
        return await self._record_state(
            intent_id=intent_id,
            owner=owner,
            database_clock=database_clock,
            values={
                "state": ObjectWriteState.CLEANED,
                "referenced_at": None,
                "cleanup_after": None,
                "completed_at": database_clock.c.value,
                "last_error": None,
                "lease_owner": None,
                "lease_expires_at": None,
            },
        )

    async def record_manual_review(
        self,
        *,
        intent_id: UUID,
        owner: str,
        error: str,
    ) -> bool:
        database_clock = _database_clock()
        return await self._record_state(
            intent_id=intent_id,
            owner=owner,
            database_clock=database_clock,
            values={
                "state": ObjectWriteState.MANUAL_REVIEW,
                "referenced_at": None,
                "cleanup_after": None,
                "completed_at": database_clock.c.value,
                "last_attempt_at": database_clock.c.value,
                "last_error": _bounded_error(error),
                "lease_owner": None,
                "lease_expires_at": None,
            },
        )

    async def record_failed(
        self,
        *,
        intent_id: UUID,
        owner: str,
        retry_delay_seconds: float,
        error: str,
    ) -> bool:
        database_clock = _database_clock()
        return await self._record_state(
            intent_id=intent_id,
            owner=owner,
            database_clock=database_clock,
            values={
                "attempt_count": DocumentObjectWriteIntent.attempt_count + 1,
                "failure_count": DocumentObjectWriteIntent.failure_count + 1,
                "last_attempt_at": database_clock.c.value,
                "last_error": _bounded_error(error),
                "next_attempt_at": database_clock.c.value + timedelta(seconds=retry_delay_seconds),
                "lease_owner": None,
                "lease_expires_at": None,
            },
        )

    async def record_failed_manual_review(
        self,
        *,
        intent_id: UUID,
        owner: str,
        error: str,
    ) -> bool:
        """Atomically count the terminal failed attempt and enter manual review."""
        database_clock = _database_clock()
        return await self._record_state(
            intent_id=intent_id,
            owner=owner,
            database_clock=database_clock,
            values={
                "state": ObjectWriteState.MANUAL_REVIEW,
                "attempt_count": DocumentObjectWriteIntent.attempt_count + 1,
                "failure_count": DocumentObjectWriteIntent.failure_count + 1,
                "referenced_at": None,
                "cleanup_after": None,
                "completed_at": database_clock.c.value,
                "last_attempt_at": database_clock.c.value,
                "last_error": _bounded_error(error),
                "lease_owner": None,
                "lease_expires_at": None,
            },
        )

    async def metrics(self) -> ObjectWriteMetrics:
        async with self.session_factory() as session:
            aggregate = (
                await session.execute(
                    select(
                        func.count(DocumentObjectWriteIntent.id),
                        func.count(DocumentObjectWriteIntent.id).filter(
                            DocumentObjectWriteIntent.state == ObjectWriteState.MANUAL_REVIEW
                        ),
                        func.coalesce(func.sum(DocumentObjectWriteIntent.failure_count), 0),
                        func.min(DocumentObjectWriteIntent.created_at),
                    ).where(DocumentObjectWriteIntent.state.in_(_UNRESOLVED_STATES))
                )
            ).one()
            last_error = await session.scalar(
                select(DocumentObjectWriteIntent.last_error)
                .where(
                    DocumentObjectWriteIntent.state.in_(_UNRESOLVED_STATES),
                    DocumentObjectWriteIntent.last_error.is_not(None),
                )
                .order_by(
                    DocumentObjectWriteIntent.last_attempt_at.desc().nullslast(),
                    DocumentObjectWriteIntent.created_at.desc(),
                )
                .limit(1)
            )
        return ObjectWriteMetrics(
            backlog_count=int(aggregate[0]),
            manual_review_count=int(aggregate[1]),
            failure_count=int(aggregate[2]),
            oldest_unresolved_at=aggregate[3],
            last_error=last_error,
        )

    async def _record_state(
        self,
        *,
        intent_id: UUID,
        owner: str,
        database_clock,
        values: dict[str, object],
    ) -> bool:
        async with self.session_factory.begin() as session:
            result = await session.execute(
                update(DocumentObjectWriteIntent)
                .where(
                    DocumentObjectWriteIntent.id == intent_id,
                    DocumentObjectWriteIntent.lease_owner == owner,
                    DocumentObjectWriteIntent.lease_expires_at > database_clock.c.value,
                    DocumentObjectWriteIntent.state.in_(_RECONCILABLE_STATES),
                )
                .values(**values)
            )
            return result.rowcount == 1


def _database_clock():
    return select(func.clock_timestamp().label("value")).cte("database_clock")


def _identity_from_intent(intent: DocumentObjectWriteIntent) -> ObjectWriteIdentity:
    return ObjectWriteIdentity(
        intent_id=intent.id,
        document_id=intent.document_id,
        ingestion_job_id=intent.ingestion_job_id,
        tenant_id=intent.tenant_id,
        knowledge_base_id=intent.knowledge_base_id,
        document_family_id=intent.document_family_id,
        version=intent.version,
        source_document_id=intent.source_document_id,
        object_key=intent.object_key,
        expected_checksum=intent.expected_checksum,
        file_size_bytes=intent.file_size_bytes,
        mime_type=intent.mime_type,
    )


def _reference_matches(
    *,
    identity: ObjectWriteIdentity,
    document: Document,
    job: IngestionJob,
    outbox: IngestionJobOutbox,
) -> bool:
    if (
        document.id != identity.document_id
        or document.tenant_id != identity.tenant_id
        or document.knowledge_base_id != identity.knowledge_base_id
        or document.document_family_id != identity.document_family_id
        or document.version != identity.version
        or document.object_key != identity.object_key
        or document.checksum != identity.expected_checksum
        or document.file_size_bytes != identity.file_size_bytes
        or document.mime_type != identity.mime_type
    ):
        return False
    if (
        job.id != identity.ingestion_job_id
        or job.tenant_id != identity.tenant_id
        or job.document_id != identity.document_id
        or job.job_type is not IngestionJobType.INGEST
    ):
        return False
    payload = outbox.payload
    if not isinstance(payload, Mapping):
        return False
    return (
        outbox.job_id == identity.ingestion_job_id
        and outbox.tenant_id == identity.tenant_id
        and payload.get("event_version") == INGESTION_EVENT_VERSION
        and payload.get("event_type") == INGESTION_QUEUED_EVENT_TYPE
        and payload.get("job_id") == str(identity.ingestion_job_id)
        and payload.get("tenant_id") == str(identity.tenant_id)
        and payload.get("document_id") == str(identity.document_id)
        and payload.get("job_type") == IngestionJobType.INGEST.value
    )


def _bounded_error(error: str) -> str:
    return error[:1000]
