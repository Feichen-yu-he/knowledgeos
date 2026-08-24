"""Real PostgreSQL and MinIO acceptance tests for recoverable object writes."""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import threading
from collections import Counter
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any
from uuid import UUID, uuid4

import boto3
import pytest
import sqlalchemy as sa
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy import delete, func, select, update
from sqlalchemy.engine import Connection, Engine, make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from clients.object_storage import (
    ObjectStorageClient,
    ObjectStorageConflictError,
    StoredObject,
)
from core.config import Settings
from modules.document import object_write_service
from modules.document.models import Document, DocumentStatus
from modules.document.object_write import DocumentObjectWriteIntent, ObjectWriteState
from modules.document.object_write_reconciler import (
    ObjectWriteReconciler,
    ReconcileResult,
)
from modules.document.object_write_repository import PostgresObjectWriteRepository
from modules.document.object_write_service import reserve_initial_write
from modules.document.service import (
    DocumentVersionConflictError,
    ValidatedUpload,
    create_document_version,
    upload_document,
)
from modules.identity.auth_service import AuthContext, CurrentUser
from modules.identity.models import User, UserStatus
from modules.ingestion.models import IngestionJob
from modules.ingestion.outbox import IngestionJobOutbox
from modules.knowledge_base.models import (
    KnowledgeBase,
    KnowledgeBaseMember,
    KnowledgeBaseMemberRole,
    KnowledgeBaseStatus,
)
from modules.tenant.models import Tenant, TenantStatus

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
MIGRATION_PATH = (
    REPOSITORY_ROOT
    / "apps/api/src/migrations/versions/20260822_0012_document_object_write_intents.py"
)


@dataclass(slots=True)
class RealObjectStorage:
    storage: ObjectStorageClient
    client: Any
    bucket: str
    prefixes: set[str] = field(default_factory=set)

    def track_prefix(self, prefix: str) -> str:
        self.prefixes.add(prefix)
        return prefix


@dataclass(frozen=True, slots=True)
class RealDatabase:
    engine: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]
    current_user: CurrentUser
    knowledge_base_id: UUID


class CommitAppliedThenRaisedSession(AsyncSession):
    async def commit(self) -> None:
        await super().commit()
        raise RuntimeError("writer lease commit outcome unknown")


class CommitAppliedThenCancelledSession(AsyncSession):
    async def commit(self) -> None:
        await super().commit()
        raise asyncio.CancelledError


class BlockingObjectWriteStorage:
    def __init__(self) -> None:
        self.put_started = asyncio.Event()
        self.release_put = asyncio.Event()
        self.delete_calls: list[str] = []

    async def put_bytes_if_absent(
        self,
        *,
        key: str,
        content: bytes,
        content_type: str,
        checksum_sha256: str,
    ) -> StoredObject:
        del key, content_type
        self.put_started.set()
        await self.release_put.wait()
        return StoredObject(
            content_length=len(content),
            etag="late-put",
            checksum_sha256=checksum_sha256,
        )

    async def stat_object(self, *, key: str) -> StoredObject | None:
        del key
        return None

    async def delete_object(self, *, key: str) -> None:
        self.delete_calls.append(key)


def _raw_object_storage_client(settings: Settings) -> Any:
    access_key = (
        settings.object_storage_access_key.get_secret_value()
        if settings.object_storage_access_key
        else ""
    )
    secret_key = (
        settings.object_storage_secret_key.get_secret_value()
        if settings.object_storage_secret_key
        else ""
    )
    return boto3.client(
        "s3",
        endpoint_url=settings.object_storage_endpoint_url,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        region_name=settings.object_storage_region,
        use_ssl=settings.object_storage_use_ssl,
        verify=settings.object_storage_tls_verify,
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
            connect_timeout=settings.object_storage_operation_timeout_seconds / 2,
            read_timeout=settings.object_storage_operation_timeout_seconds / 2,
            retries={"mode": "standard", "total_max_attempts": 1},
        ),
    )


def _keys_with_prefix(client: Any, *, bucket: str, prefix: str) -> list[str]:
    keys: list[str] = []
    continuation_token: str | None = None
    while True:
        request: dict[str, object] = {"Bucket": bucket, "Prefix": prefix}
        if continuation_token is not None:
            request["ContinuationToken"] = continuation_token
        response = client.list_objects_v2(**request)
        keys.extend(item["Key"] for item in response.get("Contents", ()))
        if not response.get("IsTruncated"):
            return keys
        continuation_token = response["NextContinuationToken"]


