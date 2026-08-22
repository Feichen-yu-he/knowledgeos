from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from modules import ALL_MODELS
from modules.document.models import Document, DocumentSourceType, DocumentStatus
from modules.document.object_write import (
    DocumentObjectWriteIntent,
    ObjectWriteIdentity,
    ObjectWriteState,
)
from modules.document.object_write_repository import (
    PostgresObjectWriteRepository,
    ReferenceStatus,
)
from modules.identity.models import User, UserStatus
from modules.ingestion.models import IngestionJob, IngestionJobStatus, IngestionJobType
from modules.ingestion.outbox import (
    INGESTION_EVENT_VERSION,
    INGESTION_QUEUED_EVENT_TYPE,
    IngestionJobOutbox,
)
from modules.knowledge_base.models import KnowledgeBase, KnowledgeBaseStatus
from modules.tenant.models import Tenant, TenantStatus
from repositories.base import Base


@dataclass(frozen=True, slots=True)
class BusinessNamespace:
    tenant_id: UUID
    user_id: UUID
    knowledge_base_id: UUID


@dataclass(frozen=True, slots=True)
class RepositoryDatabase:
    engine: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]
    primary: BusinessNamespace
    secondary: BusinessNamespace


@pytest_asyncio.fixture
async def repository_database() -> AsyncIterator[RepositoryDatabase]:
    database_url = os.environ.get("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("TEST_DATABASE_URL is not configured for real PostgreSQL repository tests")

    schema = f"object_write_repository_{uuid4().hex[:12]}"
    admin_engine = create_async_engine(make_url(database_url), pool_size=1)
    schema_engine: AsyncEngine | None = None
    try:
        async with admin_engine.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        schema_engine = create_async_engine(
            make_url(database_url),
            connect_args={"server_settings": {"search_path": f"{schema},pg_catalog"}},
        )
        assert ALL_MODELS
        async with schema_engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        session_factory = async_sessionmaker(
            schema_engine,
            expire_on_commit=False,
            class_=AsyncSession,
        )
        namespaces = await _seed_business_namespaces(session_factory)
        yield RepositoryDatabase(
            engine=schema_engine,
            session_factory=session_factory,
            primary=namespaces[0],
            secondary=namespaces[1],
        )
    finally:
        if schema_engine is not None:
            await schema_engine.dispose()
        async with admin_engine.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await admin_engine.dispose()


async def _seed_business_namespaces(
    session_factory: async_sessionmaker[AsyncSession],
) -> tuple[BusinessNamespace, BusinessNamespace]:
    namespaces: list[BusinessNamespace] = []
    async with session_factory.begin() as session:
        for sequence in range(2):
            suffix = uuid4().hex
            tenant = Tenant(
                name=f"Object write tenant {sequence}",
                slug=f"object-write-{suffix}",
                status=TenantStatus.ACTIVE,
            )
            session.add(tenant)
            await session.flush()
            user = User(
                tenant_id=tenant.id,
                email=f"object-write-{suffix}@example.test",
                display_name="Object Write Test User",
                status=UserStatus.ACTIVE,
            )
            session.add(user)
            await session.flush()
            knowledge_base = KnowledgeBase(
                tenant_id=tenant.id,
                name=f"Object write knowledge base {sequence}",
                status=KnowledgeBaseStatus.ACTIVE,
                created_by_user_id=user.id,
            )
            session.add(knowledge_base)
            await session.flush()
            namespaces.append(
                BusinessNamespace(
                    tenant_id=tenant.id,
                    user_id=user.id,
                    knowledge_base_id=knowledge_base.id,
                )
            )
    return namespaces[0], namespaces[1]


def _identity(
    database: RepositoryDatabase,
    *,
    namespace: BusinessNamespace | None = None,
) -> ObjectWriteIdentity:
    selected = namespace or database.primary
    document_id = uuid4()
    return ObjectWriteIdentity(
        intent_id=uuid4(),
        document_id=document_id,
        ingestion_job_id=uuid4(),
        tenant_id=selected.tenant_id,
        knowledge_base_id=selected.knowledge_base_id,
        document_family_id=uuid4(),
        version=1,
        source_document_id=None,
        object_key=(
            f"tenants/{selected.tenant_id}/knowledge-bases/"
            f"{selected.knowledge_base_id}/documents/{document_id}/v1/document.txt"
        ),
        expected_checksum="a" * 64,
        file_size_bytes=17,
        mime_type="text/plain",
    )


async def _database_now(database: RepositoryDatabase) -> datetime:
    async with database.session_factory() as session:
        value = await session.scalar(select(func.clock_timestamp()))
    assert value is not None
    return value


async def _seed_intent(
    database: RepositoryDatabase,
    *,
    identity: ObjectWriteIdentity | None = None,
    state: ObjectWriteState = ObjectWriteState.RESERVED,
    next_attempt_at: datetime | None = None,
    cleanup_after: datetime | None = None,
    created_at: datetime | None = None,
    failure_count: int = 0,
    lease_owner: str | None = None,
    lease_expires_at: datetime | None = None,
    last_attempt_at: datetime | None = None,
    last_error: str | None = None,
) -> ObjectWriteIdentity:
    selected_identity = identity or _identity(database)
    now = await _database_now(database)
    due_at = next_attempt_at or now - timedelta(minutes=1)
    if cleanup_after is None and state in {
        ObjectWriteState.RESERVED,
        ObjectWriteState.OBJECT_VERIFIED,
        ObjectWriteState.CLEANUP_PENDING,
    }:
        cleanup_after = due_at
    terminal = state in {
        ObjectWriteState.REFERENCED,
        ObjectWriteState.CLEANED,
        ObjectWriteState.MANUAL_REVIEW,
    }
    intent = DocumentObjectWriteIntent(
        id=selected_identity.intent_id,
        document_id=selected_identity.document_id,
        ingestion_job_id=selected_identity.ingestion_job_id,
        tenant_id=selected_identity.tenant_id,
        knowledge_base_id=selected_identity.knowledge_base_id,
        document_family_id=selected_identity.document_family_id,
        version=selected_identity.version,
        source_document_id=selected_identity.source_document_id,
        object_key=selected_identity.object_key,
        expected_checksum=selected_identity.expected_checksum,
        file_size_bytes=selected_identity.file_size_bytes,
        mime_type=selected_identity.mime_type,
        state=state,
        trace_id=f"object-write-repository:{selected_identity.intent_id}",
        next_attempt_at=due_at,
        attempt_count=failure_count,
        failure_count=failure_count,
        lease_owner=lease_owner,
        lease_expires_at=lease_expires_at,
        last_attempt_at=last_attempt_at,
        last_error=last_error,
        object_verified_at=(now if state is ObjectWriteState.OBJECT_VERIFIED else None),
        referenced_at=(now if state is ObjectWriteState.REFERENCED else None),
        cleanup_after=(None if terminal else cleanup_after),
        completed_at=(now if terminal else None),
        created_at=created_at or now,
    )
    async with database.session_factory.begin() as session:
        session.add(intent)
    return selected_identity


def _outbox_payload(identity: ObjectWriteIdentity, *, job_type: str = "ingest") -> dict[str, str]:
    return {
        "event_version": INGESTION_EVENT_VERSION,
        "event_type": INGESTION_QUEUED_EVENT_TYPE,
        "job_id": str(identity.ingestion_job_id),
        "tenant_id": str(identity.tenant_id),
        "document_id": str(identity.document_id),
        "job_type": job_type,
        "security_level": "1",
        "occurred_at": "2026-08-22T00:00:00Z",
        "trace_id": f"object-write-repository:{identity.intent_id}",
    }


class _ScalarRows:
    def __init__(self, rows: list[object]) -> None:
        self._rows = rows

    def all(self) -> list[object]:
        return self._rows


class _ReferenceInspectionSession:
    def __init__(
        self,
        *,
        intent: DocumentObjectWriteIntent,
        alternate_documents: list[Document],
    ) -> None:
        self.intent = intent
        self.alternate_documents = alternate_documents

    async def __aenter__(self) -> _ReferenceInspectionSession:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def get(self, model: type[object], row_id: UUID) -> object | None:
        if model is DocumentObjectWriteIntent and row_id == self.intent.id:
            return self.intent
        return None

    async def scalars(self, _statement: object) -> _ScalarRows:
        return _ScalarRows(list(self.alternate_documents))


class _ReferenceInspectionSessionFactory:
    def __init__(self, session: _ReferenceInspectionSession) -> None:
        self.session = session

    def __call__(self) -> _ReferenceInspectionSession:
        return self.session


async def _seed_reference_facts(
    database: RepositoryDatabase,
    identity: ObjectWriteIdentity,
    *,
    namespace: BusinessNamespace | None = None,
    object_key: str | None = None,
    checksum: str | None = None,
    document_family_id: UUID | None = None,
    version: int | None = None,
    job_id: UUID | None = None,
    job_type: IngestionJobType = IngestionJobType.INGEST,
    include_job: bool = True,
    include_outbox: bool = True,
    outbox_tenant_id: UUID | None = None,
    outbox_payload_job_type: str = "ingest",
) -> None:
    selected = namespace or database.primary
    selected_job_id = job_id or identity.ingestion_job_id
    async with database.session_factory.begin() as session:
        document = Document(
            id=identity.document_id,
            tenant_id=selected.tenant_id,
            knowledge_base_id=selected.knowledge_base_id,
            document_family_id=document_family_id or identity.document_family_id,
            version=version or identity.version,
            is_current=True,
            status=DocumentStatus.UPLOADED,
            source_type=DocumentSourceType.UPLOAD,
            original_filename="document.txt",
            object_key=object_key or identity.object_key,
            mime_type=identity.mime_type,
            file_size_bytes=identity.file_size_bytes,
            checksum=checksum or identity.expected_checksum,
            security_level=1,
            created_by_user_id=selected.user_id,
        )
        session.add(document)
        await session.flush()
        if not include_job:
            return
        job = IngestionJob(
            id=selected_job_id,
            tenant_id=selected.tenant_id,
            document_id=identity.document_id,
            job_type=job_type,
            status=IngestionJobStatus.QUEUED,
            current_stage="uploaded",
            progress=0,
            retry_count=0,
            max_retries=3,
        )
        session.add(job)
        await session.flush()
        if include_outbox:
            payload = _outbox_payload(identity, job_type=outbox_payload_job_type)
            payload["job_id"] = str(selected_job_id)
            payload["tenant_id"] = str(selected.tenant_id)
            session.add(
                IngestionJobOutbox(
                    job_id=selected_job_id,
                    tenant_id=outbox_tenant_id or selected.tenant_id,
                    payload=payload,
                )
            )


@pytest.mark.asyncio
async def test_two_owners_claim_disjoint_due_rows(
    repository_database: RepositoryDatabase,
) -> None:
    first = await _seed_intent(repository_database)
    second = await _seed_intent(repository_database)
    repository = PostgresObjectWriteRepository(repository_database.session_factory)

    owner_a, owner_b = await asyncio.gather(
        repository.claim_due(owner="reconciler-a", lease_seconds=17, batch_size=1),
        repository.claim_due(owner="reconciler-b", lease_seconds=17, batch_size=1),
    )

    assert len(owner_a) == len(owner_b) == 1
    assert owner_a[0].identity.intent_id != owner_b[0].identity.intent_id
    assert {owner_a[0].identity.intent_id, owner_b[0].identity.intent_id} == {
        first.intent_id,
        second.intent_id,
    }
    async with repository_database.session_factory() as session:
        owners = dict(
            (
                await session.execute(
                    select(
                        DocumentObjectWriteIntent.id,
                        DocumentObjectWriteIntent.lease_owner,
                    )
                )
            ).all()
        )
    assert set(owners.values()) == {"reconciler-a", "reconciler-b"}


@pytest.mark.asyncio
async def test_claim_skips_a_due_row_locked_by_another_transaction(
    repository_database: RepositoryDatabase,
) -> None:
    now = await _database_now(repository_database)
    locked = await _seed_intent(
        repository_database,
        next_attempt_at=now - timedelta(minutes=2),
        cleanup_after=now - timedelta(minutes=2),
    )
    available = await _seed_intent(
        repository_database,
        next_attempt_at=now - timedelta(minutes=1),
        cleanup_after=now - timedelta(minutes=1),
    )
    repository = PostgresObjectWriteRepository(repository_database.session_factory)

    async with repository_database.session_factory.begin() as locking_session:
        locked_row = await locking_session.scalar(
            select(DocumentObjectWriteIntent)
            .where(DocumentObjectWriteIntent.id == locked.intent_id)
            .with_for_update()
        )
        assert locked_row is not None
        claimed = await asyncio.wait_for(
            repository.claim_due(
                owner="reconciler-skip-locked",
                lease_seconds=30,
                batch_size=1,
            ),
            timeout=1,
        )

    assert [item.identity.intent_id for item in claimed] == [available.intent_id]


@pytest.mark.asyncio
async def test_claim_uses_database_clock_and_preserves_live_lease(
    repository_database: RepositoryDatabase,
) -> None:
    now = await _database_now(repository_database)
    live = await _seed_intent(
        repository_database,
        lease_owner="reconciler-live",
        lease_expires_at=now + timedelta(minutes=5),
    )
    expired = await _seed_intent(
        repository_database,
        lease_owner="reconciler-expired",
        lease_expires_at=now - timedelta(seconds=1),
    )
    repository = PostgresObjectWriteRepository(repository_database.session_factory)

    claimed = await repository.claim_due(
        owner="reconciler-new",
        lease_seconds=23,
        batch_size=10,
    )

    assert [item.identity.intent_id for item in claimed] == [expired.intent_id]
    async with repository_database.session_factory() as session:
        persisted_live = await session.get(DocumentObjectWriteIntent, live.intent_id)
        persisted_expired = await session.get(DocumentObjectWriteIntent, expired.intent_id)
    assert persisted_live is not None and persisted_live.lease_owner == "reconciler-live"
    assert persisted_expired is not None
    assert persisted_expired.lease_owner == "reconciler-new"
    assert persisted_expired.lease_expires_at is not None
    assert persisted_expired.lease_expires_at - claimed[0].database_now == timedelta(seconds=23)


@pytest.mark.asyncio
async def test_claim_respects_database_due_boundary_batch_and_order(
    repository_database: RepositoryDatabase,
) -> None:
    now = await _database_now(repository_database)
    first = await _seed_intent(
        repository_database,
        next_attempt_at=now - timedelta(minutes=3),
        cleanup_after=now - timedelta(minutes=3),
        created_at=now - timedelta(minutes=5),
    )
    second = await _seed_intent(
        repository_database,
        next_attempt_at=now - timedelta(minutes=2),
        cleanup_after=now - timedelta(minutes=2),
        created_at=now - timedelta(minutes=4),
    )
    await _seed_intent(
        repository_database,
        next_attempt_at=now - timedelta(minutes=1),
        cleanup_after=now - timedelta(minutes=1),
        created_at=now - timedelta(minutes=3),
    )
    future = await _seed_intent(
        repository_database,
        next_attempt_at=now + timedelta(minutes=2),
        cleanup_after=now + timedelta(minutes=2),
        created_at=now - timedelta(minutes=2),
    )
    repository = PostgresObjectWriteRepository(repository_database.session_factory)

    claimed = await repository.claim_due(
        owner="reconciler-order",
        lease_seconds=30,
        batch_size=2,
    )

    assert [item.identity.intent_id for item in claimed] == [first.intent_id, second.intent_id]
    assert all(item.cleanup_after <= item.database_now for item in claimed)
    async with repository_database.session_factory() as session:
        persisted_future = await session.get(DocumentObjectWriteIntent, future.intent_id)
    assert persisted_future is not None and persisted_future.lease_owner is None


@pytest.mark.asyncio
async def test_renew_lease_for_delete_extends_current_live_owner_from_database_clock(
    repository_database: RepositoryDatabase,
) -> None:
    identity = await _seed_intent(repository_database)
    repository = PostgresObjectWriteRepository(repository_database.session_factory)
    claimed = await repository.claim_due(
        owner="reconciler-owner",
        lease_seconds=2,
        batch_size=1,
    )
    assert [item.identity.intent_id for item in claimed] == [identity.intent_id]
    before = await _database_now(repository_database)

    renewed = await repository.renew_lease_for_delete(
        intent_id=identity.intent_id,
        owner="reconciler-owner",
        lease_seconds=17,
    )
    after = await _database_now(repository_database)

    assert renewed is True
    async with repository_database.session_factory() as session:
        persisted = await session.get(DocumentObjectWriteIntent, identity.intent_id)
    assert persisted is not None and persisted.lease_expires_at is not None
    assert before + timedelta(seconds=17) <= persisted.lease_expires_at
    assert persisted.lease_expires_at <= after + timedelta(seconds=17)


@pytest.mark.asyncio
async def test_renew_lease_for_delete_rejects_wrong_or_expired_owner_without_mutation(
    repository_database: RepositoryDatabase,
) -> None:
    identity = await _seed_intent(repository_database)
    repository = PostgresObjectWriteRepository(repository_database.session_factory)
    await repository.claim_due(
        owner="reconciler-owner",
        lease_seconds=60,
        batch_size=1,
    )
    async with repository_database.session_factory() as session:
        initially_claimed = await session.get(DocumentObjectWriteIntent, identity.intent_id)
        assert initially_claimed is not None
        original_expiry = initially_claimed.lease_expires_at

    wrong_owner = await repository.renew_lease_for_delete(
        intent_id=identity.intent_id,
        owner="other-owner",
        lease_seconds=17,
    )
    async with repository_database.session_factory.begin() as session:
        persisted = await session.get(DocumentObjectWriteIntent, identity.intent_id)
        assert persisted is not None and persisted.lease_expires_at == original_expiry
        persisted.lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)

    expired_owner = await repository.renew_lease_for_delete(
        intent_id=identity.intent_id,
        owner="reconciler-owner",
        lease_seconds=17,
    )

    assert wrong_owner is False
    assert expired_owner is False
    async with repository_database.session_factory() as session:
        persisted = await session.get(DocumentObjectWriteIntent, identity.intent_id)
    assert persisted is not None
    assert persisted.lease_owner == "reconciler-owner"
    assert persisted.lease_expires_at is not None
    assert persisted.lease_expires_at < datetime.now(UTC)


