"""Recoverable reservation, storage verification, and document finalization."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from sqlalchemy import DateTime, cast, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clients.object_storage import ObjectStorageClient, ObjectStorageError, StoredObject
from core.config import get_settings
from modules.document.models import Document, DocumentSourceType, DocumentStatus
from modules.document.object_write import (
    UNRESOLVED_OBJECT_WRITE_STATES,
    DocumentObjectWriteIntent,
    ObjectWriteIdentity,
    ObjectWriteState,
)
from modules.identity.auth_service import CurrentUser
from modules.ingestion.models import IngestionJob, IngestionJobStatus, IngestionJobType
from modules.ingestion.outbox import (
    INGESTION_EVENT_VERSION,
    INGESTION_QUEUED_EVENT_TYPE,
    IngestionJobOutbox,
    stage_ingestion_outbox,
)
from modules.knowledge_base.models import (
    KnowledgeBase,
    KnowledgeBaseMember,
    KnowledgeBaseMemberRole,
    KnowledgeBaseStatus,
)
from modules.knowledge_base.service import (
    KnowledgeBaseForbiddenError,
    KnowledgeBaseNotFoundError,
    has_tenant_management_role,
)

if TYPE_CHECKING:
    from modules.document.service import ValidatedUpload

_SESSION_FACTORY_INFO_KEY = "document_object_write_session_factory"
_UPLOAD_MEMBER_ROLES = frozenset({KnowledgeBaseMemberRole.OWNER, KnowledgeBaseMemberRole.EDITOR})


class ObjectWriteUnavailableError(RuntimeError):
    """The write outcome cannot be proven safe from authoritative systems."""


class ObjectWriteConflictError(ValueError):
    """The family or immutable destination conflicts with this reservation."""


@dataclass(frozen=True, slots=True)
class ReservedObjectWrite:
    identity: ObjectWriteIdentity
    original_filename: str
    safe_filename: str
    security_level: int
    owner: str | None
    effective_date: date | None
    expiry_date: date | None
    created_by_user_id: UUID


@dataclass(frozen=True, slots=True)
class FinalizedObjectWrite:
    document: Document
    ingestion_job: IngestionJob


def bind_object_write_session_factory(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """Make the request's authoritative factory available to reservation commit readback."""
    session.info[_SESSION_FACTORY_INFO_KEY] = session_factory


async def reserve_initial_write(
    session: AsyncSession,
    *,
    current_user: CurrentUser,
    knowledge_base_id: UUID,
    upload: ValidatedUpload,
    security_level: int,
    owner: str | None,
    effective_date: date | None,
    expiry_date: date | None,
) -> ReservedObjectWrite:
    """Commit a durable initial-upload reservation before any object-store operation."""
    knowledge_base = await _get_uploadable_knowledge_base(
        session, current_user=current_user, knowledge_base_id=knowledge_base_id
    )
    normalized_owner = _normalize_owner(owner)
    _validate_dates(effective_date, expiry_date)

    identity = _new_identity(
        tenant_id=current_user.auth.tenant_id,
        knowledge_base_id=knowledge_base.id,
        document_family_id=uuid4(),
        version=1,
        source_document_id=None,
        upload=upload,
    )
    reservation = ReservedObjectWrite(
        identity=identity,
        original_filename=upload.original_filename,
        safe_filename=upload.safe_filename,
        security_level=security_level,
        owner=normalized_owner,
        effective_date=effective_date,
        expiry_date=expiry_date,
        created_by_user_id=current_user.auth.user_id,
    )
    grace_boundary = await _reservation_grace_boundary(session)
    session.add(
        _new_intent(
            reservation=reservation,
            trace_id=current_user.auth.trace_id,
            grace_boundary=grace_boundary,
        )
    )
    await _commit_reservation(session, identity=identity, grace_boundary=grace_boundary)
    return reservation