@pytest.fixture
async def real_object_storage(
    isolated_object_storage_settings: Settings,
) -> AsyncIterator[RealObjectStorage]:
    try:
        storage = ObjectStorageClient(isolated_object_storage_settings)
        client = _raw_object_storage_client(isolated_object_storage_settings)
        bucket = isolated_object_storage_settings.object_storage_bucket
        prefix = f"object-write-integration/{uuid4()}/"
        await asyncio.to_thread(client.list_objects_v2, Bucket=bucket, Prefix=prefix, MaxKeys=1)
    except (BotoCoreError, ClientError, RuntimeError, ValueError):
        pytest.fail("Object storage is unavailable", pytrace=False)

    harness = RealObjectStorage(
        storage=storage,
        client=client,
        bucket=bucket,
        prefixes={prefix},
    )
    try:
        yield harness
    finally:
        for tracked_prefix in harness.prefixes:
            keys = await asyncio.to_thread(
                _keys_with_prefix,
                harness.client,
                bucket=harness.bucket,
                prefix=tracked_prefix,
            )
            if keys:
                await asyncio.to_thread(
                    harness.client.delete_objects,
                    Bucket=harness.bucket,
                    Delete={"Objects": [{"Key": key} for key in keys], "Quiet": True},
                )


@pytest.fixture
async def real_database(
    isolated_database_url: str,
    real_object_storage: RealObjectStorage,
) -> AsyncIterator[RealDatabase]:
    engine = create_async_engine(
        make_url(isolated_database_url),
        poolclass=NullPool,
    )
    try:
        async with engine.connect() as connection:
            await connection.execute(sa.text("SELECT 1"))
    except sa.exc.SQLAlchemyError:
        await engine.dispose()
        pytest.fail("PostgreSQL is unavailable", pytrace=False)

    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    tenant_id = uuid4()
    user_id = uuid4()
    knowledge_base_id = uuid4()
    tenant = Tenant(
        id=tenant_id,
        name="Object write integration tenant",
        slug=f"object-write-{tenant_id.hex}",
        status=TenantStatus.ACTIVE,
    )
    user = User(
        id=user_id,
        tenant_id=tenant_id,
        email=f"object-write-{user_id.hex}@example.test",
        display_name="Object Write Integration",
        status=UserStatus.ACTIVE,
        security_level=3,
    )
    knowledge_base = KnowledgeBase(
        id=knowledge_base_id,
        tenant_id=tenant_id,
        name=f"Object write {knowledge_base_id.hex}",
        description="Isolated real-infrastructure acceptance data",
        status=KnowledgeBaseStatus.ACTIVE,
        created_by_user_id=user_id,
    )
    membership = KnowledgeBaseMember(
        id=uuid4(),
        tenant_id=tenant_id,
        knowledge_base_id=knowledge_base_id,
        user_id=user_id,
        member_role=KnowledgeBaseMemberRole.OWNER,
    )
    try:
        async with session_factory.begin() as session:
            session.add(tenant)
            await session.flush()
            session.add(user)
            await session.flush()
            session.add(knowledge_base)
            await session.flush()
            session.add(membership)
        current_user = CurrentUser(
            user=user,
            tenant=tenant,
            auth=AuthContext(
                user_id=user_id,
                tenant_id=tenant_id,
                user_status=UserStatus.ACTIVE,
                role_codes=("admin",),
                trace_id=f"object-write-integration:{tenant_id}",
            ),
        )
        real_object_storage.track_prefix(f"tenants/{tenant_id}/")
        yield RealDatabase(
            engine=engine,
            session_factory=session_factory,
            current_user=current_user,
            knowledge_base_id=knowledge_base_id,
        )
    finally:
        async with session_factory.begin() as session:
            await session.execute(
                delete(DocumentObjectWriteIntent).where(
                    DocumentObjectWriteIntent.tenant_id == tenant_id
                )
            )
            await session.execute(
                delete(IngestionJobOutbox).where(IngestionJobOutbox.tenant_id == tenant_id)
            )
            await session.execute(delete(IngestionJob).where(IngestionJob.tenant_id == tenant_id))
            await session.execute(delete(Document).where(Document.tenant_id == tenant_id))
            await session.execute(
                delete(KnowledgeBaseMember).where(KnowledgeBaseMember.tenant_id == tenant_id)
            )
            await session.execute(delete(KnowledgeBase).where(KnowledgeBase.tenant_id == tenant_id))
            await session.execute(delete(User).where(User.tenant_id == tenant_id))
            await session.execute(delete(Tenant).where(Tenant.id == tenant_id))
        await engine.dispose()