@pytest.mark.asyncio
async def test_reference_inspection_returns_absent_only_when_all_business_facts_are_absent(
    repository_database: RepositoryDatabase,
) -> None:
    identity = await _seed_intent(repository_database)
    repository = PostgresObjectWriteRepository(repository_database.session_factory)

    inspection = await repository.inspect_reference(intent_id=identity.intent_id)

    assert inspection.status is ReferenceStatus.ABSENT
    assert inspection.reason is None


@pytest.mark.asyncio
async def test_reference_inspection_unit_rejects_alternate_key_reference() -> None:
    tenant_id = uuid4()
    knowledge_base_id = uuid4()
    user_id = uuid4()
    identity = ObjectWriteIdentity(
        intent_id=uuid4(),
        document_id=uuid4(),
        ingestion_job_id=uuid4(),
        tenant_id=tenant_id,
        knowledge_base_id=knowledge_base_id,
        document_family_id=uuid4(),
        version=1,
        source_document_id=None,
        object_key="tenants/t/knowledge-bases/k/documents/d/v1/document.txt",
        expected_checksum="a" * 64,
        file_size_bytes=17,
        mime_type="text/plain",
    )
    intent = DocumentObjectWriteIntent(
        id=identity.intent_id,
        document_id=identity.document_id,
        ingestion_job_id=identity.ingestion_job_id,
        tenant_id=identity.tenant_id,
        knowledge_base_id=identity.knowledge_base_id,
        document_family_id=identity.document_family_id,
        version=identity.version,
        source_document_id=None,
        object_key=identity.object_key,
        expected_checksum=identity.expected_checksum,
        file_size_bytes=identity.file_size_bytes,
        mime_type=identity.mime_type,
        state=ObjectWriteState.RESERVED,
        trace_id="unit-reference-inspection",
    )
    alternate = Document(
        id=uuid4(),
        tenant_id=tenant_id,
        knowledge_base_id=knowledge_base_id,
        document_family_id=uuid4(),
        version=1,
        is_current=True,
        status=DocumentStatus.DELETED,
        source_type=DocumentSourceType.UPLOAD,
        original_filename="alternate.txt",
        object_key=identity.object_key,
        mime_type="text/plain",
        file_size_bytes=17,
        checksum="a" * 64,
        security_level=1,
        created_by_user_id=user_id,
        deleted_at=datetime(2026, 8, 22, tzinfo=UTC),
    )
    session = _ReferenceInspectionSession(
        intent=intent,
        alternate_documents=[alternate],
    )
    repository = PostgresObjectWriteRepository(  # type: ignore[arg-type]
        _ReferenceInspectionSessionFactory(session)
    )

    inspection = await repository.inspect_reference(intent_id=identity.intent_id)

    assert inspection.status is ReferenceStatus.CONFLICT
    assert inspection.reason == "another document references the intent object key"


