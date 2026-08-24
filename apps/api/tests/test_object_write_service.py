"""Focused orchestration tests for recoverable document object writes."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest

from clients.object_storage import ObjectStorageError, StoredObject
from modules.document.models import Document, DocumentSourceType, DocumentStatus
from modules.document.object_write import (
    DocumentObjectWriteIntent,
    ObjectWriteIdentity,
    ObjectWriteState,
)
from modules.document.object_write_service import (
    FinalizedObjectWrite,
    ObjectWriteConflictError,
    ObjectWriteUnavailableError,
    ReservedObjectWrite,
    bind_object_write_session_factory,
    readback_finalized_write,
    reserve_initial_write,
    reserve_version_write,
    write_and_finalize,
)
from modules.document.service import ValidatedUpload, upload_document
from modules.identity.auth_service import AuthContext, CurrentUser
from modules.identity.models import User, UserStatus
from modules.ingestion.models import IngestionJob, IngestionJobStatus, IngestionJobType
from modules.ingestion.outbox import IngestionJobOutbox, build_ingestion_outbox
from modules.knowledge_base.models import KnowledgeBase, KnowledgeBaseStatus
from modules.tenant.models import Tenant, TenantStatus


def _id(value: int) -> UUID:
    return UUID(int=value)


_SOURCE_DOCUMENT_ID = _id(5)
_DATABASE_GRACE_BOUNDARY = datetime(2026, 8, 22, 12, 10, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _stub_writer_fence_for_existing_orchestration_tests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from modules.document import object_write_service

    async def acquire_writer_lease(*_: Any, **__: Any) -> None:
        return None

    async def require_live_uploader_authority(*_: Any, **__: Any) -> None:
        return None

    monkeypatch.setattr(
        object_write_service,
        "_acquire_writer_lease",
        acquire_writer_lease,
        raising=False,
    )
    monkeypatch.setattr(
        object_write_service,
        "_require_live_uploader_authority",
        require_live_uploader_authority,
    )


def _upload() -> ValidatedUpload:
    return ValidatedUpload(
        original_filename="handbook.txt",
        safe_filename="handbook.txt",
        mime_type="text/plain",
        content=b"recoverable object write",
        checksum="b" * 64,
    )


def _current_user() -> CurrentUser:
    tenant = Tenant(id=_id(1), name="Test tenant", slug="test-tenant", status=TenantStatus.ACTIVE)
    user = User(
        id=_id(2),
        tenant_id=tenant.id,
        email="admin@example.test",
        display_name="Admin",
        status=UserStatus.ACTIVE,
    )
    return CurrentUser(
        user=user,
        tenant=tenant,
        auth=AuthContext(
            user_id=user.id,
            tenant_id=tenant.id,
            user_status=user.status,
            role_codes=("admin",),
            trace_id="object-write-test",
        ),
    )


def _reservation(*, source_document_id: UUID | None = _SOURCE_DOCUMENT_ID) -> ReservedObjectWrite:
    upload = _upload()
    document_id = _id(6)
    version = 2 if source_document_id is not None else 1
    return ReservedObjectWrite(
        identity=ObjectWriteIdentity(
            intent_id=_id(7),
            document_id=document_id,
            ingestion_job_id=_id(8),
            tenant_id=_id(1),
            knowledge_base_id=_id(3),
            document_family_id=_id(4),
            version=version,
            source_document_id=source_document_id,
            object_key=(
                f"tenants/{_id(1)}/knowledge-bases/{_id(3)}/documents/"
                f"{document_id}/v{version}/handbook.txt"
            ),
            expected_checksum=upload.checksum,
            file_size_bytes=len(upload.content),
            mime_type=upload.mime_type,
        ),
        original_filename=upload.original_filename,
        safe_filename=upload.safe_filename,
        security_level=1,
        owner="Knowledge team",
        effective_date=date(2026, 8, 22),
        expiry_date=None,
        created_by_user_id=_id(2),
    )


def _intent(identity: ObjectWriteIdentity, *, state: ObjectWriteState) -> DocumentObjectWriteIntent:
    now = datetime(2026, 8, 22, tzinfo=UTC)
    cleanup_after = (
        now
        if state
        in {
            ObjectWriteState.RESERVED,
            ObjectWriteState.OBJECT_VERIFIED,
            ObjectWriteState.CLEANUP_PENDING,
        }
        else None
    )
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
        state=state,
        trace_id="object-write-test",
        next_attempt_at=cleanup_after or now,
        object_verified_at=(now if state is not ObjectWriteState.RESERVED else None),
        referenced_at=(now if state is ObjectWriteState.REFERENCED else None),
        cleanup_after=cleanup_after,
        completed_at=(now if state is ObjectWriteState.REFERENCED else None),
    )


def _clock_offset(statement: Any) -> timedelta | None:
    if "clock_timestamp()" not in str(statement):
        return None
    return next(
        (value for value in statement.compile().params.values() if isinstance(value, timedelta)),
        None,
    )


def _finalized(reservation: ReservedObjectWrite) -> FinalizedObjectWrite:
    identity = reservation.identity
    now = datetime(2026, 8, 22, tzinfo=UTC)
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
        created_at=now,
        updated_at=now,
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
        created_at=now,
    )
    return FinalizedObjectWrite(document=document, ingestion_job=job)


class FakeStorage:
    def __init__(
        self,
        *,
        stored: StoredObject | None = None,
        put_error: BaseException | None = None,
        head_error: BaseException | None = None,
        events: list[str] | None = None,
    ) -> None:
        self.stored = stored
        self.put_error = put_error
        self.head_error = head_error
        self.events = events
        self.put_calls: list[str] = []
        self.head_calls: list[str] = []
        self.delete_calls: list[str] = []

    async def put_bytes_if_absent(self, *, key: str, **_: Any) -> StoredObject:
        self.put_calls.append(key)
        if self.events is not None:
            self.events.append("object_put_started")
        if self.put_error is not None:
            raise self.put_error
        assert self.stored is not None
        if self.events is not None:
            self.events.append("object_head_verified")
        return self.stored

    async def stat_object(self, *, key: str) -> StoredObject | None:
        self.head_calls.append(key)
        if self.head_error is not None:
            raise self.head_error
        if self.events is not None:
            self.events.append("object_head_verified")
        return self.stored

    async def delete_object(self, *, key: str) -> None:
        self.delete_calls.append(key)


class MemorySession:
    def __init__(
        self,
        rows: dict[tuple[type[Any], UUID], Any] | None = None,
        *,
        get_error: BaseException | None = None,
        commit_error: BaseException | None = None,
        rollback_error: BaseException | None = None,
    ) -> None:
        self.rows = rows or {}
        self.get_error = get_error
        self.commit_error = commit_error
        self.rollback_error = rollback_error
        self.commit_calls = 0
        self.rollback_calls = 0
        self.info: dict[str, Any] = {}
        self.clock_offsets: list[timedelta] = []

    async def __aenter__(self) -> MemorySession:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def get(self, model: type[Any], row_id: UUID) -> Any:
        if self.get_error is not None:
            raise self.get_error
        return self.rows.get((model, row_id))

    async def scalar(self, statement: Any) -> Any:
        if self.get_error is not None:
            raise self.get_error
        clock_offset = _clock_offset(statement)
        if clock_offset is not None:
            self.clock_offsets.append(clock_offset)
            return _DATABASE_GRACE_BOUNDARY
        entity = statement.column_descriptions[0].get("entity")
        if entity is DocumentObjectWriteIntent:
            return next(
                (
                    row
                    for (model, _), row in self.rows.items()
                    if model is DocumentObjectWriteIntent
                ),
                None,
            )
        return None

    async def commit(self) -> None:
        self.commit_calls += 1
        if self.commit_error is not None:
            raise self.commit_error

    async def rollback(self) -> None:
        self.rollback_calls += 1
        if self.rollback_error is not None:
            raise self.rollback_error


class MemorySessionFactory:
    def __init__(self, session: MemorySession) -> None:
        self.session = session

    def __call__(self) -> MemorySession:
        return self.session


class SequenceSessionFactory:
    def __init__(self, *sessions: MemorySession) -> None:
        self.sessions = sessions
        self.calls = 0

    def __call__(self) -> MemorySession:
        session = self.sessions[self.calls]
        self.calls += 1
        return session


def _complete_rows(
    reservation: ReservedObjectWrite,
) -> dict[tuple[type[Any], UUID], Any]:
    finalized = _finalized(reservation)
    identity = reservation.identity
    outbox = build_ingestion_outbox(
        job=finalized.ingestion_job,
        security_level=reservation.security_level,
        trace_id="object-write-test",
        occurred_at=datetime(2026, 8, 22, tzinfo=UTC),
    )
    return {
        (DocumentObjectWriteIntent, identity.intent_id): _intent(
            identity, state=ObjectWriteState.REFERENCED
        ),
        (Document, identity.document_id): finalized.document,
        (IngestionJob, identity.ingestion_job_id): finalized.ingestion_job,
        (IngestionJobOutbox, identity.ingestion_job_id): outbox,
    }


@pytest.mark.asyncio
async def test_version_reservation_releases_family_lock_before_object_put(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from modules.document import object_write_service

    events: list[str] = []
    allocated_ids = iter([_id(6), _id(7), _id(8)])
    monkeypatch.setattr(object_write_service, "uuid4", lambda: next(allocated_ids))
    upload = _upload()
    current_user = _current_user()
    knowledge_base = KnowledgeBase(
        id=_id(3),
        tenant_id=current_user.auth.tenant_id,
        name="Knowledge base",
        status=KnowledgeBaseStatus.ACTIVE,
        created_by_user_id=current_user.auth.user_id,
    )
    source = _finalized(_reservation()).document
    source.id = _id(5)
    source.document_family_id = _id(4)
    source.version = 1
    source.is_current = True
    source.status = DocumentStatus.READY
    session = _OrderingSession(events=events, source=source, knowledge_base=knowledge_base)
    storage = FakeStorage(
        stored=StoredObject(
            content_length=len(upload.content),
            etag="etag",
            checksum_sha256=upload.checksum,
        ),
        events=events,
    )

    reservation = await reserve_version_write(
        session,  # type: ignore[arg-type]
        current_user=current_user,
        document_id=source.id,
        upload=upload,
        security_level=1,
        owner=None,
        effective_date=None,
        expiry_date=None,
    )
    await write_and_finalize(
        session,  # type: ignore[arg-type]
        session_factory=MemorySessionFactory(MemorySession()),  # type: ignore[arg-type]
        reservation=reservation,
        upload=upload,
        object_storage=storage,  # type: ignore[arg-type]
    )

    assert events == [
        "family_lock_acquired",
        "intent_inserted",
        "reservation_committed",
        "family_lock_released",
        "object_put_started",
        "object_head_verified",
        "finalization_started",
        "finalization_committed",
    ]


class _ScalarCollection:
    def __init__(self, values: list[Any]) -> None:
        self.values = values

    def all(self) -> list[Any]:
        return self.values


class _OrderingSession:
    def __init__(
        self, *, events: list[str], source: Document, knowledge_base: KnowledgeBase
    ) -> None:
        self.events = events
        self.source = source
        self.knowledge_base = knowledge_base
        self.intent: DocumentObjectWriteIntent | None = None
        self.info: dict[str, Any] = {}
        self.document_queries = 0
        self.intent_queries = 0
        self.commit_calls = 0
        self.clock_offsets: list[timedelta] = []

    async def scalar(self, statement: Any) -> Any:
        clock_offset = _clock_offset(statement)
        if clock_offset is not None:
            self.clock_offsets.append(clock_offset)
            return _DATABASE_GRACE_BOUNDARY
        description = statement.column_descriptions[0]
        entity = description.get("entity")
        if entity is Document:
            self.document_queries += 1
            if self.document_queries == 1:
                self.events.append("family_lock_acquired")
            return self.source
        if entity is KnowledgeBase:
            return self.knowledge_base
        if entity is DocumentObjectWriteIntent:
            self.intent_queries += 1
            if self.intent_queries <= 2:
                return None
            assert self.intent is not None
            if self.intent_queries == 4:
                self.events.append("finalization_started")
            return self.intent
        return None

    async def scalars(self, _: Any) -> _ScalarCollection:
        return _ScalarCollection([self.source])

    def add(self, entity: Any) -> None:
        if isinstance(entity, DocumentObjectWriteIntent):
            self.intent = entity
            self.events.append("intent_inserted")

    def add_all(self, _: list[Any]) -> None:
        return None

    async def flush(self) -> None:
        return None

    async def commit(self) -> None:
        self.commit_calls += 1
        if self.commit_calls == 1:
            self.events.extend(["reservation_committed", "family_lock_released"])
        elif self.commit_calls == 3:
            self.events.append("finalization_committed")

    async def rollback(self) -> None:
        return None


@pytest.mark.asyncio
async def test_version_reservation_uses_one_database_clock_grace_boundary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from modules.document import object_write_service

    monkeypatch.setattr(
        object_write_service,
        "get_settings",
        lambda: SimpleNamespace(object_write_reconciler_grace_seconds=321),
    )
    current_user = _current_user()
    knowledge_base = KnowledgeBase(
        id=_id(3),
        tenant_id=current_user.auth.tenant_id,
        name="Knowledge base",
        status=KnowledgeBaseStatus.ACTIVE,
        created_by_user_id=current_user.auth.user_id,
    )
    source = _finalized(_reservation()).document
    source.id = _id(5)
    source.document_family_id = _id(4)
    source.version = 1
    source.is_current = True
    source.status = DocumentStatus.READY
    session = _OrderingSession(events=[], source=source, knowledge_base=knowledge_base)

    await reserve_version_write(
        session,  # type: ignore[arg-type]
        current_user=current_user,
        document_id=source.id,
        upload=_upload(),
        security_level=1,
        owner=None,
        effective_date=None,
        expiry_date=None,
    )

    assert session.intent is not None
    assert session.intent.cleanup_after == _DATABASE_GRACE_BOUNDARY
    assert session.intent.next_attempt_at == _DATABASE_GRACE_BOUNDARY
    assert session.clock_offsets == [timedelta(seconds=321)]


@pytest.mark.asyncio
async def test_put_error_with_exact_head_continues_to_finalize(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from modules.document import object_write_service

    reservation = _reservation()
    finalized = _finalized(reservation)
    storage = FakeStorage(
        stored=StoredObject(
            content_length=reservation.identity.file_size_bytes,
            etag="etag",
            checksum_sha256=reservation.identity.expected_checksum,
        ),
        put_error=ObjectStorageError("provider response is ambiguous"),
    )
    session = MemorySession()

    async def mark_verified(*_: Any, **__: Any) -> None:
        return None

    async def prepare(*_: Any, **__: Any) -> FinalizedObjectWrite:
        return finalized

    monkeypatch.setattr(object_write_service, "_mark_object_verified", mark_verified)
    monkeypatch.setattr(object_write_service, "_prepare_finalized_write", prepare)

    result = await write_and_finalize(
        session,  # type: ignore[arg-type]
        session_factory=MemorySessionFactory(MemorySession()),  # type: ignore[arg-type]
        reservation=reservation,
        upload=_upload(),
        object_storage=storage,  # type: ignore[arg-type]
    )

    assert result == finalized
    assert storage.head_calls == [reservation.identity.object_key]
    assert storage.delete_calls == []


@pytest.mark.asyncio
async def test_commit_applies_then_raises_and_readback_returns_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from modules.document import object_write_service

    reservation = _reservation()
    finalized = _finalized(reservation)
    storage = FakeStorage(
        stored=StoredObject(
            content_length=reservation.identity.file_size_bytes,
            etag="etag",
            checksum_sha256=reservation.identity.expected_checksum,
        )
    )
    session = MemorySession(commit_error=RuntimeError("commit outcome unknown"))
    readback_session = MemorySession(_complete_rows(reservation))

    async def mark_verified(*_: Any, **__: Any) -> None:
        return None

    async def prepare(*_: Any, **__: Any) -> FinalizedObjectWrite:
        return finalized

    monkeypatch.setattr(object_write_service, "_mark_object_verified", mark_verified)
    monkeypatch.setattr(object_write_service, "_prepare_finalized_write", prepare)

    result = await write_and_finalize(
        session,  # type: ignore[arg-type]
        session_factory=MemorySessionFactory(readback_session),  # type: ignore[arg-type]
        reservation=reservation,
        upload=_upload(),
        object_storage=storage,  # type: ignore[arg-type]
    )

    assert result.document.id == reservation.identity.document_id
    assert result.ingestion_job.id == reservation.identity.ingestion_job_id
    assert session.rollback_calls == 1
    assert storage.delete_calls == []


@pytest.mark.asyncio
async def test_commit_unknown_and_readback_unavailable_never_deletes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from modules.document import object_write_service

    reservation = _reservation()
    storage = FakeStorage(
        stored=StoredObject(
            content_length=reservation.identity.file_size_bytes,
            etag="etag",
            checksum_sha256=reservation.identity.expected_checksum,
        )
    )
    session = MemorySession(commit_error=RuntimeError("commit outcome unknown"))
    readback_session = MemorySession(get_error=RuntimeError("primary unavailable"))

    async def mark_verified(*_: Any, **__: Any) -> None:
        return None

    async def prepare(*_: Any, **__: Any) -> FinalizedObjectWrite:
        return _finalized(reservation)

    monkeypatch.setattr(object_write_service, "_mark_object_verified", mark_verified)
    monkeypatch.setattr(object_write_service, "_prepare_finalized_write", prepare)

    with pytest.raises(ObjectWriteUnavailableError):
        await write_and_finalize(
            session,  # type: ignore[arg-type]
            session_factory=MemorySessionFactory(readback_session),  # type: ignore[arg-type]
            reservation=reservation,
            upload=_upload(),
            object_storage=storage,  # type: ignore[arg-type]
        )

    assert storage.delete_calls == []


@pytest.mark.asyncio
async def test_partial_readback_enters_manual_review_without_delete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from modules.document import object_write_service

    reservation = _reservation()
    identity = reservation.identity
    finalized = _finalized(reservation)
    intent = _intent(identity, state=ObjectWriteState.OBJECT_VERIFIED)
    partial_rows = {
        (DocumentObjectWriteIntent, identity.intent_id): intent,
        (Document, identity.document_id): finalized.document,
    }
    storage = FakeStorage(
        stored=StoredObject(
            content_length=identity.file_size_bytes,
            etag="etag",
            checksum_sha256=identity.expected_checksum,
        )
    )
    session = MemorySession(commit_error=RuntimeError("commit outcome unknown"))
    readback_session = MemorySession(partial_rows)

    async def mark_verified(*_: Any, **__: Any) -> None:
        return None

    async def prepare(*_: Any, **__: Any) -> FinalizedObjectWrite:
        return finalized

    monkeypatch.setattr(object_write_service, "_mark_object_verified", mark_verified)
    monkeypatch.setattr(object_write_service, "_prepare_finalized_write", prepare)

    with pytest.raises(ObjectWriteUnavailableError):
        await write_and_finalize(
            session,  # type: ignore[arg-type]
            session_factory=MemorySessionFactory(readback_session),  # type: ignore[arg-type]
            reservation=reservation,
            upload=_upload(),
            object_storage=storage,  # type: ignore[arg-type]
        )

    assert intent.state is ObjectWriteState.MANUAL_REVIEW
    assert intent.completed_at is not None
    assert storage.delete_calls == []


class _ReservationSession(MemorySession):
    def __init__(
        self, knowledge_base: KnowledgeBase, *, commit_error: BaseException | None = None
    ) -> None:
        super().__init__(commit_error=commit_error)
        self.knowledge_base = knowledge_base
        self.added_intent: DocumentObjectWriteIntent | None = None
        self.clock_offsets: list[timedelta] = []

    async def scalar(self, statement: Any) -> Any:
        clock_offset = _clock_offset(statement)
        if clock_offset is not None:
            self.clock_offsets.append(clock_offset)
            return _DATABASE_GRACE_BOUNDARY
        return self.knowledge_base

    def add(self, entity: Any) -> None:
        assert isinstance(entity, DocumentObjectWriteIntent)
        self.added_intent = entity


class _AddedIntentSessionFactory:
    def __init__(self, source: _ReservationSession) -> None:
        self.source = source
        self.calls = 0

    def __call__(self) -> MemorySession:
        self.calls += 1
        intent = self.source.added_intent
        assert intent is not None
        return MemorySession({(DocumentObjectWriteIntent, intent.id): intent})


class _MismatchedBoundarySessionFactory(_AddedIntentSessionFactory):
    def __call__(self) -> MemorySession:
        self.calls += 1
        intent = self.source.added_intent
        assert intent is not None
        intent.cleanup_after = _DATABASE_GRACE_BOUNDARY
        intent.next_attempt_at = _DATABASE_GRACE_BOUNDARY + timedelta(seconds=1)
        return MemorySession({(DocumentObjectWriteIntent, intent.id): intent})


@pytest.mark.asyncio
async def test_initial_reservation_uses_exact_database_boundary_after_ambiguous_commit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from modules.document import object_write_service

    monkeypatch.setattr(
        object_write_service,
        "get_settings",
        lambda: SimpleNamespace(object_write_reconciler_grace_seconds=654),
    )
    current_user = _current_user()
    knowledge_base = KnowledgeBase(
        id=_id(3),
        tenant_id=current_user.auth.tenant_id,
        name="Knowledge base",
        status=KnowledgeBaseStatus.ACTIVE,
        created_by_user_id=current_user.auth.user_id,
    )
    session = _ReservationSession(
        knowledge_base, commit_error=RuntimeError("reservation commit outcome unknown")
    )
    factory = _AddedIntentSessionFactory(session)
    bind_object_write_session_factory(session, factory)  # type: ignore[arg-type]

    reservation = await reserve_initial_write(
        session,  # type: ignore[arg-type]
        current_user=current_user,
        knowledge_base_id=knowledge_base.id,
        upload=_upload(),
        security_level=1,
        owner=None,
        effective_date=None,
        expiry_date=None,
    )

    assert session.added_intent is not None
    assert reservation.identity.intent_id == session.added_intent.id
    assert session.added_intent.cleanup_after == _DATABASE_GRACE_BOUNDARY
    assert session.added_intent.next_attempt_at == _DATABASE_GRACE_BOUNDARY
    assert session.clock_offsets == [timedelta(seconds=654)]
    assert factory.calls == 1


@pytest.mark.asyncio
async def test_reservation_commit_readback_rejects_mismatched_grace_boundary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from modules.document import object_write_service

    monkeypatch.setattr(
        object_write_service,
        "get_settings",
        lambda: SimpleNamespace(object_write_reconciler_grace_seconds=600),
    )
    current_user = _current_user()
    knowledge_base = KnowledgeBase(
        id=_id(3),
        tenant_id=current_user.auth.tenant_id,
        name="Knowledge base",
        status=KnowledgeBaseStatus.ACTIVE,
        created_by_user_id=current_user.auth.user_id,
    )
    session = _ReservationSession(
        knowledge_base, commit_error=RuntimeError("reservation commit outcome unknown")
    )
    factory = _MismatchedBoundarySessionFactory(session)
    bind_object_write_session_factory(session, factory)  # type: ignore[arg-type]

    with pytest.raises(ObjectWriteUnavailableError):
        await reserve_initial_write(
            session,  # type: ignore[arg-type]
            current_user=current_user,
            knowledge_base_id=knowledge_base.id,
            upload=_upload(),
            security_level=1,
            owner=None,
            effective_date=None,
            expiry_date=None,
        )

    assert factory.calls == 1


@pytest.mark.asyncio
async def test_reservation_commit_error_never_starts_put_without_exact_intent_readback() -> None:
    current_user = _current_user()
    knowledge_base = KnowledgeBase(
        id=_id(3),
        tenant_id=current_user.auth.tenant_id,
        name="Knowledge base",
        status=KnowledgeBaseStatus.ACTIVE,
        created_by_user_id=current_user.auth.user_id,
    )
    session = _ReservationSession(
        knowledge_base, commit_error=RuntimeError("reservation commit unknown")
    )
    storage = FakeStorage()

    with pytest.raises(ObjectWriteUnavailableError):
        await upload_document(
            session,  # type: ignore[arg-type]
            current_user=current_user,
            knowledge_base_id=knowledge_base.id,
            upload=_upload(),
            object_storage=storage,  # type: ignore[arg-type]
            security_level=1,
            owner=None,
            effective_date=None,
            expiry_date=None,
            session_factory=MemorySessionFactory(MemorySession()),  # type: ignore[arg-type]
        )

    assert session.added_intent is not None
    assert storage.put_calls == []
    assert storage.delete_calls == []


@pytest.mark.asyncio
async def test_cancel_during_put_propagates_and_leaves_reconcilable_intent() -> None:
    current_user = _current_user()
    knowledge_base = KnowledgeBase(
        id=_id(3),
        tenant_id=current_user.auth.tenant_id,
        name="Knowledge base",
        status=KnowledgeBaseStatus.ACTIVE,
        created_by_user_id=current_user.auth.user_id,
    )
    session = _ReservationSession(knowledge_base)
    storage = FakeStorage(put_error=asyncio.CancelledError())

    with pytest.raises(asyncio.CancelledError):
        await upload_document(
            session,  # type: ignore[arg-type]
            current_user=current_user,
            knowledge_base_id=knowledge_base.id,
            upload=_upload(),
            object_storage=storage,  # type: ignore[arg-type]
            security_level=1,
            owner=None,
            effective_date=None,
            expiry_date=None,
            session_factory=MemorySessionFactory(MemorySession()),  # type: ignore[arg-type]
        )

    assert session.added_intent is not None
    assert session.added_intent.state is ObjectWriteState.RESERVED
    assert session.commit_calls == 1
    assert storage.head_calls == []
    assert storage.delete_calls == []


@pytest.mark.asyncio
async def test_cancelled_reservation_commit_reads_back_then_always_propagates() -> None:
    current_user = _current_user()
    knowledge_base = KnowledgeBase(
        id=_id(3),
        tenant_id=current_user.auth.tenant_id,
        name="Knowledge base",
        status=KnowledgeBaseStatus.ACTIVE,
        created_by_user_id=current_user.auth.user_id,
    )
    session = _ReservationSession(knowledge_base, commit_error=asyncio.CancelledError())
    factory = _AddedIntentSessionFactory(session)
    bind_object_write_session_factory(session, factory)  # type: ignore[arg-type]

    with pytest.raises(asyncio.CancelledError):
        await reserve_initial_write(
            session,  # type: ignore[arg-type]
            current_user=current_user,
            knowledge_base_id=knowledge_base.id,
            upload=_upload(),
            security_level=1,
            owner=None,
            effective_date=None,
            expiry_date=None,
        )

    assert factory.calls == 1
    assert session.rollback_calls == 1


@pytest.mark.asyncio
async def test_cancelled_verification_commit_reads_back_then_always_propagates() -> None:
    from modules.document import object_write_service

    reservation = _reservation()
    identity = reservation.identity
    intent = _intent(identity, state=ObjectWriteState.RESERVED)
    session = MemorySession(
        {(DocumentObjectWriteIntent, identity.intent_id): intent},
        commit_error=asyncio.CancelledError(),
    )
    readback = MemorySession({(DocumentObjectWriteIntent, identity.intent_id): intent})

    with pytest.raises(asyncio.CancelledError):
        await object_write_service._mark_object_verified(
            session,  # type: ignore[arg-type]
            session_factory=MemorySessionFactory(readback),  # type: ignore[arg-type]
            identity=identity,
        )

    assert intent.state is ObjectWriteState.OBJECT_VERIFIED
    assert session.rollback_calls == 1


@pytest.mark.asyncio
async def test_object_verification_retains_reserved_grace_boundary() -> None:
    from modules.document import object_write_service

    reservation = _reservation()
    identity = reservation.identity
    intent = _intent(identity, state=ObjectWriteState.RESERVED)
    grace_boundary = datetime(2026, 8, 22, 12, 10, tzinfo=UTC)
    intent.cleanup_after = grace_boundary
    intent.next_attempt_at = grace_boundary
    session = MemorySession({(DocumentObjectWriteIntent, identity.intent_id): intent})

    await object_write_service._mark_object_verified(
        session,  # type: ignore[arg-type]
        session_factory=MemorySessionFactory(MemorySession()),  # type: ignore[arg-type]
        identity=identity,
    )

    assert intent.state is ObjectWriteState.OBJECT_VERIFIED
    assert intent.cleanup_after == grace_boundary
    assert intent.next_attempt_at == grace_boundary


@pytest.mark.asyncio
async def test_verification_commit_readback_rejects_changed_grace_boundary() -> None:
    from modules.document import object_write_service

    reservation = _reservation()
    identity = reservation.identity
    grace_boundary = datetime(2026, 8, 22, 12, 10, tzinfo=UTC)
    intent = _intent(identity, state=ObjectWriteState.RESERVED)
    intent.cleanup_after = grace_boundary
    intent.next_attempt_at = grace_boundary
    persisted = _intent(identity, state=ObjectWriteState.OBJECT_VERIFIED)
    persisted.cleanup_after = grace_boundary
    persisted.next_attempt_at = grace_boundary + timedelta(seconds=1)
    session = MemorySession(
        {(DocumentObjectWriteIntent, identity.intent_id): intent},
        commit_error=RuntimeError("verification commit outcome unknown"),
    )

    with pytest.raises(ObjectWriteUnavailableError):
        await object_write_service._mark_object_verified(
            session,  # type: ignore[arg-type]
            session_factory=MemorySessionFactory(
                MemorySession({(DocumentObjectWriteIntent, identity.intent_id): persisted})
            ),  # type: ignore[arg-type]
            identity=identity,
        )


@pytest.mark.asyncio
async def test_cancelled_final_commit_reads_back_then_always_propagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from modules.document import object_write_service

    reservation = _reservation()
    finalized = _finalized(reservation)
    storage = FakeStorage(
        stored=StoredObject(
            content_length=reservation.identity.file_size_bytes,
            etag="etag",
            checksum_sha256=reservation.identity.expected_checksum,
        )
    )
    session = MemorySession(
        commit_error=asyncio.CancelledError(),
        rollback_error=RuntimeError("rollback cleanup failed"),
    )
    factory = SequenceSessionFactory(MemorySession(_complete_rows(reservation)))

    async def mark_verified(*_: Any, **__: Any) -> None:
        return None

    async def prepare(*_: Any, **__: Any) -> FinalizedObjectWrite:
        return finalized

    monkeypatch.setattr(object_write_service, "_mark_object_verified", mark_verified)
    monkeypatch.setattr(object_write_service, "_prepare_finalized_write", prepare)

    with pytest.raises(asyncio.CancelledError):
        await write_and_finalize(
            session,  # type: ignore[arg-type]
            session_factory=factory,  # type: ignore[arg-type]
            reservation=reservation,
            upload=_upload(),
            object_storage=storage,  # type: ignore[arg-type]
        )

    assert factory.calls == 1
    assert session.rollback_calls == 1


@pytest.mark.asyncio
async def test_cancel_during_rollback_propagates_without_readback_or_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from modules.document import object_write_service

    reservation = _reservation()
    finalized = _finalized(reservation)
    storage = FakeStorage(
        stored=StoredObject(
            content_length=reservation.identity.file_size_bytes,
            etag="etag",
            checksum_sha256=reservation.identity.expected_checksum,
        )
    )
    rollback_cancel = asyncio.CancelledError()
    session = MemorySession(
        commit_error=RuntimeError("commit outcome unknown"),
        rollback_error=rollback_cancel,
    )
    factory = SequenceSessionFactory(MemorySession(_complete_rows(reservation)))

    async def mark_verified(*_: Any, **__: Any) -> None:
        return None

    async def prepare(*_: Any, **__: Any) -> FinalizedObjectWrite:
        return finalized

    monkeypatch.setattr(object_write_service, "_mark_object_verified", mark_verified)
    monkeypatch.setattr(object_write_service, "_prepare_finalized_write", prepare)

    with pytest.raises(asyncio.CancelledError) as raised:
        await write_and_finalize(
            session,  # type: ignore[arg-type]
            session_factory=factory,  # type: ignore[arg-type]
            reservation=reservation,
            upload=_upload(),
            object_storage=storage,  # type: ignore[arg-type]
        )

    assert raised.value is rollback_cancel
    assert session.rollback_calls == 1
    assert factory.calls == 0


@pytest.mark.asyncio
async def test_cancelled_reservation_commit_is_not_replaced_by_readback_failure() -> None:
    current_user = _current_user()
    knowledge_base = KnowledgeBase(
        id=_id(3),
        tenant_id=current_user.auth.tenant_id,
        name="Knowledge base",
        status=KnowledgeBaseStatus.ACTIVE,
        created_by_user_id=current_user.auth.user_id,
    )
    session = _ReservationSession(knowledge_base, commit_error=asyncio.CancelledError())
    bind_object_write_session_factory(
        session,
        MemorySessionFactory(MemorySession(get_error=RuntimeError("primary unavailable"))),
    )

    with pytest.raises(asyncio.CancelledError):
        await reserve_initial_write(
            session,  # type: ignore[arg-type]
            current_user=current_user,
            knowledge_base_id=knowledge_base.id,
            upload=_upload(),
            security_level=1,
            owner=None,
            effective_date=None,
            expiry_date=None,
        )


def _set_live_lease(intent: DocumentObjectWriteIntent) -> None:
    intent.lease_owner = "reconciler-a"
    intent.lease_expires_at = datetime.now(UTC) + timedelta(hours=1)


@pytest.mark.asyncio
async def test_exact_referenced_readback_preserves_live_lease_and_is_unavailable() -> None:
    reservation = _reservation()
    rows = _complete_rows(reservation)
    intent = rows[(DocumentObjectWriteIntent, reservation.identity.intent_id)]
    _set_live_lease(intent)
    lease_expires_at = intent.lease_expires_at
    session = MemorySession(rows)

    with pytest.raises(ObjectWriteUnavailableError):
        await readback_finalized_write(
            session_factory=MemorySessionFactory(session),  # type: ignore[arg-type]
            identity=reservation.identity,
        )

    assert intent.state is ObjectWriteState.REFERENCED
    assert intent.lease_owner == "reconciler-a"
    assert intent.lease_expires_at == lease_expires_at
    assert session.commit_calls == 0


@pytest.mark.asyncio
async def test_absent_facts_readback_preserves_live_lease_and_is_unavailable() -> None:
    reservation = _reservation()
    identity = reservation.identity
    intent = _intent(identity, state=ObjectWriteState.OBJECT_VERIFIED)
    _set_live_lease(intent)
    lease_expires_at = intent.lease_expires_at
    session = MemorySession({(DocumentObjectWriteIntent, identity.intent_id): intent})

    with pytest.raises(ObjectWriteUnavailableError):
        await readback_finalized_write(
            session_factory=MemorySessionFactory(session),  # type: ignore[arg-type]
            identity=identity,
        )

    assert intent.state is ObjectWriteState.OBJECT_VERIFIED
    assert intent.lease_owner == "reconciler-a"
    assert intent.lease_expires_at == lease_expires_at
    assert session.commit_calls == 0


@pytest.mark.asyncio
async def test_object_conflict_preserves_live_lease_and_is_unavailable() -> None:
    reservation = _reservation()
    identity = reservation.identity
    intent = _intent(identity, state=ObjectWriteState.RESERVED)
    _set_live_lease(intent)
    lease_expires_at = intent.lease_expires_at
    session = MemorySession({(DocumentObjectWriteIntent, identity.intent_id): intent})
    storage = FakeStorage(
        stored=StoredObject(
            content_length=identity.file_size_bytes + 1,
            etag="different",
            checksum_sha256="c" * 64,
        )
    )

    with pytest.raises(ObjectWriteUnavailableError):
        await write_and_finalize(
            MemorySession(),  # type: ignore[arg-type]
            session_factory=MemorySessionFactory(session),  # type: ignore[arg-type]
            reservation=reservation,
            upload=_upload(),
            object_storage=storage,  # type: ignore[arg-type]
        )

    assert intent.state is ObjectWriteState.RESERVED
    assert intent.lease_owner == "reconciler-a"
    assert intent.lease_expires_at == lease_expires_at
    assert session.commit_calls == 0


@pytest.mark.asyncio
async def test_cleanup_transition_commit_is_verified_after_ambiguous_error() -> None:
    reservation = _reservation()
    identity = reservation.identity
    intent = _intent(identity, state=ObjectWriteState.OBJECT_VERIFIED)
    transition_session = MemorySession(
        {(DocumentObjectWriteIntent, identity.intent_id): intent},
        commit_error=RuntimeError("cleanup commit outcome unknown"),
    )
    verification_session = MemorySession({(DocumentObjectWriteIntent, identity.intent_id): intent})
    factory = SequenceSessionFactory(transition_session, verification_session)

    result = await readback_finalized_write(
        session_factory=factory,  # type: ignore[arg-type]
        identity=identity,
    )

    assert result is None
    assert intent.state is ObjectWriteState.CLEANUP_PENDING
    assert transition_session.rollback_calls == 1
    assert factory.calls == 2


@pytest.mark.asyncio
async def test_ambiguous_finalization_cleanup_uses_database_clock_despite_host_skew(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from modules.document import object_write_service

    class SkewedHostDateTime:
        @classmethod
        def now(cls, _timezone: object) -> datetime:
            return datetime(2099, 1, 1, tzinfo=UTC)

    reservation = _reservation()
    identity = reservation.identity
    intent = _intent(identity, state=ObjectWriteState.OBJECT_VERIFIED)
    session = MemorySession({(DocumentObjectWriteIntent, identity.intent_id): intent})
    monkeypatch.setattr(object_write_service, "datetime", SkewedHostDateTime)
    monkeypatch.setattr(
        object_write_service,
        "get_settings",
        lambda: SimpleNamespace(object_write_reconciler_grace_seconds=321),
    )

    result = await readback_finalized_write(
        session_factory=MemorySessionFactory(session),  # type: ignore[arg-type]
        identity=identity,
    )

    assert result is None
    assert intent.cleanup_after == _DATABASE_GRACE_BOUNDARY
    assert intent.next_attempt_at == _DATABASE_GRACE_BOUNDARY
    assert session.clock_offsets == [timedelta(seconds=321)]


@pytest.mark.asyncio
async def test_manual_review_transition_commit_is_verified_after_ambiguous_error() -> None:
    reservation = _reservation()
    identity = reservation.identity
    finalized = _finalized(reservation)
    intent = _intent(identity, state=ObjectWriteState.OBJECT_VERIFIED)
    transition_session = MemorySession(
        {
            (DocumentObjectWriteIntent, identity.intent_id): intent,
            (Document, identity.document_id): finalized.document,
        },
        commit_error=RuntimeError("manual-review commit outcome unknown"),
    )
    verification_session = MemorySession({(DocumentObjectWriteIntent, identity.intent_id): intent})
    factory = SequenceSessionFactory(transition_session, verification_session)

    result = await readback_finalized_write(
        session_factory=factory,  # type: ignore[arg-type]
        identity=identity,
    )

    assert result is None
    assert intent.state is ObjectWriteState.MANUAL_REVIEW
    assert transition_session.rollback_calls == 1
    assert factory.calls == 2


@pytest.mark.asyncio
async def test_conflict_writeback_commit_is_verified_after_ambiguous_error() -> None:
    reservation = _reservation()
    identity = reservation.identity
    intent = _intent(identity, state=ObjectWriteState.RESERVED)
    transition_session = MemorySession(
        {(DocumentObjectWriteIntent, identity.intent_id): intent},
        commit_error=RuntimeError("manual-review commit outcome unknown"),
    )
    verification_session = MemorySession({(DocumentObjectWriteIntent, identity.intent_id): intent})
    factory = SequenceSessionFactory(transition_session, verification_session)
    storage = FakeStorage(
        stored=StoredObject(
            content_length=identity.file_size_bytes + 1,
            etag="different",
            checksum_sha256="c" * 64,
        )
    )

    with pytest.raises(ObjectWriteConflictError):
        await write_and_finalize(
            MemorySession(),  # type: ignore[arg-type]
            session_factory=factory,  # type: ignore[arg-type]
            reservation=reservation,
            upload=_upload(),
            object_storage=storage,  # type: ignore[arg-type]
        )

    assert intent.state is ObjectWriteState.MANUAL_REVIEW
    assert transition_session.rollback_calls == 1
    assert factory.calls == 2