async def reserve_version_write(
    session: AsyncSession,
    *,
    current_user: CurrentUser,
    document_id: UUID,
    upload: ValidatedUpload,
    security_level: int,
    owner: str | None,
    effective_date: date | None,
    expiry_date: date | None,
) -> ReservedObjectWrite:
    """Lock and validate a family, then release it by committing one durable intent."""
    source = await session.scalar(
        select(Document)
        .where(
            Document.id == document_id,
            Document.tenant_id == current_user.auth.tenant_id,
        )
        .with_for_update()
    )
    if source is None:
        from modules.document.service import DocumentNotFoundError

        raise DocumentNotFoundError

    await _get_uploadable_knowledge_base(
        session,
        current_user=current_user,
        knowledge_base_id=source.knowledge_base_id,
    )
    _require_replaceable_source(source)

    family_documents = list(
        (
            await session.scalars(
                select(Document)
                .where(
                    Document.tenant_id == source.tenant_id,
                    Document.knowledge_base_id == source.knowledge_base_id,
                    Document.document_family_id == source.document_family_id,
                )
                .with_for_update()
            )
        ).all()
    )
    if any(
        not item.is_current and item.status in {DocumentStatus.UPLOADED, DocumentStatus.PROCESSING}
        for item in family_documents
    ):
        raise ObjectWriteConflictError("A replacement version is already being processed")

    unresolved = await session.scalar(
        select(DocumentObjectWriteIntent).where(
            DocumentObjectWriteIntent.tenant_id == source.tenant_id,
            DocumentObjectWriteIntent.knowledge_base_id == source.knowledge_base_id,
            DocumentObjectWriteIntent.document_family_id == source.document_family_id,
            DocumentObjectWriteIntent.state.in_(UNRESOLVED_OBJECT_WRITE_STATES),
        )
    )
    if unresolved is not None:
        raise ObjectWriteConflictError("A replacement version is already being processed")

    latest_reserved_version = await session.scalar(
        select(func.max(DocumentObjectWriteIntent.version)).where(
            DocumentObjectWriteIntent.tenant_id == source.tenant_id,
            DocumentObjectWriteIntent.knowledge_base_id == source.knowledge_base_id,
            DocumentObjectWriteIntent.document_family_id == source.document_family_id,
        )
    )
    next_version = (
        max(max(item.version for item in family_documents), latest_reserved_version or 0) + 1
    )
    normalized_owner = source.owner if owner is None else _normalize_owner(owner)
    inherited_effective_date = source.effective_date if effective_date is None else effective_date
    inherited_expiry_date = source.expiry_date if expiry_date is None else expiry_date
    _validate_dates(inherited_effective_date, inherited_expiry_date)

    identity = _new_identity(
        tenant_id=source.tenant_id,
        knowledge_base_id=source.knowledge_base_id,
        document_family_id=source.document_family_id,
        version=next_version,
        source_document_id=source.id,
        upload=upload,
    )
    reservation = ReservedObjectWrite(
        identity=identity,
        original_filename=upload.original_filename,
        safe_filename=upload.safe_filename,
        security_level=security_level,
        owner=normalized_owner,
        effective_date=inherited_effective_date,
        expiry_date=inherited_expiry_date,
        created_by_user_id=current_user.auth.user_id,
    )
    grace_boundary = await _reservation_grace_boundary(session)
    session.add(
        _new_intent(
            reservation=reservation,
            trace_id=current_user.auth.trace_id,
            grace_boundary=grace_boundary,
        )
    )
    await _commit_reservation(session, identity=identity, grace_boundary=grace_boundary)
    return reservation