@pytest.mark.parametrize(
    ("namespace_name", "status"),
    [
        ("primary", DocumentStatus.UPLOADED),
        ("primary", DocumentStatus.DELETED),
        ("secondary", DocumentStatus.UPLOADED),
        ("secondary", DocumentStatus.DELETED),
    ],
)
@pytest.mark.asyncio
async def test_reference_inspection_real_postgres_rejects_every_alternate_key_reference(
    repository_database: RepositoryDatabase,
    namespace_name: str,
    status: DocumentStatus,
) -> None:
    identity = await _seed_intent(repository_database)
    namespace = getattr(repository_database, namespace_name)
    async with repository_database.session_factory.begin() as session:
        session.add(
            Document(
                tenant_id=namespace.tenant_id,
                knowledge_base_id=namespace.knowledge_base_id,
                document_family_id=uuid4(),
                version=1,
                is_current=True,
                status=status,
                source_type=DocumentSourceType.UPLOAD,
                original_filename="alternate.txt",
                object_key=identity.object_key,
                mime_type=identity.mime_type,
                file_size_bytes=identity.file_size_bytes,
                checksum=identity.expected_checksum,
                security_level=1,
                created_by_user_id=namespace.user_id,
                deleted_at=(
                    datetime(2026, 8, 22, tzinfo=UTC) if status is DocumentStatus.DELETED else None
                ),
            )
        )
    repository = PostgresObjectWriteRepository(repository_database.session_factory)

    inspection = await repository.inspect_reference(intent_id=identity.intent_id)

    assert inspection.status is ReferenceStatus.CONFLICT
    assert inspection.reason == "another document references the intent object key"