def _upload(filename: str, content: bytes) -> ValidatedUpload:
    return ValidatedUpload(
        original_filename=filename,
        safe_filename=filename,
        mime_type="text/plain",
        content=content,
        checksum=hashlib.sha256(content).hexdigest(),
    )


async def _initial_upload(
    database: RealDatabase,
    object_storage: RealObjectStorage,
    *,
    filename: str,
    content: bytes,
):
    async with database.session_factory() as session:
        return await upload_document(
            session,
            current_user=database.current_user,
            knowledge_base_id=database.knowledge_base_id,
            upload=_upload(filename, content),
            object_storage=object_storage.storage,
            security_level=1,
            owner="Integration owner",
            effective_date=None,
            expiry_date=None,
            session_factory=database.session_factory,
        )


def _reconciler(
    database: RealDatabase,
    object_storage: RealObjectStorage,
    *,
    owner: str,
) -> ObjectWriteReconciler:
    return ObjectWriteReconciler(
        repository=PostgresObjectWriteRepository(database.session_factory),
        storage=object_storage.storage,
        owner=owner,
        batch_size=10,
        lease_seconds=30,
        retry_base_seconds=1,
        retry_max_seconds=5,
        max_failures=3,
        operation_timeout_seconds=10,
    )


async def _wait_for_database_clock(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    boundary: datetime,
) -> None:
    async with asyncio.timeout(5):
        while True:
            async with session_factory() as session:
                database_now = await session.scalar(select(func.clock_timestamp()))
            assert database_now is not None
            if database_now >= boundary:
                return
            await asyncio.sleep(0.05)


@pytest.mark.asyncio
async def test_real_minio_conditional_put_preserves_first_body(
    real_object_storage: RealObjectStorage,
) -> None:
    key = f"{next(iter(real_object_storage.prefixes))}conditional.txt"
    first_content = b"immutable first body"
    first_checksum = hashlib.sha256(first_content).hexdigest()
    second_content = b"different replacement body"

    created = await real_object_storage.storage.put_bytes_if_absent(
        key=key,
        content=first_content,
        content_type="text/plain",
        checksum_sha256=first_checksum,
    )
    with pytest.raises(ObjectStorageConflictError):
        await real_object_storage.storage.put_bytes_if_absent(
            key=key,
            content=second_content,
            content_type="text/plain",
            checksum_sha256=hashlib.sha256(second_content).hexdigest(),
        )

    headed = await real_object_storage.storage.stat_object(key=key)
    response = await asyncio.to_thread(
        real_object_storage.client.get_object,
        Bucket=real_object_storage.bucket,
        Key=key,
    )
    persisted_content = await asyncio.to_thread(response["Body"].read)
    assert (
        created
        == headed
        == StoredObject(
            content_length=len(first_content),
            etag=created.etag,
            checksum_sha256=first_checksum,
        )
    )
    assert persisted_content == first_content


@pytest.mark.asyncio
async def test_real_initial_and_version_uploads_finish_with_referenced_intents(
    real_database: RealDatabase,
    real_object_storage: RealObjectStorage,
) -> None:
    initial = await _initial_upload(
        real_database,
        real_object_storage,
        filename="initial.txt",
        content=b"initial version",
    )
    async with real_database.session_factory.begin() as session:
        source = await session.get(Document, initial.document.id)
        assert source is not None
        source.status = DocumentStatus.READY

    async with real_database.session_factory() as session:
        version = await create_document_version(
            session,
            current_user=real_database.current_user,
            document_id=initial.document.id,
            upload=_upload("version.txt", b"second version"),
            object_storage=real_object_storage.storage,
            security_level=1,
            owner=None,
            effective_date=None,
            expiry_date=None,
            session_factory=real_database.session_factory,
        )

    async with real_database.session_factory() as session:
        intents = list(
            (
                await session.scalars(
                    select(DocumentObjectWriteIntent)
                    .where(
                        DocumentObjectWriteIntent.document_id.in_(
                            [initial.document.id, version.document.id]
                        )
                    )
                    .order_by(DocumentObjectWriteIntent.version)
                )
            ).all()
        )
    assert [intent.state for intent in intents] == [
        ObjectWriteState.REFERENCED,
        ObjectWriteState.REFERENCED,
    ]
    assert all(intent.cleanup_after is None for intent in intents)
    stored_objects = await asyncio.gather(
        *(real_object_storage.storage.stat_object(key=intent.object_key) for intent in intents)
    )
    assert all(stored is not None for stored in stored_objects)