async def write_and_finalize(
    session: AsyncSession,
    *,
    session_factory: async_sessionmaker[AsyncSession],
    reservation: ReservedObjectWrite,
    upload: ValidatedUpload,
    object_storage: ObjectStorageClient,
) -> FinalizedObjectWrite:
    """Write outside row locks and atomically finalize all authoritative database facts."""
    identity = reservation.identity
    try:
        stored = await object_storage.put_bytes_if_absent(
            key=identity.object_key,
            content=upload.content,
            content_type=upload.mime_type,
            checksum_sha256=upload.checksum,
        )
    except ObjectStorageError:
        try:
            stored = await object_storage.stat_object(key=identity.object_key)
        except ObjectStorageError:
            raise ObjectWriteUnavailableError("Object storage is unavailable") from None
        if stored is None:
            raise ObjectWriteUnavailableError("Object storage is unavailable") from None

    if not _stored_object_matches(stored, identity=identity):
        await _record_manual_review(
            session_factory=session_factory,
            identity=identity,
            reason="immutable object identity mismatch",
        )
        raise ObjectWriteConflictError("Document object already exists with different content")

    await _mark_object_verified(
        session,
        session_factory=session_factory,
        identity=identity,
    )

    try:
        finalized = await _prepare_finalized_write(session, reservation=reservation)
        await session.commit()
    except BaseException as error:
        await _best_effort_rollback(session)
        try:
            readback = await readback_finalized_write(
                session_factory=session_factory, identity=identity
            )
        except ObjectWriteUnavailableError:
            if isinstance(error, asyncio.CancelledError):
                raise error from None
            raise
        if isinstance(error, asyncio.CancelledError):
            raise error from None
        if readback is not None:
            return readback
        if isinstance(error, ObjectWriteConflictError):
            raise error
        raise ObjectWriteUnavailableError("Document write outcome is unavailable") from None
    return finalized


async def readback_finalized_write(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    identity: ObjectWriteIdentity,
) -> FinalizedObjectWrite | None:
    """Reconstruct success only from one exact authoritative four-row fact set."""
    try:
        async with session_factory() as session:
            intent = await session.scalar(
                select(DocumentObjectWriteIntent)
                .where(
                    DocumentObjectWriteIntent.id == identity.intent_id,
                    DocumentObjectWriteIntent.tenant_id == identity.tenant_id,
                )
                .with_for_update()
            )
            document = await session.get(Document, identity.document_id)
            job = await session.get(IngestionJob, identity.ingestion_job_id)
            outbox = await session.get(IngestionJobOutbox, identity.ingestion_job_id)

            if intent is not None and not _intent_is_unleased(intent):
                raise ObjectWriteUnavailableError(
                    "Authoritative write readback is leased by the reconciler"
                )

            if _complete_reference_matches(
                intent=intent,
                document=document,
                job=job,
                outbox=outbox,
                identity=identity,
            ):
                return FinalizedObjectWrite(document=document, ingestion_job=job)

            if intent is not None:
                now = datetime.now(UTC)
                business_facts_absent = document is None and job is None and outbox is None
                transition_matches: Callable[[DocumentObjectWriteIntent], bool]
                if (
                    _intent_matches(intent, identity)
                    and business_facts_absent
                    and intent.state
                    in {
                        ObjectWriteState.RESERVED,
                        ObjectWriteState.OBJECT_VERIFIED,
                        ObjectWriteState.CLEANUP_PENDING,
                    }
                ):
                    reason = "finalization facts absent after ambiguous outcome"
                    cleanup_after = now + timedelta(
                        seconds=get_settings().object_write_reconciler_grace_seconds
                    )
                    intent.state = ObjectWriteState.CLEANUP_PENDING
                    intent.referenced_at = None
                    intent.cleanup_after = cleanup_after
                    intent.next_attempt_at = cleanup_after
                    intent.completed_at = None
                    intent.last_error = reason

                    def cleanup_transition_matches(
                        persisted: DocumentObjectWriteIntent,
                    ) -> bool:
                        return (
                            persisted.state is ObjectWriteState.CLEANUP_PENDING
                            and persisted.referenced_at is None
                            and persisted.cleanup_after == cleanup_after
                            and persisted.next_attempt_at == cleanup_after
                            and persisted.completed_at is None
                            and persisted.last_error == reason
                        )

                    transition_matches = cleanup_transition_matches
                else:
                    reason = "partial or mismatched finalization facts"
                    intent.state = ObjectWriteState.MANUAL_REVIEW
                    intent.referenced_at = None
                    intent.cleanup_after = None
                    intent.completed_at = now
                    intent.last_error = reason

                    def manual_transition_matches(
                        persisted: DocumentObjectWriteIntent,
                    ) -> bool:
                        return (
                            persisted.state is ObjectWriteState.MANUAL_REVIEW
                            and persisted.referenced_at is None
                            and persisted.cleanup_after is None
                            and persisted.completed_at == now
                            and persisted.last_error == reason
                        )

                    transition_matches = manual_transition_matches
                await _commit_intent_transition(
                    session,
                    session_factory=session_factory,
                    identity=identity,
                    transition_matches=transition_matches,
                )
            return None
    except ObjectWriteUnavailableError:
        raise
    except Exception:
        raise ObjectWriteUnavailableError("Authoritative write readback is unavailable") from None