@pytest.mark.asyncio
async def test_reference_inspection_rejects_an_alternate_key_reference_beside_exact_facts(
    repository_database: RepositoryDatabase,
) -> None:
    identity = await _seed_intent(repository_database)
    await _seed_reference_facts(repository_database, identity)
    namespace = repository_database.secondary
    async with repository_database.session_factory.begin() as session:
        session.add(
            Document(
                tenant_id=namespace.tenant_id,
                knowledge_base_id=namespace.knowledge_base_id,
                document_family_id=uuid4(),
                version=1,
                is_current=True,
                status=DocumentStatus.UPLOADED,
                source_type=DocumentSourceType.UPLOAD,
                original_filename="alternate.txt",
                object_key=identity.object_key,
                mime_type=identity.mime_type,
                file_size_bytes=identity.file_size_bytes,
                checksum=identity.expected_checksum,
                security_level=1,
                created_by_user_id=namespace.user_id,
            )
        )
    repository = PostgresObjectWriteRepository(repository_database.session_factory)

    inspection = await repository.inspect_reference(intent_id=identity.intent_id)

    assert inspection.status is ReferenceStatus.CONFLICT
    assert inspection.reason == "another document references the intent object key"


@pytest.mark.asyncio
async def test_reference_inspection_accepts_only_the_exact_document_job_and_outbox(
    repository_database: RepositoryDatabase,
) -> None:
    identity = await _seed_intent(repository_database)
    await _seed_reference_facts(repository_database, identity)
    repository = PostgresObjectWriteRepository(repository_database.session_factory)

    inspection = await repository.inspect_reference(intent_id=identity.intent_id)

    assert inspection.status is ReferenceStatus.EXACT
    assert inspection.reason is None