@pytest.mark.asyncio
async def test_real_writer_lease_fences_reconciler_when_put_crosses_grace(
    real_database: RealDatabase,
) -> None:
    storage = BlockingObjectWriteStorage()
    upload = _upload("late-writer.txt", b"late writer still owns the mutation")
    async with real_database.session_factory() as request_session:
        upload_task = asyncio.create_task(
            upload_document(
                request_session,
                current_user=real_database.current_user,
                knowledge_base_id=real_database.knowledge_base_id,
                upload=upload,
                object_storage=storage,  # type: ignore[arg-type]
                security_level=1,
                owner=None,
                effective_date=None,
                expiry_date=None,
                session_factory=real_database.session_factory,
            )
        )
        await asyncio.wait_for(storage.put_started.wait(), timeout=5)
        async with real_database.session_factory.begin() as session:
            intent = await session.scalar(
                select(DocumentObjectWriteIntent).where(
                    DocumentObjectWriteIntent.tenant_id
                    == real_database.current_user.auth.tenant_id,
                    DocumentObjectWriteIntent.state == ObjectWriteState.RESERVED,
                )
            )
            assert intent is not None
            intent_id = intent.id
            writer_owner = intent.lease_owner
            writer_expiry = intent.lease_expires_at
            authoritative_past = func.clock_timestamp() - sa.text("INTERVAL '1 second'")
            intent.cleanup_after = authoritative_past
            intent.next_attempt_at = authoritative_past

        claimed = await PostgresObjectWriteRepository(real_database.session_factory).claim_due(
            owner="grace-crossing-reconciler", lease_seconds=30, batch_size=1
        )
        storage.release_put.set()
        outcome = (await asyncio.gather(upload_task, return_exceptions=True))[0]

    assert writer_owner == f"api-writer:{intent_id}"
    assert writer_expiry is not None
    assert claimed == []
    assert not isinstance(outcome, BaseException)
    async with real_database.session_factory() as session:
        persisted = await session.get(DocumentObjectWriteIntent, intent_id)
    assert persisted is not None
    assert persisted.state is ObjectWriteState.REFERENCED
    assert persisted.lease_owner is persisted.lease_expires_at is None
    assert storage.delete_calls == []


@pytest.mark.asyncio
async def test_real_expired_writer_lease_is_recoverable_after_request_crash(
    real_database: RealDatabase,
) -> None:
    upload = _upload("crashed-writer.txt", b"crashed before put")
    async with real_database.session_factory() as session:
        reservation = await reserve_initial_write(
            session,
            current_user=real_database.current_user,
            knowledge_base_id=real_database.knowledge_base_id,
            upload=upload,
            security_level=1,
            owner=None,
            effective_date=None,
            expiry_date=None,
        )
        await object_write_service._acquire_writer_lease(
            session,
            session_factory=real_database.session_factory,
            identity=reservation.identity,
            owner=f"api-writer:{reservation.identity.intent_id}",
            lease_seconds=0.2,
        )
    authoritative_past = func.clock_timestamp() - sa.text("INTERVAL '1 second'")
    async with real_database.session_factory.begin() as session:
        await session.execute(
            update(DocumentObjectWriteIntent)
            .where(DocumentObjectWriteIntent.id == reservation.identity.intent_id)
            .values(cleanup_after=authoritative_past, next_attempt_at=authoritative_past)
        )
        lease_expires_at = await session.scalar(
            select(DocumentObjectWriteIntent.lease_expires_at).where(
                DocumentObjectWriteIntent.id == reservation.identity.intent_id
            )
        )
    assert lease_expires_at is not None
    repository = PostgresObjectWriteRepository(real_database.session_factory)

    assert await repository.claim_due(owner="before-expiry", lease_seconds=30, batch_size=1) == []
    await _wait_for_database_clock(
        real_database.session_factory,
        boundary=lease_expires_at,
    )
    claimed = await repository.claim_due(
        owner="after-expiry",
        lease_seconds=30,
        batch_size=1,
    )

    assert [item.identity.intent_id for item in claimed] == [reservation.identity.intent_id]