async def _prepare_finalized_write(
    session: AsyncSession, *, reservation: ReservedObjectWrite
) -> FinalizedObjectWrite:
    identity = reservation.identity
    intent = await session.scalar(
        select(DocumentObjectWriteIntent)
        .where(
            DocumentObjectWriteIntent.id == identity.intent_id,
            DocumentObjectWriteIntent.tenant_id == identity.tenant_id,
        )
        .with_for_update()
    )
    if (
        intent is None
        or not _intent_matches(intent, identity)
        or intent.lease_owner is not None
        or intent.lease_expires_at is not None
        or intent.state is not ObjectWriteState.OBJECT_VERIFIED
    ):
        raise ObjectWriteConflictError("Document write reservation is not eligible")

    knowledge_base = await session.scalar(
        select(KnowledgeBase)
        .where(
            KnowledgeBase.id == identity.knowledge_base_id,
            KnowledgeBase.tenant_id == identity.tenant_id,
            KnowledgeBase.status != KnowledgeBaseStatus.DELETED,
        )
        .with_for_update()
    )
    if knowledge_base is None:
        raise ObjectWriteConflictError("Knowledge base is no longer available")

    if identity.source_document_id is not None:
        source = await session.scalar(
            select(Document)
            .where(
                Document.id == identity.source_document_id,
                Document.tenant_id == identity.tenant_id,
            )
            .with_for_update()
        )
        if (
            source is None
            or source.knowledge_base_id != identity.knowledge_base_id
            or source.document_family_id != identity.document_family_id
        ):
            raise ObjectWriteConflictError("Document family is no longer available")
        _require_replaceable_source(source)
        family_documents = list(
            (
                await session.scalars(
                    select(Document)
                    .where(
                        Document.tenant_id == identity.tenant_id,
                        Document.knowledge_base_id == identity.knowledge_base_id,
                        Document.document_family_id == identity.document_family_id,
                    )
                    .with_for_update()
                )
            ).all()
        )
        if any(
            not item.is_current
            and item.status in {DocumentStatus.UPLOADED, DocumentStatus.PROCESSING}
            for item in family_documents
        ):
            raise ObjectWriteConflictError("A replacement version is already being processed")

    document = Document(
        id=identity.document_id,
        tenant_id=identity.tenant_id,
        knowledge_base_id=identity.knowledge_base_id,
        document_family_id=identity.document_family_id,
        version=identity.version,
        is_current=identity.source_document_id is None,
        status=DocumentStatus.UPLOADED,
        source_type=DocumentSourceType.UPLOAD,
        original_filename=reservation.original_filename,
        object_key=identity.object_key,
        mime_type=identity.mime_type,
        file_size_bytes=identity.file_size_bytes,
        checksum=identity.expected_checksum,
        created_by_user_id=reservation.created_by_user_id,
        security_level=reservation.security_level,
        owner=reservation.owner,
        effective_date=reservation.effective_date,
        expiry_date=reservation.expiry_date,
    )
    job = IngestionJob(
        id=identity.ingestion_job_id,
        tenant_id=identity.tenant_id,
        document_id=identity.document_id,
        job_type=IngestionJobType.INGEST,
        status=IngestionJobStatus.QUEUED,
        current_stage="uploaded",
        progress=0,
        retry_count=0,
        max_retries=3,
    )
    session.add_all([document, job])
    await session.flush()
    stage_ingestion_outbox(
        session,
        job=job,
        security_level=document.security_level,
        trace_id=intent.trace_id,
        occurred_at=datetime.now(UTC),
    )
    now = datetime.now(UTC)
    intent.state = ObjectWriteState.REFERENCED
    intent.referenced_at = now
    intent.completed_at = now
    intent.cleanup_after = None
    intent.lease_owner = None
    intent.lease_expires_at = None
    intent.last_error = None
    await session.flush()
    return FinalizedObjectWrite(document=document, ingestion_job=job)