@pytest.mark.parametrize(
    "payload",
    [None, ["not", "an", "object"]],
    ids=["json-null", "json-array"],
)
@pytest.mark.asyncio
async def test_reference_inspection_rejects_a_non_object_outbox_payload(
    repository_database: RepositoryDatabase,
    payload: object,
) -> None:
    identity = await _seed_intent(repository_database)
    await _seed_reference_facts(repository_database, identity)
    async with repository_database.session_factory.begin() as session:
        await session.execute(
            update(IngestionJobOutbox)
            .where(IngestionJobOutbox.job_id == identity.ingestion_job_id)
            .values(payload=payload)
        )
    repository = PostgresObjectWriteRepository(repository_database.session_factory)

    inspection = await repository.inspect_reference(intent_id=identity.intent_id)

    assert inspection.status is ReferenceStatus.CONFLICT
    assert inspection.reason is not None


@pytest.mark.parametrize("partial", ["document", "document_job", "different_job"])
@pytest.mark.asyncio
async def test_reference_inspection_rejects_partial_or_different_job_facts(
    repository_database: RepositoryDatabase,
    partial: str,
) -> None:
    identity = await _seed_intent(repository_database)
    await _seed_reference_facts(
        repository_database,
        identity,
        job_id=(uuid4() if partial == "different_job" else None),
        include_job=partial != "document",
        include_outbox=partial == "different_job",
    )
    repository = PostgresObjectWriteRepository(repository_database.session_factory)

    inspection = await repository.inspect_reference(intent_id=identity.intent_id)

    assert inspection.status is ReferenceStatus.CONFLICT
    assert inspection.reason is not None


