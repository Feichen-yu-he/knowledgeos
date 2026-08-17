"""SQLAlchemy mappings and transactions for authoritative ingestion state."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum,
    Float,
    Integer,
    String,
    Text,
    delete,
    or_,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from processing.simhash import decode_fingerprint, hamming_distance


def _enum_values(enum_class: type[StrEnum]) -> list[str]:
    return [member.value for member in enum_class]


class Base(DeclarativeBase):
    pass


class DocumentStatus(StrEnum):
    UPLOADED = "uploaded"
    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"
    DELETED = "deleted"


class SourceType(StrEnum):
    UPLOAD = "upload"
    CONNECTOR = "connector"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class RunningRecoveryStatus(StrEnum):
    ACTIVE = "active"
    RECOVERED = "recovered"
    EXHAUSTED = "exhausted"


class DocumentRecord(Base):
    __tablename__ = "documents"
    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(nullable=False)
    knowledge_base_id: Mapped[UUID] = mapped_column(nullable=False)
    document_family_id: Mapped[UUID] = mapped_column(nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False)
    status: Mapped[DocumentStatus] = mapped_column(
        Enum(
            DocumentStatus,
            name="document_status",
            native_enum=True,
            values_callable=_enum_values,
        ),
        nullable=False,
    )
    original_filename: Mapped[str] = mapped_column(String(512), nullable=False)
    object_key: Mapped[str] = mapped_column(String(1024), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(255), nullable=False)
    source_type: Mapped[SourceType] = mapped_column(
        Enum(
            SourceType,
            name="document_source_type",
            native_enum=True,
            values_callable=_enum_values,
        ),
        nullable=False,
    )
    checksum: Mapped[str] = mapped_column(String(128), nullable=False)
    failure_reason: Mapped[str | None] = mapped_column(String(2000))
    quality_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    created_by_user_id: Mapped[UUID] = mapped_column(nullable=False)
    security_level: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class JobRecord(Base):
    __tablename__ = "ingestion_jobs"
    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(nullable=False)
    document_id: Mapped[UUID] = mapped_column(nullable=False)
    job_type: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[JobStatus] = mapped_column(
        Enum(
            JobStatus,
            name="ingestion_job_status",
            native_enum=True,
            values_callable=_enum_values,
        ),
        nullable=False,
    )
    current_stage: Mapped[str] = mapped_column(String(64), nullable=False)
    progress: Mapped[int] = mapped_column(Integer, nullable=False)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False)
    max_retries: Mapped[int] = mapped_column(Integer, nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(128))
    error_message: Mapped[str | None] = mapped_column(String(2000))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ChunkRecord(Base):
    __tablename__ = "document_chunks"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(nullable=False)
    document_id: Mapped[UUID] = mapped_column(nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    search_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    parent_chunk_id: Mapped[UUID | None] = mapped_column(nullable=True)
    quality_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    title: Mapped[str | None] = mapped_column(String(512))
    section_path: Mapped[list[str] | None] = mapped_column(JSONB)
    page_number: Mapped[int | None] = mapped_column(Integer)
    char_start: Mapped[int | None] = mapped_column(Integer)
    char_end: Mapped[int | None] = mapped_column(Integer)
    metadata_json: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)


class Repository:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self.session_factory = session_factory

    async def read_validated(
        self, *, job_id: UUID, tenant_id: UUID
    ) -> tuple[JobRecord, DocumentRecord] | None:
        async with self.session_factory() as session:
            job = await session.scalar(select(JobRecord).where(JobRecord.id == job_id))
            if not job or job.tenant_id != tenant_id:
                return None
            document = await session.scalar(
                select(DocumentRecord).where(DocumentRecord.id == job.document_id)
            )
            if not document or document.tenant_id != tenant_id:
                return None
            return job, document

    async def find_near_duplicates(
        self,
        *,
        tenant_id: UUID,
        knowledge_base_id: UUID,
        exclude_document_id: UUID,
        exclude_document_family_id: UUID,
        fingerprint: str,
        threshold: int,
    ) -> list[UUID]:
        """Return ready, current documents whose SimHash is within ``threshold`` bits.

        Same-family documents are excluded so a version replacement is never blocked as
        a duplicate; non-current documents are excluded so superseded versions never win.
        """
        candidate = decode_fingerprint(fingerprint)
        async with self.session_factory() as session:
            rows = await session.execute(
                select(DocumentRecord.id, DocumentRecord.fingerprint).where(
                    DocumentRecord.tenant_id == tenant_id,
                    DocumentRecord.knowledge_base_id == knowledge_base_id,
                    DocumentRecord.id != exclude_document_id,
                    DocumentRecord.document_family_id != exclude_document_family_id,
                    DocumentRecord.status == DocumentStatus.READY,
                    DocumentRecord.is_current.is_(True),
                    DocumentRecord.fingerprint.is_not(None),
                )
            )
            return [
                document_id
                for document_id, stored in rows
                if stored is not None
                and hamming_distance(candidate, decode_fingerprint(stored)) <= threshold
            ]

    async def claim(self, job_id: UUID, *, preserve_document_status: bool = False) -> bool:
        """Atomically claim a queued job.

        Delete jobs are claimed with ``preserve_document_status`` so the API's
        authoritative soft-delete marker is never changed back to processing.
        """
        now = datetime.now(UTC)
        async with self.session_factory.begin() as session:
            result = await session.execute(
                update(JobRecord)
                .where(JobRecord.id == job_id, JobRecord.status == JobStatus.QUEUED)
                .values(
                    status=JobStatus.RUNNING, started_at=now, current_stage="validating", progress=1
                )
            )
            if not result.rowcount:
                return False
            if not preserve_document_status:
                job = await session.get(JobRecord, job_id)
                assert job is not None
                await session.execute(
                    update(DocumentRecord)
                    .where(
                        DocumentRecord.id == job.document_id,
                        DocumentRecord.status != DocumentStatus.DELETED,
                    )
                    .values(status=DocumentStatus.PROCESSING, failure_reason=None)
                )
        return True

    async def progress(self, job_id: UUID, stage: str, progress: int) -> None:
        async with self.session_factory.begin() as session:
            await session.execute(
                update(JobRecord)
                .where(JobRecord.id == job_id, JobRecord.status == JobStatus.RUNNING)
                .values(current_stage=stage, progress=progress)
            )

    async def recover_stale_running(
        self,
        *,
        job_id: UUID,
        document_id: UUID,
        after_seconds: int,
        preserve_document_status: bool = False,
    ) -> RunningRecoveryStatus:
        """Return a crashed running job to queued, or durably fail it when retries are exhausted."""
        now = datetime.now(UTC)
        cutoff = now.timestamp() - after_seconds
        stale_before = datetime.fromtimestamp(cutoff, UTC)
        stale_condition = or_(JobRecord.started_at.is_(None), JobRecord.started_at <= stale_before)
        async with self.session_factory.begin() as session:
            recovered = await session.execute(
                update(JobRecord)
                .where(
                    JobRecord.id == job_id,
                    JobRecord.status == JobStatus.RUNNING,
                    stale_condition,
                    JobRecord.retry_count < JobRecord.max_retries,
                )
                .values(
                    status=JobStatus.QUEUED,
                    current_stage="recovered",
                    progress=0,
                    started_at=None,
                    retry_count=JobRecord.retry_count + 1,
                )
            )
            if recovered.rowcount:
                return RunningRecoveryStatus.RECOVERED
            exhausted = await session.execute(
                update(JobRecord)
                .where(
                    JobRecord.id == job_id,
                    JobRecord.status == JobStatus.RUNNING,
                    stale_condition,
                    JobRecord.retry_count >= JobRecord.max_retries,
                )
                .values(
                    status=JobStatus.FAILED,
                    current_stage="failed",
                    completed_at=now,
                    error_code="worker_recovery_exhausted",
                    error_message="Worker recovery retries were exhausted",
                )
            )
            if exhausted.rowcount:
                if not preserve_document_status:
                    await session.execute(
                        update(DocumentRecord)
                        .where(DocumentRecord.id == document_id)
                        .values(
                            status=DocumentStatus.FAILED,
                            failure_reason="Worker recovery retries were exhausted",
                        )
                    )
                return RunningRecoveryStatus.EXHAUSTED
        return RunningRecoveryStatus.ACTIVE

    async def succeed(
        self,
        *,
        job_id: UUID,
        document_id: UUID,
        chunks: list[ChunkRecord],
        fingerprint: str | None = None,
        quality_score: float | None = None,
        security_level: int = 1,
    ) -> list[UUID]:
        """Persist chunks and promote a replacement only after its vectors are durable.

        A non-current candidate cannot replace the active version until this single database
        transaction succeeds.  The returned ids are safe for best-effort vector cleanup only
        after the authoritative switch has committed; retrieval remains fail-closed through the
        API's ``is_current`` filter if cleanup is delayed.
        """
        now = datetime.now(UTC)
        async with self.session_factory.begin() as session:
            await session.execute(delete(ChunkRecord).where(ChunkRecord.document_id == document_id))
            session.add_all(chunks)
            await session.execute(
                update(JobRecord)
                .where(JobRecord.id == job_id, JobRecord.status == JobStatus.RUNNING)
                .values(
                    status=JobStatus.SUCCEEDED,
                    current_stage="completed",
                    progress=100,
                    completed_at=now,
                    error_code=None,
                    error_message=None,
                )
            )
            document = await session.get(DocumentRecord, document_id)
            assert document is not None
            superseded_document_ids: list[UUID] = []
            if not document.is_current:
                superseded_document_ids = list(
                    (
                        await session.scalars(
                            select(DocumentRecord.id).where(
                                DocumentRecord.tenant_id == document.tenant_id,
                                DocumentRecord.knowledge_base_id == document.knowledge_base_id,
                                DocumentRecord.document_family_id == document.document_family_id,
                                DocumentRecord.id != document.id,
                                DocumentRecord.is_current.is_(True),
                            )
                        )
                    ).all()
                )
                if superseded_document_ids:
                    await session.execute(
                        update(DocumentRecord)
                        .where(DocumentRecord.id.in_(superseded_document_ids))
                        .values(is_current=False)
                    )
            await session.execute(
                update(DocumentRecord)
                .where(DocumentRecord.id == document_id)
                .values(
                    status=DocumentStatus.READY,
                    failure_reason=None,
                    is_current=True,
                    fingerprint=fingerprint,
                    quality_score=quality_score,
                    security_level=security_level,
                )
            )
        return superseded_document_ids

    async def succeed_delete(self, *, job_id: UUID) -> None:
        """Persist a completed delete job without touching soft-deleted document data."""
        now = datetime.now(UTC)
        async with self.session_factory.begin() as session:
            await session.execute(
                update(JobRecord)
                .where(JobRecord.id == job_id, JobRecord.status == JobStatus.RUNNING)
                .values(
                    status=JobStatus.SUCCEEDED,
                    current_stage="completed",
                    progress=100,
                    completed_at=now,
                    error_code=None,
                    error_message=None,
                )
            )

    async def fail_delete(self, *, job_id: UUID, code: str, message: str) -> None:
        """Persist a failed delete job while retaining Document.status=deleted and its chunks."""
        now = datetime.now(UTC)
        async with self.session_factory.begin() as session:
            await session.execute(
                update(JobRecord)
                .where(JobRecord.id == job_id, JobRecord.status == JobStatus.RUNNING)
                .values(
                    status=JobStatus.FAILED,
                    current_stage="failed",
                    completed_at=now,
                    error_code=code,
                    error_message=message[:2000],
                )
            )

    async def fail(self, *, job_id: UUID, document_id: UUID, code: str, message: str) -> None:
        now = datetime.now(UTC)
        async with self.session_factory.begin() as session:
            await session.execute(
                update(JobRecord)
                .where(JobRecord.id == job_id, JobRecord.status == JobStatus.RUNNING)
                .values(
                    status=JobStatus.FAILED,
                    current_stage="failed",
                    completed_at=now,
                    error_code=code,
                    error_message=message[:2000],
                )
            )
            await session.execute(
                update(DocumentRecord)
                .where(DocumentRecord.id == document_id)
                .values(status=DocumentStatus.FAILED, failure_reason=message[:2000])
            )


def make_repository(database_url: str) -> tuple[Repository, object]:
    engine = create_async_engine(database_url, pool_pre_ping=True)
    return Repository(async_sessionmaker(engine, expire_on_commit=False)), engine