async def _mark_object_verified(
    session: AsyncSession,
    *,
    session_factory: async_sessionmaker[AsyncSession],
    identity: ObjectWriteIdentity,
) -> None:
    intent = await session.scalar(
        select(DocumentObjectWriteIntent)
        .where(
            DocumentObjectWriteIntent.id == identity.intent_id,
            DocumentObjectWriteIntent.tenant_id == identity.tenant_id,
        )
        .with_for_update()
    )
    if (
        intent is None
        or not _intent_matches(intent, identity)
        or intent.lease_owner is not None
        or intent.lease_expires_at is not None
        or intent.cleanup_after is None
        or intent.next_attempt_at != intent.cleanup_after
        or intent.state not in {ObjectWriteState.RESERVED, ObjectWriteState.OBJECT_VERIFIED}
    ):
        await _best_effort_rollback(session)
        raise ObjectWriteConflictError("Document write reservation is not eligible")
    if intent.state is ObjectWriteState.RESERVED:
        intent.state = ObjectWriteState.OBJECT_VERIFIED
        intent.object_verified_at = datetime.now(UTC)
        intent.last_error = None
    grace_boundary = intent.cleanup_after
    try:
        await session.commit()
    except BaseException as error:
        await _best_effort_rollback(session)
        try:
            persisted = await _read_intent(session_factory=session_factory, identity=identity)
        except ObjectWriteUnavailableError:
            if isinstance(error, asyncio.CancelledError):
                raise error from None
            raise
        if isinstance(error, asyncio.CancelledError):
            raise error from None
        if (
            persisted is not None
            and _intent_matches(persisted, identity)
            and persisted.state is ObjectWriteState.OBJECT_VERIFIED
            and persisted.lease_owner is None
            and persisted.lease_expires_at is None
            and persisted.cleanup_after == grace_boundary
            and persisted.next_attempt_at == grace_boundary
        ):
            return
        raise ObjectWriteUnavailableError("Object verification outcome is unavailable") from None


async def _commit_reservation(
    session: AsyncSession,
    *,
    identity: ObjectWriteIdentity,
    grace_boundary: datetime,
) -> None:
    try:
        await session.commit()
    except BaseException as error:
        await _best_effort_rollback(session)
        factory = _authoritative_session_factory(session)
        if factory is not None:
            try:
                persisted = await _read_intent(session_factory=factory, identity=identity)
            except ObjectWriteUnavailableError:
                if isinstance(error, asyncio.CancelledError):
                    raise error from None
                raise
            if isinstance(error, asyncio.CancelledError):
                raise error from None
            if (
                persisted is not None
                and _intent_matches(persisted, identity)
                and persisted.state is ObjectWriteState.RESERVED
                and persisted.lease_owner is None
                and persisted.lease_expires_at is None
                and persisted.cleanup_after == grace_boundary
                and persisted.next_attempt_at == grace_boundary
            ):
                return
        if isinstance(error, asyncio.CancelledError):
            raise error from None
        if isinstance(error, IntegrityError):
            raise ObjectWriteConflictError(
                "A document write is already active for this family"
            ) from None
        raise ObjectWriteUnavailableError("Document reservation outcome is unavailable") from None


async def _read_intent(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    identity: ObjectWriteIdentity,
) -> DocumentObjectWriteIntent | None:
    try:
        async with session_factory() as session:
            return await session.get(DocumentObjectWriteIntent, identity.intent_id)
    except Exception:
        raise ObjectWriteUnavailableError("Authoritative intent readback is unavailable") from None