@pytest.mark.parametrize(
    "mismatch",
    ["object_key", "checksum", "family", "version", "tenant", "job_type", "outbox"],
)
@pytest.mark.asyncio
async def test_reference_inspection_rejects_every_immutable_reference_mismatch(
    repository_database: RepositoryDatabase,
    mismatch: str,
) -> None:
    identity = await _seed_intent(repository_database)
    await _seed_reference_facts(
        repository_database,
        identity,
        namespace=(repository_database.secondary if mismatch == "tenant" else None),
        object_key=("documents/conflicting-key" if mismatch == "object_key" else None),
        checksum=("b" * 64 if mismatch == "checksum" else None),
        document_family_id=(uuid4() if mismatch == "family" else None),
        version=(2 if mismatch == "version" else None),
        job_type=(
            IngestionJobType.REPROCESS if mismatch == "job_type" else IngestionJobType.INGEST
        ),
        outbox_tenant_id=(
            repository_database.secondary.tenant_id if mismatch == "outbox" else None
        ),
        outbox_payload_job_type=("delete" if mismatch == "outbox" else "ingest"),
    )
    repository = PostgresObjectWriteRepository(repository_database.session_factory)

    inspection = await repository.inspect_reference(intent_id=identity.intent_id)

    assert inspection.status is ReferenceStatus.CONFLICT
    assert inspection.reason is not None