@pytest.mark.asyncio
async def test_real_writer_lease_commit_exception_accepts_only_exact_live_readback(
    real_database: RealDatabase,
) -> None:
    upload = _upload("ambiguous-writer-lease.txt", b"lease commit readback")
    async with real_database.session_factory() as session:
        reservation = await reserve_initial_write(
            session,
            current_user=real_database.current_user,
            knowledge_base_id=real_database.knowledge_base_id,
            upload=upload,
            security_level=1,
            owner=None,
            effective_date=None,
            expiry_date=None,
        )
    ambiguous_factory = async_sessionmaker(
        real_database.engine,
        expire_on_commit=False,
        class_=CommitAppliedThenRaisedSession,
    )
    owner = f"api-writer:{reservation.identity.intent_id}"

    async with ambiguous_factory() as session:
        acquired = await object_write_service._acquire_writer_lease(
            session,
            session_factory=real_database.session_factory,
            identity=reservation.identity,
            owner=owner,
            lease_seconds=30,
        )

    assert acquired == owner
    async with real_database.session_factory() as session:
        persisted = await session.get(DocumentObjectWriteIntent, reservation.identity.intent_id)
    assert persisted is not None
    assert persisted.lease_owner == owner
    assert persisted.lease_expires_at is not None


@pytest.mark.asyncio
async def test_real_cancelled_writer_lease_commit_propagates_after_exact_readback(
    real_database: RealDatabase,
) -> None:
    upload = _upload("cancelled-writer-lease.txt", b"cancelled lease commit")
    async with real_database.session_factory() as session:
        reservation = await reserve_initial_write(
            session,
            current_user=real_database.current_user,
            knowledge_base_id=real_database.knowledge_base_id,
            upload=upload,
            security_level=1,
            owner=None,
            effective_date=None,
            expiry_date=None,
        )
    cancelled_factory = async_sessionmaker(
        real_database.engine,
        expire_on_commit=False,
        class_=CommitAppliedThenCancelledSession,
    )
    owner = f"api-writer:{reservation.identity.intent_id}"

    with pytest.raises(asyncio.CancelledError):
        async with cancelled_factory() as session:
            await object_write_service._acquire_writer_lease(
                session,
                session_factory=real_database.session_factory,
                identity=reservation.identity,
                owner=owner,
                lease_seconds=30,
            )

    async with real_database.session_factory() as session:
        persisted = await session.get(DocumentObjectWriteIntent, reservation.identity.intent_id)
    assert persisted is not None
    assert persisted.lease_owner == owner
    assert persisted.lease_expires_at is not None