async def _record_manual_review(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    identity: ObjectWriteIdentity,
    reason: str,
) -> None:
    try:
        async with session_factory() as session:
            intent = await session.scalar(
                select(DocumentObjectWriteIntent)
                .where(
                    DocumentObjectWriteIntent.id == identity.intent_id,
                    DocumentObjectWriteIntent.tenant_id == identity.tenant_id,
                )
                .with_for_update()
            )
            if intent is None or not _intent_matches(intent, identity):
                return
            if not _intent_is_unleased(intent):
                raise ObjectWriteUnavailableError(
                    "Object conflict writeback is leased by the reconciler"
                )
            reason = reason[:1000]
            completed_at = datetime.now(UTC)
            intent.state = ObjectWriteState.MANUAL_REVIEW
            intent.referenced_at = None
            intent.cleanup_after = None
            intent.completed_at = completed_at
            intent.last_error = reason
            await _commit_intent_transition(
                session,
                session_factory=session_factory,
                identity=identity,
                transition_matches=lambda persisted: (
                    persisted.state is ObjectWriteState.MANUAL_REVIEW
                    and persisted.referenced_at is None
                    and persisted.cleanup_after is None
                    and persisted.completed_at == completed_at
                    and persisted.last_error == reason
                ),
            )
    except Exception:
        raise ObjectWriteUnavailableError("Object conflict writeback is unavailable") from None


async def _get_uploadable_knowledge_base(
    session: AsyncSession,
    *,
    current_user: CurrentUser,
    knowledge_base_id: UUID,
) -> KnowledgeBase:
    knowledge_base = await session.scalar(
        select(KnowledgeBase).where(
            KnowledgeBase.id == knowledge_base_id,
            KnowledgeBase.tenant_id == current_user.auth.tenant_id,
            KnowledgeBase.status != KnowledgeBaseStatus.DELETED,
        )
    )
    if knowledge_base is None:
        raise KnowledgeBaseNotFoundError
    if has_tenant_management_role(current_user):
        return knowledge_base
    member_role = await session.scalar(
        select(KnowledgeBaseMember.member_role).where(
            KnowledgeBaseMember.tenant_id == current_user.auth.tenant_id,
            KnowledgeBaseMember.knowledge_base_id == knowledge_base_id,
            KnowledgeBaseMember.user_id == current_user.auth.user_id,
        )
    )
    if member_role is None:
        raise KnowledgeBaseNotFoundError
    if member_role not in _UPLOAD_MEMBER_ROLES:
        raise KnowledgeBaseForbiddenError
    return knowledge_base


def _new_identity(
    *,
    tenant_id: UUID,
    knowledge_base_id: UUID,
    document_family_id: UUID,
    version: int,
    source_document_id: UUID | None,
    upload: ValidatedUpload,
) -> ObjectWriteIdentity:
    document_id = uuid4()
    return ObjectWriteIdentity(
        intent_id=uuid4(),
        document_id=document_id,
        ingestion_job_id=uuid4(),
        tenant_id=tenant_id,
        knowledge_base_id=knowledge_base_id,
        document_family_id=document_family_id,
        version=version,
        source_document_id=source_document_id,
        object_key=_build_object_key(
            tenant_id=tenant_id,
            knowledge_base_id=knowledge_base_id,
            document_id=document_id,
            version=version,
            safe_filename=upload.safe_filename,
        ),
        expected_checksum=upload.checksum,
        file_size_bytes=len(upload.content),
        mime_type=upload.mime_type,
    )


async def _reservation_grace_boundary(session: AsyncSession) -> datetime:
    grace_seconds = get_settings().object_write_reconciler_grace_seconds
    boundary = await session.scalar(
        select(
            cast(func.clock_timestamp(), DateTime(timezone=True)) + timedelta(seconds=grace_seconds)
        )
    )
    if boundary is None:
        raise ObjectWriteUnavailableError("Document reservation clock is unavailable")
    return boundary


def _new_intent(
    *,
    reservation: ReservedObjectWrite,
    trace_id: str,
    grace_boundary: datetime,
) -> DocumentObjectWriteIntent:
    identity = reservation.identity
    return DocumentObjectWriteIntent(
        id=identity.intent_id,
        document_id=identity.document_id,
        ingestion_job_id=identity.ingestion_job_id,
        tenant_id=identity.tenant_id,
        knowledge_base_id=identity.knowledge_base_id,
        document_family_id=identity.document_family_id,
        version=identity.version,
        source_document_id=identity.source_document_id,
        object_key=identity.object_key,
        expected_checksum=identity.expected_checksum,
        file_size_bytes=identity.file_size_bytes,
        mime_type=identity.mime_type,
        state=ObjectWriteState.RESERVED,
        trace_id=trace_id.strip()[:255] or f"object-write:{identity.intent_id}",
        next_attempt_at=grace_boundary,
        cleanup_after=grace_boundary,
    )