@pytest.mark.parametrize(
    "mismatch",
    [
        "document_size",
        "document_mime",
        "outbox_row_tenant_id",
        "outbox_event_version",
        "outbox_event_type",
        "outbox_payload_job_id",
        "outbox_payload_tenant_id",
        "outbox_payload_document_id",
        "outbox_payload_job_type",
    ],
)
@pytest.mark.asyncio
async def test_reference_inspection_rejects_each_independent_reference_identity_mismatch(
    repository_database: RepositoryDatabase,
    mismatch: str,
) -> None:
    identity = await _seed_intent(repository_database)
    await _seed_reference_facts(repository_database, identity)
    async with repository_database.session_factory.begin() as session:
        document = await session.get(Document, identity.document_id)
        outbox = await session.get(IngestionJobOutbox, identity.ingestion_job_id)
        assert document is not None and outbox is not None
        if mismatch == "document_size":
            document.file_size_bytes += 1
        elif mismatch == "document_mime":
            document.mime_type = "application/pdf"
        elif mismatch == "outbox_row_tenant_id":
            outbox.tenant_id = repository_database.secondary.tenant_id
        else:
            payload = dict(outbox.payload)
            payload_field = mismatch.removeprefix("outbox_").removeprefix("payload_")
            payload[payload_field] = {
                "event_version": "999",
                "event_type": "ingestion_job.wrong",
                "job_id": str(uuid4()),
                "tenant_id": str(repository_database.secondary.tenant_id),
                "document_id": str(uuid4()),
                "job_type": IngestionJobType.DELETE.value,
            }[payload_field]
            outbox.payload = payload
    repository = PostgresObjectWriteRepository(repository_database.session_factory)

    inspection = await repository.inspect_reference(intent_id=identity.intent_id)

    assert inspection.status is ReferenceStatus.CONFLICT
    assert inspection.reason == ("document reference facts conflict with the object write intent")


@pytest.mark.asyncio
async def test_every_writeback_rejects_a_lost_owner_without_mutation(
    repository_database: RepositoryDatabase,
) -> None:
    identity = await _seed_intent(repository_database)
    repository = PostgresObjectWriteRepository(repository_database.session_factory)
    claimed = await repository.claim_due(owner="reconciler-owner", lease_seconds=60, batch_size=1)
    assert [item.identity.intent_id for item in claimed] == [identity.intent_id]
    grace = claimed[0].database_now + timedelta(minutes=10)

    results = [
        await repository.record_referenced(intent_id=identity.intent_id, owner="lost-owner"),
        await repository.defer_until_grace(
            intent_id=identity.intent_id,
            owner="lost-owner",
            cleanup_after=grace,
        ),
        await repository.record_cleaned(intent_id=identity.intent_id, owner="lost-owner"),
        await repository.record_manual_review(
            intent_id=identity.intent_id,
            owner="lost-owner",
            error="safe conflict",
        ),
        await repository.record_failed(
            intent_id=identity.intent_id,
            owner="lost-owner",
            retry_delay_seconds=5,
            error="safe retry",
        ),
        await repository.record_failed_manual_review(
            intent_id=identity.intent_id,
            owner="lost-owner",
            error="safe exhausted retry",
        ),
    ]

    assert results == [False, False, False, False, False, False]
    async with repository_database.session_factory() as session:
        persisted = await session.get(DocumentObjectWriteIntent, identity.intent_id)
    assert persisted is not None
    assert persisted.state is ObjectWriteState.RESERVED
    assert persisted.lease_owner == "reconciler-owner"
    assert persisted.attempt_count == persisted.failure_count == 0
    assert persisted.last_error is None


@pytest.mark.asyncio
async def test_writeback_rejects_an_expired_lease_even_for_the_same_owner(
    repository_database: RepositoryDatabase,
) -> None:
    identity = await _seed_intent(repository_database)
    repository = PostgresObjectWriteRepository(repository_database.session_factory)
    await repository.claim_due(owner="reconciler-owner", lease_seconds=60, batch_size=1)
    async with repository_database.session_factory.begin() as session:
        await session.execute(
            update(DocumentObjectWriteIntent)
            .where(DocumentObjectWriteIntent.id == identity.intent_id)
            .values(lease_expires_at=func.clock_timestamp() - timedelta(seconds=1))
        )

    recorded = await repository.record_cleaned(
        intent_id=identity.intent_id,
        owner="reconciler-owner",
    )

    assert recorded is False
    async with repository_database.session_factory() as session:
        persisted = await session.get(DocumentObjectWriteIntent, identity.intent_id)
    assert persisted is not None
    assert persisted.state is ObjectWriteState.RESERVED
    assert persisted.lease_owner == "reconciler-owner"