@pytest.mark.asyncio
async def test_real_ambiguous_cleanup_boundary_ignores_host_database_clock_skew(
    real_database: RealDatabase,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class SkewedHostDateTime:
        @classmethod
        def now(cls, _timezone: object) -> datetime:
            return datetime(2099, 1, 1, tzinfo=UTC)

    upload = _upload("clock-skew.txt", b"database clock owns cleanup safety")
    async with real_database.session_factory() as session:
        reservation = await reserve_initial_write(
            session,
            current_user=real_database.current_user,
            knowledge_base_id=real_database.knowledge_base_id,
            upload=upload,
            security_level=1,
            owner=None,
            effective_date=None,
            expiry_date=None,
        )
    async with real_database.session_factory.begin() as session:
        await session.execute(
            update(DocumentObjectWriteIntent)
            .where(DocumentObjectWriteIntent.id == reservation.identity.intent_id)
            .values(
                state=ObjectWriteState.OBJECT_VERIFIED,
                object_verified_at=func.clock_timestamp(),
            )
        )
    monkeypatch.setattr(object_write_service, "datetime", SkewedHostDateTime)

    result = await object_write_service.readback_finalized_write(
        session_factory=real_database.session_factory,
        identity=reservation.identity,
    )

    assert result is None
    async with real_database.session_factory() as session:
        cleanup_after, database_now = (
            await session.execute(
                select(
                    DocumentObjectWriteIntent.cleanup_after,
                    func.clock_timestamp(),
                ).where(DocumentObjectWriteIntent.id == reservation.identity.intent_id)
            )
        ).one()
    configured_grace = Settings().object_write_reconciler_grace_seconds
    assert cleanup_after is not None
    remaining = cleanup_after - database_now
    assert configured_grace - 5 <= remaining.total_seconds() <= configured_grace


@pytest.mark.asyncio
async def test_real_orphan_is_retained_before_database_grace_and_cleaned_after_boundary(
    real_database: RealDatabase,
    real_object_storage: RealObjectStorage,
) -> None:
    upload = _upload("orphan.txt", b"reserved object without a document")
    async with real_database.session_factory() as session:
        reservation = await reserve_initial_write(
            session,
            current_user=real_database.current_user,
            knowledge_base_id=real_database.knowledge_base_id,
            upload=upload,
            security_level=1,
            owner=None,
            effective_date=None,
            expiry_date=None,
        )
    await real_object_storage.storage.put_bytes_if_absent(
        key=reservation.identity.object_key,
        content=upload.content,
        content_type=upload.mime_type,
        checksum_sha256=upload.checksum,
    )
    repository = PostgresObjectWriteRepository(real_database.session_factory)

    async with real_database.session_factory() as session:
        cleanup_after, database_now = (
            await session.execute(
                select(DocumentObjectWriteIntent.cleanup_after, func.clock_timestamp()).where(
                    DocumentObjectWriteIntent.id == reservation.identity.intent_id
                )
            )
        ).one()
    assert cleanup_after is not None and cleanup_after > database_now

    async with real_database.session_factory.begin() as session:
        test_boundary = await session.scalar(
            select(func.clock_timestamp() + sa.text("INTERVAL '2 seconds'"))
        )
        assert test_boundary is not None
        await session.execute(
            update(DocumentObjectWriteIntent)
            .where(DocumentObjectWriteIntent.id == reservation.identity.intent_id)
            .values(cleanup_after=test_boundary, next_attempt_at=test_boundary)
        )
    assert await repository.claim_due(owner="before-grace", lease_seconds=30, batch_size=1) == []
    assert (
        await real_object_storage.storage.stat_object(key=reservation.identity.object_key)
        is not None
    )

    await _wait_for_database_clock(
        real_database.session_factory,
        boundary=test_boundary,
    )
    counts = await _reconciler(
        real_database,
        real_object_storage,
        owner="after-grace",
    ).reconcile_once()

    async with real_database.session_factory() as session:
        intent = await session.get(
            DocumentObjectWriteIntent,
            reservation.identity.intent_id,
        )
    assert counts == Counter({ReconcileResult.CLEANED: 1})
    assert intent is not None and intent.state is ObjectWriteState.CLEANED
    assert (
        await real_object_storage.storage.stat_object(key=reservation.identity.object_key) is None
    )


@pytest.mark.asyncio
async def test_real_reconciler_never_deletes_a_referenced_object(
    real_database: RealDatabase,
    real_object_storage: RealObjectStorage,
) -> None:
    uploaded = await _initial_upload(
        real_database,
        real_object_storage,
        filename="referenced.txt",
        content=b"referenced content",
    )
    async with real_database.session_factory() as session:
        intent = await session.scalar(
            select(DocumentObjectWriteIntent).where(
                DocumentObjectWriteIntent.document_id == uploaded.document.id
            )
        )
    assert intent is not None and intent.state is ObjectWriteState.REFERENCED

    counts = await _reconciler(
        real_database,
        real_object_storage,
        owner="referenced-retention",
    ).reconcile_once()

    assert counts == Counter()
    assert await real_object_storage.storage.stat_object(key=intent.object_key) is not None


@pytest.mark.asyncio
async def test_real_repository_owners_claim_disjoint_intents(
    real_database: RealDatabase,
) -> None:
    identities = []
    for index in range(2):
        async with real_database.session_factory() as session:
            reservation = await reserve_initial_write(
                session,
                current_user=real_database.current_user,
                knowledge_base_id=real_database.knowledge_base_id,
                upload=_upload(f"claim-{index}.txt", f"claim {index}".encode()),
                security_level=1,
                owner=None,
                effective_date=None,
                expiry_date=None,
            )
        identities.append(reservation.identity.intent_id)

    authoritative_past = func.clock_timestamp() - sa.text("INTERVAL '1 second'")
    async with real_database.session_factory.begin() as session:
        await session.execute(
            update(DocumentObjectWriteIntent)
            .where(DocumentObjectWriteIntent.id.in_(identities))
            .values(cleanup_after=authoritative_past, next_attempt_at=authoritative_past)
        )
    owner_a, owner_b = await asyncio.gather(
        PostgresObjectWriteRepository(real_database.session_factory).claim_due(
            owner="owner-a",
            lease_seconds=30,
            batch_size=1,
        ),
        PostgresObjectWriteRepository(real_database.session_factory).claim_due(
            owner="owner-b",
            lease_seconds=30,
            batch_size=1,
        ),
    )

    assert len(owner_a) == len(owner_b) == 1
    assert owner_a[0].identity.intent_id != owner_b[0].identity.intent_id
    assert {owner_a[0].identity.intent_id, owner_b[0].identity.intent_id} == set(identities)


@pytest.mark.asyncio
async def test_real_concurrent_version_requests_yield_one_success_and_one_conflict(
    real_database: RealDatabase,
    real_object_storage: RealObjectStorage,
) -> None:
    initial = await _initial_upload(
        real_database,
        real_object_storage,
        filename="concurrent-source.txt",
        content=b"concurrent source",
    )
    async with real_database.session_factory.begin() as session:
        source = await session.get(Document, initial.document.id)
        assert source is not None
        source.status = DocumentStatus.READY

    async def request_version(index: int):
        async with real_database.session_factory() as session:
            return await create_document_version(
                session,
                current_user=real_database.current_user,
                document_id=initial.document.id,
                upload=_upload(f"concurrent-{index}.txt", f"version {index}".encode()),
                object_storage=real_object_storage.storage,
                security_level=1,
                owner=None,
                effective_date=None,
                expiry_date=None,
                session_factory=real_database.session_factory,
            )

    outcomes = await asyncio.gather(
        request_version(1),
        request_version(2),
        return_exceptions=True,
    )

    successes = [outcome for outcome in outcomes if not isinstance(outcome, BaseException)]
    conflicts = [
        outcome for outcome in outcomes if isinstance(outcome, DocumentVersionConflictError)
    ]
    assert len(successes) == 1
    assert len(conflicts) == 1


def _load_migration(module_name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(module_name, MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _quote(connection: Connection, identifier: str) -> str:
    return connection.dialect.identifier_preparer.quote_identifier(identifier)


def _run_revision(
    monkeypatch: pytest.MonkeyPatch,
    connection: Connection,
    migration: ModuleType,
    operation: str,
) -> None:
    context = MigrationContext.configure(connection)
    monkeypatch.setattr(migration, "op", Operations(context))
    with context.begin_transaction():
        getattr(migration, operation)()


@pytest.fixture
def migration_schema(isolated_database_url: str) -> Iterator[tuple[Engine, str]]:
    engine = sa.create_engine(
        make_url(isolated_database_url).set(drivername="postgresql+psycopg"),
        poolclass=NullPool,
    )
    try:
        with engine.connect() as connection:
            connection.exec_driver_sql("SELECT 1")
    except sa.exc.SQLAlchemyError:
        engine.dispose()
        pytest.fail("PostgreSQL is unavailable", pytrace=False)

    schema = f"object_write_integration_{uuid4().hex[:12]}"
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(f"CREATE SCHEMA {_quote(connection, schema)}")
        yield engine, schema
    finally:
        with engine.begin() as connection:
            connection.exec_driver_sql(f"DROP SCHEMA {_quote(connection, schema)} CASCADE")
        engine.dispose()


def test_real_online_migration_cycle_and_unresolved_downgrade_guard(
    monkeypatch: pytest.MonkeyPatch,
    migration_schema: tuple[Engine, str],
) -> None:
    engine, schema = migration_schema
    migration = _load_migration("object_write_integration_migration")

    with engine.connect() as connection:
        connection.exec_driver_sql(f"SET search_path TO {_quote(connection, schema)}, pg_catalog")
        connection.commit()
        _run_revision(monkeypatch, connection, migration, "upgrade")
        assert connection.exec_driver_sql(
            "SELECT to_regclass('document_object_write_intents')"
        ).scalar_one()
        connection.commit()

        _run_revision(monkeypatch, connection, migration, "downgrade")
        assert (
            connection.exec_driver_sql(
                "SELECT to_regclass('document_object_write_intents')"
            ).scalar_one()
            is None
        )
        connection.commit()

        _run_revision(monkeypatch, connection, migration, "upgrade")
        table = f"{_quote(connection, schema)}.document_object_write_intents"
        enum_type = f"{_quote(connection, schema)}.document_object_write_state"
        connection.execute(
            sa.text(
                f"INSERT INTO {table} ("
                "id, document_id, ingestion_job_id, tenant_id, knowledge_base_id, "
                "document_family_id, version, object_key, expected_checksum, file_size_bytes, "
                "mime_type, state, trace_id) VALUES ("
                ":id, :document_id, :ingestion_job_id, :tenant_id, :knowledge_base_id, "
                f":document_family_id, 1, 'unresolved', 'checksum', 1, 'text/plain', "
                f"'reserved'::{enum_type}, 'integration')"
            ),
            {
                name: uuid4()
                for name in (
                    "id",
                    "document_id",
                    "ingestion_job_id",
                    "tenant_id",
                    "knowledge_base_id",
                    "document_family_id",
                )
            },
        )
        connection.commit()

        with pytest.raises(RuntimeError, match="unresolved document object write intents exist"):
            _run_revision(monkeypatch, connection, migration, "downgrade")
        connection.rollback()
        connection.exec_driver_sql(f"SET search_path TO {_quote(connection, schema)}, pg_catalog")
        assert connection.exec_driver_sql(f"SELECT count(*) FROM {table}").scalar_one() == 1


def test_real_downgrade_lock_prevents_reservation_from_slipping_past_guard(
    monkeypatch: pytest.MonkeyPatch,
    migration_schema: tuple[Engine, str],
) -> None:
    engine, schema = migration_schema
    migration = _load_migration("object_write_downgrade_lock_race")
    lock_acquired = threading.Event()
    release_guard = threading.Event()
    insert_started = threading.Event()
    insert_finished = threading.Event()
    downgrade_errors: list[BaseException] = []
    insert_errors: list[BaseException] = []

    with engine.connect() as downgrade_connection:
        downgrade_connection.exec_driver_sql(
            f"SET search_path TO {_quote(downgrade_connection, schema)}, pg_catalog"
        )
        downgrade_connection.commit()
        _run_revision(monkeypatch, downgrade_connection, migration, "upgrade")
        downgrade_connection.commit()

        context = MigrationContext.configure(downgrade_connection)
        operations = Operations(context)

        class BlockingLockBind:
            def execute(self, statement: object, *args: object, **kwargs: object):
                result = downgrade_connection.execute(statement, *args, **kwargs)
                if str(statement).strip().startswith("LOCK TABLE"):
                    lock_acquired.set()
                    if not release_guard.wait(timeout=5):
                        raise TimeoutError("downgrade guard was not released")
                return result

            def scalar(self, statement: object, *args: object, **kwargs: object):
                return downgrade_connection.scalar(statement, *args, **kwargs)

            def __getattr__(self, name: str):
                return getattr(downgrade_connection, name)

        class BlockingOperations:
            def __init__(self) -> None:
                self.bind = BlockingLockBind()

            def get_bind(self) -> BlockingLockBind:
                return self.bind

            def __getattr__(self, name: str):
                return getattr(operations, name)

        monkeypatch.setattr(migration, "op", BlockingOperations())

        def run_downgrade() -> None:
            try:
                with context.begin_transaction():
                    migration.downgrade()
            except BaseException as error:
                downgrade_errors.append(error)

        def insert_reservation() -> None:
            try:
                with engine.begin() as connection:
                    connection.exec_driver_sql(
                        f"SET LOCAL search_path TO {_quote(connection, schema)}, pg_catalog"
                    )
                    insert_started.set()
                    connection.execute(
                        sa.text(
                            "INSERT INTO document_object_write_intents ("
                            "id, document_id, ingestion_job_id, tenant_id, knowledge_base_id, "
                            "document_family_id, version, object_key, expected_checksum, "
                            "file_size_bytes, mime_type, trace_id) VALUES ("
                            ":id, :document_id, :ingestion_job_id, :tenant_id, "
                            ":knowledge_base_id, :document_family_id, 1, 'racing-reservation', "
                            "'checksum', 1, 'text/plain', 'downgrade-race')"
                        ),
                        {
                            name: uuid4()
                            for name in (
                                "id",
                                "document_id",
                                "ingestion_job_id",
                                "tenant_id",
                                "knowledge_base_id",
                                "document_family_id",
                            )
                        },
                    )
            except BaseException as error:
                insert_errors.append(error)
            finally:
                insert_finished.set()

        downgrade_thread = threading.Thread(target=run_downgrade)
        insert_thread = threading.Thread(target=insert_reservation)
        downgrade_thread.start()
        try:
            assert lock_acquired.wait(timeout=5)
            insert_thread.start()
            assert insert_started.wait(timeout=5)
            assert insert_finished.wait(timeout=0.2) is False
        finally:
            release_guard.set()
            downgrade_thread.join(timeout=5)
            insert_thread.join(timeout=5)

        assert downgrade_thread.is_alive() is False
        assert insert_thread.is_alive() is False
        assert downgrade_errors == []
        assert len(insert_errors) == 1
        downgrade_connection.exec_driver_sql(
            f"SET search_path TO {_quote(downgrade_connection, schema)}, pg_catalog"
        )
        downgrade_connection.commit()
        assert (
            downgrade_connection.exec_driver_sql(
                "SELECT to_regclass('document_object_write_intents')"
            ).scalar_one()
            is None
        )