def _complete_reference_matches(
    *,
    intent: DocumentObjectWriteIntent | None,
    document: Document | None,
    job: IngestionJob | None,
    outbox: IngestionJobOutbox | None,
    identity: ObjectWriteIdentity,
) -> bool:
    if (
        intent is None
        or document is None
        or job is None
        or outbox is None
        or intent.state is not ObjectWriteState.REFERENCED
        or not _intent_is_unleased(intent)
        or not _intent_matches(intent, identity)
    ):
        return False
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


def _intent_matches(intent: DocumentObjectWriteIntent, identity: ObjectWriteIdentity) -> bool:
    return (
        intent.id == identity.intent_id
        and intent.document_id == identity.document_id
        and intent.ingestion_job_id == identity.ingestion_job_id
        and intent.tenant_id == identity.tenant_id
        and intent.knowledge_base_id == identity.knowledge_base_id
        and intent.document_family_id == identity.document_family_id
        and intent.version == identity.version
        and intent.source_document_id == identity.source_document_id
        and intent.object_key == identity.object_key
        and intent.expected_checksum == identity.expected_checksum
        and intent.file_size_bytes == identity.file_size_bytes
        and intent.mime_type == identity.mime_type
    )


def _intent_is_unleased(intent: DocumentObjectWriteIntent) -> bool:
    return intent.lease_owner is None and intent.lease_expires_at is None


def _stored_object_matches(stored: StoredObject, *, identity: ObjectWriteIdentity) -> bool:
    return (
        stored.content_length == identity.file_size_bytes
        and stored.checksum_sha256 == identity.expected_checksum
    )


def _require_replaceable_source(source: Document) -> None:
    if not source.is_current:
        raise ObjectWriteConflictError("Only the current document version can be replaced")
    if source.status not in {DocumentStatus.READY, DocumentStatus.FAILED}:
        raise ObjectWriteConflictError("Document is not eligible for a replacement version")


def _normalize_owner(owner: str | None) -> str | None:
    if owner is None:
        return None
    normalized = owner.strip()
    return normalized or None


def _validate_dates(effective_date: date | None, expiry_date: date | None) -> None:
    if effective_date is not None and expiry_date is not None and expiry_date < effective_date:
        from modules.document.service import DocumentValidationError

        raise DocumentValidationError("expiry_date must not be earlier than effective_date")


def _build_object_key(
    *,
    tenant_id: UUID,
    knowledge_base_id: UUID,
    document_id: UUID,
    version: int,
    safe_filename: str,
) -> str:
    return (
        f"tenants/{tenant_id}/knowledge-bases/{knowledge_base_id}/documents/"
        f"{document_id}/v{version}/{safe_filename}"
    )


def _authoritative_session_factory(
    session: AsyncSession,
) -> async_sessionmaker[AsyncSession] | Any | None:
    factory = session.info.get(_SESSION_FACTORY_INFO_KEY)
    if factory is not None:
        return factory
    bind = getattr(session, "bind", None)
    if bind is None:
        return None
    return async_sessionmaker(bind, expire_on_commit=False, class_=AsyncSession)


async def _best_effort_rollback(session: AsyncSession) -> None:
    try:
        await session.rollback()
    except asyncio.CancelledError:
        raise
    except Exception:
        pass


async def _commit_intent_transition(
    session: AsyncSession,
    *,
    session_factory: async_sessionmaker[AsyncSession],
    identity: ObjectWriteIdentity,
    transition_matches: Callable[[DocumentObjectWriteIntent], bool],
) -> None:
    try:
        await session.commit()
    except BaseException as error:
        await _best_effort_rollback(session)
        try:
            persisted = await _read_intent(session_factory=session_factory, identity=identity)
        except ObjectWriteUnavailableError:
            if isinstance(error, asyncio.CancelledError):
                raise error from None
            raise
        if isinstance(error, asyncio.CancelledError):
            raise error from None
        if (
            persisted is not None
            and _intent_matches(persisted, identity)
            and _intent_is_unleased(persisted)
            and transition_matches(persisted)
        ):
            return
        raise ObjectWriteUnavailableError("Intent transition outcome is unavailable") from None