@pytest.mark.asyncio
async def test_lease_owned_writebacks_persist_exact_states_and_database_timestamps(
    repository_database: RepositoryDatabase,
) -> None:
    identities = [await _seed_intent(repository_database) for _ in range(6)]
    repository = PostgresObjectWriteRepository(repository_database.session_factory)
    claimed = await repository.claim_due(owner="reconciler-writes", lease_seconds=60, batch_size=6)
    assert {item.identity.intent_id for item in claimed} == {
        identity.intent_id for identity in identities
    }
    before = await _database_now(repository_database)
    future_grace = before + timedelta(minutes=20)

    referenced = await repository.record_referenced(
        intent_id=identities[0].intent_id,
        owner="reconciler-writes",
    )
    deferred = await repository.defer_until_grace(
        intent_id=identities[1].intent_id,
        owner="reconciler-writes",
        cleanup_after=future_grace,
    )
    cleaned = await repository.record_cleaned(
        intent_id=identities[2].intent_id,
        owner="reconciler-writes",
    )
    reviewed = await repository.record_manual_review(
        intent_id=identities[3].intent_id,
        owner="reconciler-writes",
        error="x" * 1200,
    )
    failed = await repository.record_failed(
        intent_id=identities[4].intent_id,
        owner="reconciler-writes",
        retry_delay_seconds=11,
        error="y" * 1200,
    )
    exhausted = await repository.record_failed_manual_review(
        intent_id=identities[5].intent_id,
        owner="reconciler-writes",
        error="z" * 1200,
    )
    after = await _database_now(repository_database)

    assert [referenced, deferred, cleaned, reviewed, failed, exhausted] == [True] * 6
    async with repository_database.session_factory() as session:
        persisted = {
            item.id: item
            for item in (
                await session.scalars(
                    select(DocumentObjectWriteIntent).where(
                        DocumentObjectWriteIntent.id.in_(
                            [identity.intent_id for identity in identities]
                        )
                    )
                )
            ).all()
        }
    referenced_row = persisted[identities[0].intent_id]
    assert referenced_row.state is ObjectWriteState.REFERENCED
    assert referenced_row.referenced_at is not None
    assert before <= referenced_row.referenced_at <= after
    assert referenced_row.completed_at == referenced_row.referenced_at
    assert referenced_row.lease_owner is referenced_row.lease_expires_at is None

    deferred_row = persisted[identities[1].intent_id]
    assert deferred_row.state is ObjectWriteState.CLEANUP_PENDING
    assert deferred_row.cleanup_after == deferred_row.next_attempt_at == future_grace
    assert deferred_row.lease_owner is deferred_row.lease_expires_at is None

    cleaned_row = persisted[identities[2].intent_id]
    assert cleaned_row.state is ObjectWriteState.CLEANED
    assert cleaned_row.referenced_at is None
    assert cleaned_row.cleanup_after is None
    assert cleaned_row.completed_at is not None and before <= cleaned_row.completed_at <= after

    reviewed_row = persisted[identities[3].intent_id]
    assert reviewed_row.state is ObjectWriteState.MANUAL_REVIEW
    assert reviewed_row.completed_at is not None and before <= reviewed_row.completed_at <= after
    assert reviewed_row.last_error == "x" * 1000

    failed_row = persisted[identities[4].intent_id]
    assert failed_row.state is ObjectWriteState.RESERVED
    assert failed_row.attempt_count == failed_row.failure_count == 1
    assert failed_row.last_attempt_at is not None and before <= failed_row.last_attempt_at <= after
    assert failed_row.next_attempt_at - failed_row.last_attempt_at == timedelta(seconds=11)
    assert failed_row.last_error == "y" * 1000
    assert failed_row.lease_owner is failed_row.lease_expires_at is None

    exhausted_row = persisted[identities[5].intent_id]
    assert exhausted_row.state is ObjectWriteState.MANUAL_REVIEW
    assert exhausted_row.attempt_count == exhausted_row.failure_count == 1
    assert exhausted_row.last_attempt_at == exhausted_row.completed_at
    assert exhausted_row.last_attempt_at is not None
    assert before <= exhausted_row.last_attempt_at <= after
    assert exhausted_row.last_error == "z" * 1000
    assert exhausted_row.lease_owner is exhausted_row.lease_expires_at is None


@pytest.mark.asyncio
async def test_metrics_exclude_referenced_and_cleaned_history(
    repository_database: RepositoryDatabase,
) -> None:
    now = await _database_now(repository_database)
    oldest = now - timedelta(hours=4)
    await _seed_intent(
        repository_database,
        state=ObjectWriteState.CLEANUP_PENDING,
        created_at=oldest,
        failure_count=2,
        last_attempt_at=now - timedelta(minutes=3),
        last_error="active retry error",
    )
    await _seed_intent(
        repository_database,
        state=ObjectWriteState.MANUAL_REVIEW,
        created_at=now - timedelta(hours=2),
        failure_count=3,
        last_attempt_at=now - timedelta(minutes=2),
        last_error="manual review error",
    )
    await _seed_intent(
        repository_database,
        state=ObjectWriteState.REFERENCED,
        created_at=now - timedelta(hours=6),
        failure_count=100,
        last_attempt_at=now - timedelta(minutes=1),
        last_error="historical referenced error",
    )
    await _seed_intent(
        repository_database,
        state=ObjectWriteState.CLEANED,
        created_at=now - timedelta(hours=5),
        failure_count=200,
        last_attempt_at=now,
        last_error="historical cleaned error",
    )
    repository = PostgresObjectWriteRepository(repository_database.session_factory)

    metrics = await repository.metrics()

    assert metrics.backlog_count == 2
    assert metrics.manual_review_count == 1
    assert metrics.failure_count == 5
    assert metrics.oldest_unresolved_at == oldest
    assert metrics.last_error == "manual review error"
