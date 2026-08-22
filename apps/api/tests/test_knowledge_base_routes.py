"""PostgreSQL-backed tests for tenant-scoped knowledge-base management routes."""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from unittest.mock import ANY
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, func, select
from sqlalchemy.exc import OperationalError

from api.schemas.document import IngestionJobResponse
from clients.ingestion_queue import get_ingestion_queue
from clients.object_storage import ObjectStorageError, StoredObject, get_object_storage_client
from core.config import get_settings
from core.security import create_access_token
from main import app
from modules.document.models import Document, DocumentSourceType, DocumentStatus
from modules.document.object_write import (
    DocumentObjectWriteIntent,
    ObjectWriteState,
)
from modules.document.object_write_service import ObjectWriteUnavailableError
from modules.document.service import (
    DocumentRetryConflictError,
    retry_document_ingestion,
    upload_document,
    validate_upload,
)
from modules.identity.auth_service import AuthContext, CurrentUser
from modules.identity.models import Role, RoleStatus, User, UserRole, UserStatus
from modules.ingestion.models import IngestionJob, IngestionJobStatus, IngestionJobType
from modules.ingestion.outbox import (
    INGESTION_EVENT_VERSION,
    INGESTION_QUEUED_EVENT_TYPE,
    IngestionJobOutbox,
    recovery_trace_id,
    stage_ingestion_outbox,
)
from modules.ingestion.outbox_repository import PostgresOutboxRepository
from modules.ingestion.relay import ClaimedOutbox, IngestionOutboxRelay
from modules.knowledge_base.models import (
    KnowledgeBase,
    KnowledgeBaseMember,
    KnowledgeBaseMemberRole,
    KnowledgeBaseStatus,
)
from modules.tenant.models import Tenant, TenantStatus
from repositories.session import AsyncSessionLocal, dispose_engine


@dataclass(frozen=True, slots=True)
class KnowledgeBaseTestData:
    tenant_id: UUID
    other_tenant_id: UUID
    admin_user_id: UUID
    manager_user_id: UUID
    member_user_id: UUID
    additional_user_id: UUID
    other_tenant_user_id: UUID
    member_knowledge_base_id: UUID
    admin_knowledge_base_id: UUID
    other_tenant_knowledge_base_id: UUID
    ready_document_id: UUID
    other_tenant_document_id: UUID


@pytest_asyncio.fixture
async def knowledge_base_test_data(isolated_database_url: str) -> KnowledgeBaseTestData:
    """Insert isolated tenants and identities into the Docker PostgreSQL database."""
    try:
        async with AsyncSessionLocal() as probe_session:
            await probe_session.execute(select(1))
    except OperationalError:
        pytest.fail("PostgreSQL is unavailable", pytrace=False)

    suffix = uuid4().hex
    tenant = Tenant(
        id=uuid4(), name="KB API Tenant", slug=f"kb-api-{suffix}", status=TenantStatus.ACTIVE
    )
    other_tenant = Tenant(
        id=uuid4(),
        name="Other KB API Tenant",
        slug=f"kb-api-other-{suffix}",
        status=TenantStatus.ACTIVE,
    )
    admin = User(
        id=uuid4(),
        tenant_id=tenant.id,
        email=f"admin-{suffix}@example.test",
        display_name="KB Admin",
        status=UserStatus.ACTIVE,
    )
    manager = User(
        id=uuid4(),
        tenant_id=tenant.id,
        email=f"manager-{suffix}@example.test",
        display_name="KB Manager",
        status=UserStatus.ACTIVE,
    )
    member = User(
        id=uuid4(),
        tenant_id=tenant.id,
        email=f"member-{suffix}@example.test",
        display_name="KB Member",
        status=UserStatus.ACTIVE,
    )
    additional_user = User(
        id=uuid4(),
        tenant_id=tenant.id,
        email=f"additional-{suffix}@example.test",
        display_name="Additional User",
        status=UserStatus.ACTIVE,
    )
    other_tenant_user = User(
        id=uuid4(),
        tenant_id=other_tenant.id,
        email=f"other-{suffix}@example.test",
        display_name="Other Tenant User",
        status=UserStatus.ACTIVE,
    )
    ready_document_id = uuid4()
    other_tenant_document_id = uuid4()

    async with AsyncSessionLocal() as session:
        try:
            session.add_all([tenant, other_tenant])
            await session.flush()
            session.add_all([admin, manager, member, additional_user, other_tenant_user])
            await session.flush()

            admin_role = Role(
                tenant_id=tenant.id,
                code="admin",
                display_name="Administrator",
                status=RoleStatus.ACTIVE,
            )
            manager_role = Role(
                tenant_id=tenant.id,
                code="knowledge_manager",
                display_name="Knowledge Manager",
                status=RoleStatus.ACTIVE,
            )
            session.add_all([admin_role, manager_role])
            await session.flush()
            session.add_all(
                [
                    UserRole(tenant_id=tenant.id, user_id=admin.id, role_id=admin_role.id),
                    UserRole(tenant_id=tenant.id, user_id=manager.id, role_id=manager_role.id),
                ]
            )

            member_knowledge_base = KnowledgeBase(
                tenant_id=tenant.id,
                name="Member-visible knowledge base",
                status=KnowledgeBaseStatus.ACTIVE,
                created_by_user_id=admin.id,
            )
            admin_knowledge_base = KnowledgeBase(
                tenant_id=tenant.id,
                name="Admin-only knowledge base",
                status=KnowledgeBaseStatus.ACTIVE,
                created_by_user_id=admin.id,
            )
            other_tenant_knowledge_base = KnowledgeBase(
                tenant_id=other_tenant.id,
                name="Other tenant knowledge base",
                status=KnowledgeBaseStatus.ACTIVE,
                created_by_user_id=other_tenant_user.id,
            )
            session.add_all(
                [member_knowledge_base, admin_knowledge_base, other_tenant_knowledge_base]
            )
            await session.flush()
            session.add_all(
                [
                    KnowledgeBaseMember(
                        tenant_id=tenant.id,
                        knowledge_base_id=member_knowledge_base.id,
                        user_id=admin.id,
                        member_role=KnowledgeBaseMemberRole.OWNER,
                    ),
                    KnowledgeBaseMember(
                        tenant_id=tenant.id,
                        knowledge_base_id=member_knowledge_base.id,
                        user_id=member.id,
                        member_role=KnowledgeBaseMemberRole.VIEWER,
                    ),
                    KnowledgeBaseMember(
                        tenant_id=tenant.id,
                        knowledge_base_id=admin_knowledge_base.id,
                        user_id=admin.id,
                        member_role=KnowledgeBaseMemberRole.OWNER,
                    ),
                    KnowledgeBaseMember(
                        tenant_id=other_tenant.id,
                        knowledge_base_id=other_tenant_knowledge_base.id,
                        user_id=other_tenant_user.id,
                        member_role=KnowledgeBaseMemberRole.OWNER,
                    ),
                ]
            )
            session.add_all(
                [
                    Document(
                        id=ready_document_id,
                        tenant_id=tenant.id,
                        knowledge_base_id=member_knowledge_base.id,
                        status=DocumentStatus.READY,
                        source_type=DocumentSourceType.UPLOAD,
                        original_filename="visible.txt",
                        object_key=f"test/{suffix}/visible.txt",
                        mime_type="text/plain",
                        file_size_bytes=1,
                        checksum="a" * 64,
                        created_by_user_id=admin.id,
                    ),
                    Document(
                        tenant_id=tenant.id,
                        knowledge_base_id=member_knowledge_base.id,
                        status=DocumentStatus.DELETED,
                        source_type=DocumentSourceType.UPLOAD,
                        original_filename="deleted.txt",
                        object_key=f"test/{suffix}/deleted.txt",
                        mime_type="text/plain",
                        file_size_bytes=1,
                        checksum="b" * 64,
                        created_by_user_id=admin.id,
                        deleted_at=datetime.now(UTC),
                    ),
                    Document(
                        id=other_tenant_document_id,
                        tenant_id=other_tenant.id,
                        knowledge_base_id=other_tenant_knowledge_base.id,
                        status=DocumentStatus.READY,
                        source_type=DocumentSourceType.UPLOAD,
                        original_filename="other-tenant.txt",
                        object_key=f"test/{suffix}/other-tenant.txt",
                        mime_type="text/plain",
                        file_size_bytes=1,
                        checksum="c" * 64,
                        created_by_user_id=other_tenant_user.id,
                    ),
                ]
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise

    data = KnowledgeBaseTestData(
        tenant_id=tenant.id,
        other_tenant_id=other_tenant.id,
        admin_user_id=admin.id,
        manager_user_id=manager.id,
        member_user_id=member.id,
        additional_user_id=additional_user.id,
        other_tenant_user_id=other_tenant_user.id,
        member_knowledge_base_id=member_knowledge_base.id,
        admin_knowledge_base_id=admin_knowledge_base.id,
        other_tenant_knowledge_base_id=other_tenant_knowledge_base.id,
        ready_document_id=ready_document_id,
        other_tenant_document_id=other_tenant_document_id,
    )
    try:
        yield data
    finally:
        try:
            async with AsyncSessionLocal() as session:
                object_keys = list(
                    (
                        await session.scalars(
                            select(Document.object_key).where(
                                Document.tenant_id.in_([data.tenant_id, data.other_tenant_id])
                            )
                        )
                    ).all()
                )
                await session.execute(
                    delete(DocumentObjectWriteIntent).where(
                        DocumentObjectWriteIntent.tenant_id.in_(
                            [data.tenant_id, data.other_tenant_id]
                        )
                    )
                )
                await session.execute(
                    delete(IngestionJobOutbox).where(
                        IngestionJobOutbox.tenant_id.in_([data.tenant_id, data.other_tenant_id])
                    )
                )
                await session.execute(
                    delete(IngestionJob).where(
                        IngestionJob.tenant_id.in_([data.tenant_id, data.other_tenant_id])
                    )
                )
                await session.execute(
                    delete(Document).where(
                        Document.tenant_id.in_([data.tenant_id, data.other_tenant_id])
                    )
                )
                await session.execute(
                    delete(KnowledgeBaseMember).where(
                        KnowledgeBaseMember.tenant_id.in_([data.tenant_id, data.other_tenant_id])
                    )
                )
                await session.execute(
                    delete(KnowledgeBase).where(
                        KnowledgeBase.tenant_id.in_([data.tenant_id, data.other_tenant_id])
                    )
                )
                await session.execute(delete(UserRole).where(UserRole.tenant_id == data.tenant_id))
                await session.execute(delete(Role).where(Role.tenant_id == data.tenant_id))
                await session.execute(
                    delete(User).where(User.tenant_id.in_([data.tenant_id, data.other_tenant_id]))
                )
                await session.execute(
                    delete(Tenant).where(Tenant.id.in_([data.tenant_id, data.other_tenant_id]))
                )
                await session.commit()
            storage = get_object_storage_client()
            for object_key in object_keys:
                try:
                    await storage.delete_object(key=object_key)
                except ObjectStorageError:
                    pass
        finally:
            await dispose_engine()


@pytest_asyncio.fixture
async def knowledge_base_client() -> AsyncClient:
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        yield client


@pytest_asyncio.fixture(autouse=True)
async def clear_ingestion_stream(isolated_infrastructure: None) -> None:
    """Prevent Stream assertions from observing queue events from other test cases."""
    queue = get_ingestion_queue()
    assert queue.stream_name.startswith("knowledgeos:test:")
    assert queue.stream_name != "knowledgeos:ingestion:v1"
    try:
        await queue._redis.delete(queue.stream_name)  # noqa: SLF001
        yield
        await queue._redis.delete(queue.stream_name)  # noqa: SLF001
    finally:
        await queue.close()


def _authenticate(client: AsyncClient, *, user_id: UUID, tenant_id: UUID) -> None:
    settings = get_settings()
    client.cookies.set(
        settings.auth_cookie_name,
        create_access_token(user_id=user_id, tenant_id=tenant_id, settings=settings),
    )


async def _ingestion_events() -> list[tuple[str, dict[str, str]]]:
    queue = get_ingestion_queue()
    try:
        return await queue._redis.xrange(queue.stream_name)  # noqa: SLF001
    finally:
        await queue.close()


class _BlockingObjectStorage:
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
            etag="blocking-test-etag",
            checksum_sha256=checksum_sha256,
        )

    async def delete_object(self, *, key: str) -> None:
        self.delete_calls.append(key)


class _TrackingObjectStorage:
    def __init__(self, wrapped: object) -> None:
        self.wrapped = wrapped
        self.delete_calls: list[str] = []

    async def put_bytes_if_absent(self, **kwargs: object) -> StoredObject:
        return await self.wrapped.put_bytes_if_absent(**kwargs)  # type: ignore[attr-defined]

    async def stat_object(self, *, key: str) -> StoredObject | None:
        return await self.wrapped.stat_object(key=key)  # type: ignore[attr-defined]

    async def delete_object(self, *, key: str) -> None:
        self.delete_calls.append(key)


def _assert_queued_event(
    event: dict[str, str],
    *,
    job_id: str,
    tenant_id: UUID,
    document_id: str,
    job_type: str,
    security_level: int,
) -> None:
    assert set(event) == {
        "event_version",
        "event_type",
        "job_id",
        "tenant_id",
        "document_id",
        "job_type",
        "security_level",
        "occurred_at",
        "trace_id",
    }
    assert event["event_version"] == INGESTION_EVENT_VERSION
    assert event["event_type"] == INGESTION_QUEUED_EVENT_TYPE
    assert event["job_id"] == job_id
    assert event["tenant_id"] == str(tenant_id)
    assert event["document_id"] == document_id
    assert event["job_type"] == job_type
    assert event["security_level"] == str(security_level)
    assert event["occurred_at"].endswith("Z")
    assert event["trace_id"]


@pytest.mark.asyncio
async def test_knowledge_base_routes_require_authentication(
    knowledge_base_client: AsyncClient,
) -> None:
    response = await knowledge_base_client.get("/api/v1/knowledge-bases")

    assert response.status_code == 401
    assert response.json() == {"detail": "Authentication required"}


@pytest.mark.asyncio
async def test_list_enforces_membership_tenant_boundary_and_document_soft_delete(
    knowledge_base_client: AsyncClient, knowledge_base_test_data: KnowledgeBaseTestData
) -> None:
    _authenticate(
        knowledge_base_client,
        user_id=knowledge_base_test_data.member_user_id,
        tenant_id=knowledge_base_test_data.tenant_id,
    )

    response = await knowledge_base_client.get("/api/v1/knowledge-bases")
    visible_members_response = await knowledge_base_client.get(
        f"/api/v1/knowledge-bases/{knowledge_base_test_data.member_knowledge_base_id}/members"
    )
    hidden_members_response = await knowledge_base_client.get(
        f"/api/v1/knowledge-bases/{knowledge_base_test_data.other_tenant_knowledge_base_id}/members"
    )

    assert response.status_code == 200
    assert response.json()["items"] == [
        {
            "id": str(knowledge_base_test_data.member_knowledge_base_id),
            "name": "Member-visible knowledge base",
            "description": None,
            "status": "active",
            "member_role": "viewer",
            "document_count": 1,
            "member_count": 2,
            "created_at": ANY,
            "updated_at": ANY,
        }
    ]
    assert visible_members_response.status_code == 200
    assert {item["user_id"] for item in visible_members_response.json()["items"]} == {
        str(knowledge_base_test_data.admin_user_id),
        str(knowledge_base_test_data.member_user_id),
    }
    assert hidden_members_response.status_code == 404
    assert hidden_members_response.json() == {"detail": "Knowledge base not found"}


@pytest.mark.asyncio
async def test_manager_creation_is_atomic_and_duplicate_name_is_rejected(
    knowledge_base_client: AsyncClient, knowledge_base_test_data: KnowledgeBaseTestData
) -> None:
    _authenticate(
        knowledge_base_client,
        user_id=knowledge_base_test_data.manager_user_id,
        tenant_id=knowledge_base_test_data.tenant_id,
    )

    list_response = await knowledge_base_client.get("/api/v1/knowledge-bases")
    response = await knowledge_base_client.post(
        "/api/v1/knowledge-bases",
        json={"name": "  Team Knowledge  ", "description": "Shared information"},
    )
    duplicate_response = await knowledge_base_client.post(
        "/api/v1/knowledge-bases",
        json={"name": "Team Knowledge", "description": None},
    )

    assert response.status_code == 201
    assert {item["id"] for item in list_response.json()["items"]} == {
        str(knowledge_base_test_data.member_knowledge_base_id),
        str(knowledge_base_test_data.admin_knowledge_base_id),
    }
    payload = response.json()
    assert payload["name"] == "Team Knowledge"
    assert payload["member_role"] == "owner"
    assert payload["document_count"] == 0
    assert payload["member_count"] == 1
    assert duplicate_response.status_code == 409

    async with AsyncSessionLocal() as session:
        owner_count = await session.scalar(
            select(KnowledgeBaseMember.id).where(
                KnowledgeBaseMember.tenant_id == knowledge_base_test_data.tenant_id,
                KnowledgeBaseMember.knowledge_base_id == UUID(payload["id"]),
                KnowledgeBaseMember.user_id == knowledge_base_test_data.manager_user_id,
                KnowledgeBaseMember.member_role == KnowledgeBaseMemberRole.OWNER,
            )
        )
    assert owner_count is not None


@pytest.mark.asyncio
async def test_admin_listing_and_member_management_exceptions(
    knowledge_base_client: AsyncClient, knowledge_base_test_data: KnowledgeBaseTestData
) -> None:
    _authenticate(
        knowledge_base_client,
        user_id=knowledge_base_test_data.admin_user_id,
        tenant_id=knowledge_base_test_data.tenant_id,
    )

    list_response = await knowledge_base_client.get("/api/v1/knowledge-bases")
    add_response = await knowledge_base_client.post(
        f"/api/v1/knowledge-bases/{knowledge_base_test_data.admin_knowledge_base_id}/members",
        json={
            "user_id": str(knowledge_base_test_data.additional_user_id),
            "member_role": "editor",
        },
    )
    duplicate_response = await knowledge_base_client.post(
        f"/api/v1/knowledge-bases/{knowledge_base_test_data.admin_knowledge_base_id}/members",
        json={
            "user_id": str(knowledge_base_test_data.additional_user_id),
            "member_role": "editor",
        },
    )
    other_tenant_user_response = await knowledge_base_client.post(
        f"/api/v1/knowledge-bases/{knowledge_base_test_data.admin_knowledge_base_id}/members",
        json={
            "user_id": str(knowledge_base_test_data.other_tenant_user_id),
            "member_role": "viewer",
        },
    )

    assert list_response.status_code == 200
    assert {item["id"] for item in list_response.json()["items"]} == {
        str(knowledge_base_test_data.member_knowledge_base_id),
        str(knowledge_base_test_data.admin_knowledge_base_id),
    }
    assert add_response.status_code == 201
    assert add_response.json()["member_role"] == "editor"
    assert duplicate_response.status_code == 409
    assert other_tenant_user_response.status_code == 404


@pytest.mark.asyncio
async def test_delete_empty_knowledge_base_removes_it_from_the_list(
    knowledge_base_client: AsyncClient, knowledge_base_test_data: KnowledgeBaseTestData
) -> None:
    _authenticate(
        knowledge_base_client,
        user_id=knowledge_base_test_data.admin_user_id,
        tenant_id=knowledge_base_test_data.tenant_id,
    )

    response = await knowledge_base_client.delete(
        f"/api/v1/knowledge-bases/{knowledge_base_test_data.admin_knowledge_base_id}"
    )
    list_response = await knowledge_base_client.get("/api/v1/knowledge-bases")

    assert response.status_code == 204
    assert {item["id"] for item in list_response.json()["items"]} == {
        str(knowledge_base_test_data.member_knowledge_base_id)
    }


@pytest.mark.asyncio
async def test_delete_knowledge_base_with_documents_conflicts(
    knowledge_base_client: AsyncClient, knowledge_base_test_data: KnowledgeBaseTestData
) -> None:
    _authenticate(
        knowledge_base_client,
        user_id=knowledge_base_test_data.admin_user_id,
        tenant_id=knowledge_base_test_data.tenant_id,
    )

    response = await knowledge_base_client.delete(
        f"/api/v1/knowledge-bases/{knowledge_base_test_data.member_knowledge_base_id}"
    )

    assert response.status_code == 409


@pytest.mark.asyncio
async def test_delete_knowledge_base_authorization_boundaries(
    knowledge_base_client: AsyncClient, knowledge_base_test_data: KnowledgeBaseTestData
) -> None:
    _authenticate(
        knowledge_base_client,
        user_id=knowledge_base_test_data.member_user_id,
        tenant_id=knowledge_base_test_data.tenant_id,
    )
    viewer_response = await knowledge_base_client.delete(
        f"/api/v1/knowledge-bases/{knowledge_base_test_data.member_knowledge_base_id}"
    )
    hidden_response = await knowledge_base_client.delete(
        f"/api/v1/knowledge-bases/{knowledge_base_test_data.admin_knowledge_base_id}"
    )

    _authenticate(
        knowledge_base_client,
        user_id=knowledge_base_test_data.admin_user_id,
        tenant_id=knowledge_base_test_data.tenant_id,
    )
    cross_tenant_response = await knowledge_base_client.delete(
        f"/api/v1/knowledge-bases/{knowledge_base_test_data.other_tenant_knowledge_base_id}"
    )

    assert viewer_response.status_code == 403
    assert hidden_response.status_code == 404
    assert cross_tenant_response.status_code == 404


@pytest.mark.asyncio
async def test_delete_knowledge_base_allows_non_manager_owner(
    knowledge_base_client: AsyncClient, knowledge_base_test_data: KnowledgeBaseTestData
) -> None:
    async with AsyncSessionLocal() as session:
        session.add(
            KnowledgeBaseMember(
                tenant_id=knowledge_base_test_data.tenant_id,
                knowledge_base_id=knowledge_base_test_data.admin_knowledge_base_id,
                user_id=knowledge_base_test_data.additional_user_id,
                member_role=KnowledgeBaseMemberRole.OWNER,
            )
        )
        await session.commit()

    _authenticate(
        knowledge_base_client,
        user_id=knowledge_base_test_data.additional_user_id,
        tenant_id=knowledge_base_test_data.tenant_id,
    )
    response = await knowledge_base_client.delete(
        f"/api/v1/knowledge-bases/{knowledge_base_test_data.admin_knowledge_base_id}"
    )

    assert response.status_code == 204


@pytest.mark.asyncio
async def test_document_listing_hides_soft_deleted_documents(
    knowledge_base_client: AsyncClient, knowledge_base_test_data: KnowledgeBaseTestData
) -> None:
    _authenticate(
        knowledge_base_client,
        user_id=knowledge_base_test_data.admin_user_id,
        tenant_id=knowledge_base_test_data.tenant_id,
    )

    response = await knowledge_base_client.get(
        f"/api/v1/knowledge-bases/{knowledge_base_test_data.member_knowledge_base_id}/documents"
    )

    assert response.status_code == 200
    assert [item["id"] for item in response.json()["items"]] == [
        str(knowledge_base_test_data.ready_document_id)
    ]


@pytest.mark.asyncio
async def test_upload_releases_database_locks_before_object_put(
    knowledge_base_client: AsyncClient, knowledge_base_test_data: KnowledgeBaseTestData
) -> None:
    """A blocked object PUT must not retain the knowledge-base reservation lock."""
    _authenticate(
        knowledge_base_client,
        user_id=knowledge_base_test_data.admin_user_id,
        tenant_id=knowledge_base_test_data.tenant_id,
    )
    storage = _BlockingObjectStorage()
    app.dependency_overrides[get_object_storage_client] = lambda: storage
    upload_task = asyncio.create_task(
        knowledge_base_client.post(
            f"/api/v1/knowledge-bases/{knowledge_base_test_data.admin_knowledge_base_id}/documents",
            files={"file": ("locks.txt", b"release locks", "text/plain")},
        )
    )
    try:
        await asyncio.wait_for(storage.put_started.wait(), timeout=5)
        async with AsyncSessionLocal() as lock_session:
            locked = await lock_session.scalar(
                select(KnowledgeBase)
                .where(KnowledgeBase.id == knowledge_base_test_data.admin_knowledge_base_id)
                .with_for_update(nowait=True)
            )
            assert locked is not None
            reserved_intent = await lock_session.scalar(
                select(DocumentObjectWriteIntent).where(
                    DocumentObjectWriteIntent.knowledge_base_id
                    == knowledge_base_test_data.admin_knowledge_base_id,
                    DocumentObjectWriteIntent.state == ObjectWriteState.RESERVED,
                )
            )
            database_now = await lock_session.scalar(select(func.clock_timestamp()))
            assert reserved_intent is not None
            assert database_now is not None
            assert reserved_intent.cleanup_after is not None
            assert reserved_intent.cleanup_after == reserved_intent.next_attempt_at
            remaining_grace = reserved_intent.cleanup_after - database_now
            configured_grace = timedelta(
                seconds=get_settings().object_write_reconciler_grace_seconds
            )
            assert configured_grace - timedelta(seconds=30) <= remaining_grace <= configured_grace
            await lock_session.rollback()
    finally:
        storage.release_put.set()
        app.dependency_overrides.pop(get_object_storage_client, None)

    response = await upload_task
    assert response.status_code == 201
    assert storage.delete_calls == []


@pytest.mark.asyncio
async def test_version_upload_releases_family_lock_before_object_put(
    knowledge_base_client: AsyncClient, knowledge_base_test_data: KnowledgeBaseTestData
) -> None:
    """A blocked replacement PUT must not retain the source-document family lock."""
    _authenticate(
        knowledge_base_client,
        user_id=knowledge_base_test_data.admin_user_id,
        tenant_id=knowledge_base_test_data.tenant_id,
    )
    storage = _BlockingObjectStorage()
    app.dependency_overrides[get_object_storage_client] = lambda: storage
    upload_task = asyncio.create_task(
        knowledge_base_client.post(
            f"/api/v1/documents/{knowledge_base_test_data.ready_document_id}/versions",
            files={"file": ("locks-v2.txt", b"release family lock", "text/plain")},
        )
    )
    try:
        await asyncio.wait_for(storage.put_started.wait(), timeout=5)
        async with AsyncSessionLocal() as lock_session:
            locked = await lock_session.scalar(
                select(Document)
                .where(Document.id == knowledge_base_test_data.ready_document_id)
                .with_for_update(nowait=True)
            )
            assert locked is not None
            reserved_intent = await lock_session.scalar(
                select(DocumentObjectWriteIntent).where(
                    DocumentObjectWriteIntent.source_document_id
                    == knowledge_base_test_data.ready_document_id,
                    DocumentObjectWriteIntent.state == ObjectWriteState.RESERVED,
                )
            )
            database_now = await lock_session.scalar(select(func.clock_timestamp()))
            assert reserved_intent is not None
            assert database_now is not None
            assert reserved_intent.cleanup_after is not None
            assert reserved_intent.cleanup_after == reserved_intent.next_attempt_at
            remaining_grace = reserved_intent.cleanup_after - database_now
            configured_grace = timedelta(
                seconds=get_settings().object_write_reconciler_grace_seconds
            )
            assert configured_grace - timedelta(seconds=30) <= remaining_grace <= configured_grace
            await lock_session.rollback()
        delete_response = await knowledge_base_client.delete(
            f"/api/v1/documents/{knowledge_base_test_data.ready_document_id}"
        )
    finally:
        storage.release_put.set()
        app.dependency_overrides.pop(get_object_storage_client, None)

    response = await upload_task
    assert response.status_code == 201
    assert delete_response.status_code == 409
    assert storage.delete_calls == []


@pytest.mark.parametrize(
    ("revocation", "expected_status", "expected_detail"),
    [
        ("disable_user", 401, "Authentication required"),
        ("downgrade_membership", 403, "Insufficient role"),
        ("remove_membership", 404, "Knowledge base not found"),
    ],
)
@pytest.mark.asyncio
async def test_upload_rechecks_live_uploader_authority_after_object_put(
    knowledge_base_client: AsyncClient,
    knowledge_base_test_data: KnowledgeBaseTestData,
    revocation: str,
    expected_status: int,
    expected_detail: str,
) -> None:
    _authenticate(
        knowledge_base_client,
        user_id=knowledge_base_test_data.admin_user_id,
        tenant_id=knowledge_base_test_data.tenant_id,
    )
    storage = _BlockingObjectStorage()
    app.dependency_overrides[get_object_storage_client] = lambda: storage
    filename = f"revoked-{revocation}.txt"
    upload_task = asyncio.create_task(
        knowledge_base_client.post(
            f"/api/v1/knowledge-bases/{knowledge_base_test_data.admin_knowledge_base_id}/documents",
            files={"file": (filename, b"authorization changed", "text/plain")},
        )
    )
    try:
        await asyncio.wait_for(storage.put_started.wait(), timeout=5)
        async with AsyncSessionLocal.begin() as session:
            if revocation == "disable_user":
                user = await session.get(User, knowledge_base_test_data.admin_user_id)
                assert user is not None
                user.status = UserStatus.DISABLED
            else:
                await session.execute(
                    delete(UserRole).where(
                        UserRole.tenant_id == knowledge_base_test_data.tenant_id,
                        UserRole.user_id == knowledge_base_test_data.admin_user_id,
                    )
                )
                membership = await session.scalar(
                    select(KnowledgeBaseMember).where(
                        KnowledgeBaseMember.tenant_id == knowledge_base_test_data.tenant_id,
                        KnowledgeBaseMember.knowledge_base_id
                        == knowledge_base_test_data.admin_knowledge_base_id,
                        KnowledgeBaseMember.user_id == knowledge_base_test_data.admin_user_id,
                    )
                )
                assert membership is not None
                if revocation == "downgrade_membership":
                    membership.member_role = KnowledgeBaseMemberRole.VIEWER
                else:
                    await session.delete(membership)
    finally:
        storage.release_put.set()
        app.dependency_overrides.pop(get_object_storage_client, None)

    response = await upload_task

    assert response.status_code == expected_status
    assert response.json() == {"detail": expected_detail}
    assert storage.delete_calls == []
    async with AsyncSessionLocal() as session:
        intent = await session.scalar(
            select(DocumentObjectWriteIntent).where(
                DocumentObjectWriteIntent.tenant_id == knowledge_base_test_data.tenant_id,
                DocumentObjectWriteIntent.knowledge_base_id
                == knowledge_base_test_data.admin_knowledge_base_id,
                DocumentObjectWriteIntent.state == ObjectWriteState.CLEANUP_PENDING,
            )
        )
        document = await session.scalar(
            select(Document).where(
                Document.tenant_id == knowledge_base_test_data.tenant_id,
                Document.original_filename == filename,
            )
        )
    assert intent is not None and intent.cleanup_after is not None
    assert document is None


@pytest.mark.asyncio
async def test_document_upload_persists_minio_object_document_and_ingestion_job(
    knowledge_base_client: AsyncClient, knowledge_base_test_data: KnowledgeBaseTestData
) -> None:
    _authenticate(
        knowledge_base_client,
        user_id=knowledge_base_test_data.admin_user_id,
        tenant_id=knowledge_base_test_data.tenant_id,
    )
    content = b"KnowledgeOS uploaded markdown content"

    response = await knowledge_base_client.post(
        f"/api/v1/knowledge-bases/{knowledge_base_test_data.admin_knowledge_base_id}/documents",
        files={"file": ("handbook.md", content, "text/markdown")},
    )

    assert response.status_code == 201
    payload = response.json()
    assert set(payload) == {"document", "ingestion_job"}
    assert "checksum" not in payload["document"]
    assert payload["document"] == {
        "id": payload["document"]["id"],
        "knowledge_base_id": str(knowledge_base_test_data.admin_knowledge_base_id),
        "document_family_id": payload["document"]["document_family_id"],
        "original_filename": "handbook.md",
        "mime_type": "text/markdown",
        "file_size_bytes": len(content),
        "status": "uploaded",
        "source_type": "upload",
        "version": 1,
        "is_current": True,
        "owner": None,
        "effective_date": None,
        "expiry_date": None,
        "created_at": ANY,
        "updated_at": ANY,
        "failure_reason": None,
    }
    assert payload["ingestion_job"] == {
        "id": payload["ingestion_job"]["id"],
        "document_id": payload["document"]["id"],
        "job_type": "ingest",
        "status": "queued",
        "current_stage": "uploaded",
        "progress": 0,
        "retry_count": 0,
        "max_retries": 3,
        "error_code": None,
        "error_message": None,
        "created_at": ANY,
        "started_at": None,
        "completed_at": None,
    }
    openapi = (await knowledge_base_client.get("/openapi.json")).json()
    for schema_name in ("IngestionJobResponse", "LatestIngestionJobResponse"):
        properties = openapi["components"]["schemas"][schema_name]["properties"]
        assert "current_stage" in properties
        assert "stage" not in properties
    latest_job_properties = openapi["components"]["schemas"]["LatestIngestionJobResponse"][
        "properties"
    ]
    assert {"id", "document_id", "job_type", "status", "current_stage"} <= set(
        latest_job_properties
    )

    async with AsyncSessionLocal() as session:
        document = await session.get(Document, UUID(payload["document"]["id"]))
        job = await session.get(IngestionJob, UUID(payload["ingestion_job"]["id"]))
        persisted_intent = await session.scalar(
            select(DocumentObjectWriteIntent).where(
                DocumentObjectWriteIntent.document_id == UUID(payload["document"]["id"])
            )
        )
    assert document is not None
    assert document.checksum == hashlib.sha256(content).hexdigest()
    assert job is not None
    assert job.status is IngestionJobStatus.QUEUED
    assert persisted_intent is not None
    assert persisted_intent.state is ObjectWriteState.REFERENCED
    assert persisted_intent.document_id == document.id
    assert persisted_intent.ingestion_job_id == job.id
    assert await get_object_storage_client().object_exists(key=document.object_key)
    async with AsyncSessionLocal() as session:
        outbox = await session.get(IngestionJobOutbox, UUID(payload["ingestion_job"]["id"]))
    assert outbox is not None
    _assert_queued_event(
        outbox.payload,
        job_id=payload["ingestion_job"]["id"],
        tenant_id=knowledge_base_test_data.tenant_id,
        document_id=payload["document"]["id"],
        job_type="ingest",
        security_level=1,
    )
    assert content.decode() not in outbox.payload.values()
    assert "knowledgeos-dev-password" not in outbox.payload.values()
    assert "knowledgeos_access_token" not in outbox.payload.values()
    assert await _ingestion_events() == []


@pytest.mark.asyncio
async def test_document_version_upload_preserves_current_source_until_worker_activation(
    knowledge_base_client: AsyncClient, knowledge_base_test_data: KnowledgeBaseTestData
) -> None:
    _authenticate(
        knowledge_base_client,
        user_id=knowledge_base_test_data.admin_user_id,
        tenant_id=knowledge_base_test_data.tenant_id,
    )
    initial_response = await knowledge_base_client.post(
        f"/api/v1/knowledge-bases/{knowledge_base_test_data.admin_knowledge_base_id}/documents",
        files={"file": ("handbook.md", b"# v1", "text/markdown")},
    )
    assert initial_response.status_code == 201
    initial_id = UUID(initial_response.json()["document"]["id"])
    async with AsyncSessionLocal() as session:
        initial = await session.get(Document, initial_id)
        assert initial is not None
        initial.status = DocumentStatus.READY
        await session.commit()

    version_response = await knowledge_base_client.post(
        f"/api/v1/documents/{initial_id}/versions",
        files={"file": ("handbook.md", b"# v2", "text/markdown")},
    )
    repeated_response = await knowledge_base_client.post(
        f"/api/v1/documents/{initial_id}/versions",
        files={"file": ("handbook.md", b"# v3", "text/markdown")},
    )

    assert version_response.status_code == 201
    assert repeated_response.status_code == 409
    replacement_payload = version_response.json()
    assert set(replacement_payload) == {"document", "ingestion_job"}
    assert set(replacement_payload["document"]) == {
        "id",
        "knowledge_base_id",
        "document_family_id",
        "original_filename",
        "mime_type",
        "file_size_bytes",
        "status",
        "source_type",
        "version",
        "is_current",
        "owner",
        "effective_date",
        "expiry_date",
        "created_at",
        "updated_at",
        "failure_reason",
    }
    assert set(replacement_payload["ingestion_job"]) == {
        "id",
        "document_id",
        "job_type",
        "status",
        "current_stage",
        "progress",
        "retry_count",
        "max_retries",
        "error_code",
        "error_message",
        "created_at",
        "started_at",
        "completed_at",
    }
    assert replacement_payload["document"]["version"] == 2
    assert replacement_payload["document"]["is_current"] is False
    assert (
        replacement_payload["document"]["document_family_id"]
        == initial_response.json()["document"]["document_family_id"]
    )
    assert replacement_payload["ingestion_job"]["job_type"] == "ingest"

    async with AsyncSessionLocal() as session:
        original = await session.get(Document, initial_id)
        replacement = await session.get(Document, UUID(replacement_payload["document"]["id"]))
        persisted_intent = await session.scalar(
            select(DocumentObjectWriteIntent).where(
                DocumentObjectWriteIntent.document_id == UUID(replacement_payload["document"]["id"])
            )
        )
    assert (
        original is not None
        and original.is_current is True
        and original.status is DocumentStatus.READY
    )
    assert replacement is not None and replacement.is_current is False
    assert persisted_intent is not None
    assert persisted_intent.state is ObjectWriteState.REFERENCED
    assert persisted_intent.document_id == replacement.id
    assert persisted_intent.ingestion_job_id == UUID(replacement_payload["ingestion_job"]["id"])

    async with AsyncSessionLocal() as session:
        version_outbox = await session.get(
            IngestionJobOutbox, UUID(replacement_payload["ingestion_job"]["id"])
        )
    assert version_outbox is not None
    _assert_queued_event(
        version_outbox.payload,
        job_id=replacement_payload["ingestion_job"]["id"],
        tenant_id=knowledge_base_test_data.tenant_id,
        document_id=replacement_payload["document"]["id"],
        job_type="ingest",
        security_level=1,
    )


@pytest.mark.asyncio
async def test_concurrent_version_reservations_allow_one_write_and_one_conflict(
    knowledge_base_client: AsyncClient, knowledge_base_test_data: KnowledgeBaseTestData
) -> None:
    _authenticate(
        knowledge_base_client,
        user_id=knowledge_base_test_data.admin_user_id,
        tenant_id=knowledge_base_test_data.tenant_id,
    )
    endpoint = f"/api/v1/documents/{knowledge_base_test_data.ready_document_id}/versions"

    first_response, second_response = await asyncio.gather(
        knowledge_base_client.post(
            endpoint, files={"file": ("candidate-a.txt", b"candidate a", "text/plain")}
        ),
        knowledge_base_client.post(
            endpoint, files={"file": ("candidate-b.txt", b"candidate b", "text/plain")}
        ),
    )

    assert sorted([first_response.status_code, second_response.status_code]) == [201, 409]
    winner = first_response if first_response.status_code == 201 else second_response
    payload = winner.json()
    assert set(payload) == {"document", "ingestion_job"}
    async with AsyncSessionLocal() as session:
        persisted_intent = await session.scalar(
            select(DocumentObjectWriteIntent).where(
                DocumentObjectWriteIntent.document_id == UUID(payload["document"]["id"])
            )
        )
    assert persisted_intent is not None
    assert persisted_intent.state is ObjectWriteState.REFERENCED


@pytest.mark.asyncio
async def test_document_upload_validation_and_access_boundaries(
    knowledge_base_client: AsyncClient,
    knowledge_base_test_data: KnowledgeBaseTestData,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    endpoint = (
        f"/api/v1/knowledge-bases/{knowledge_base_test_data.member_knowledge_base_id}/documents"
    )
    unauthenticated_response = await knowledge_base_client.post(
        endpoint,
        files={"file": ("notes.txt", b"notes", "text/plain")},
    )
    _authenticate(
        knowledge_base_client,
        user_id=knowledge_base_test_data.member_user_id,
        tenant_id=knowledge_base_test_data.tenant_id,
    )
    viewer_response = await knowledge_base_client.post(
        endpoint,
        files={"file": ("notes.txt", b"notes", "text/plain")},
    )
    hidden_response = await knowledge_base_client.post(
        f"/api/v1/knowledge-bases/{knowledge_base_test_data.other_tenant_knowledge_base_id}/documents",
        files={"file": ("notes.txt", b"notes", "text/plain")},
    )
    hidden_list_response = await knowledge_base_client.get(
        f"/api/v1/knowledge-bases/{knowledge_base_test_data.other_tenant_knowledge_base_id}/documents"
    )
    unsupported_response = await knowledge_base_client.post(
        endpoint,
        files={"file": ("notes.exe", b"notes", "application/octet-stream")},
    )
    empty_response = await knowledge_base_client.post(
        endpoint,
        files={"file": ("empty.txt", b"", "text/plain")},
    )
    monkeypatch.setenv("DOCUMENT_UPLOAD_MAX_BYTES", "4")
    get_settings.cache_clear()
    oversized_response = await knowledge_base_client.post(
        endpoint,
        files={"file": ("large.txt", b"12345", "text/plain")},
    )
    get_settings.cache_clear()

    assert unauthenticated_response.status_code == 401
    assert viewer_response.status_code == 403
    assert hidden_response.status_code == 404
    assert hidden_list_response.status_code == 404
    assert unsupported_response.status_code == 422
    assert empty_response.status_code == 422
    assert oversized_response.status_code == 422


@pytest.mark.asyncio
async def test_document_delete_is_authorized_soft_idempotent_and_queued(
    knowledge_base_client: AsyncClient, knowledge_base_test_data: KnowledgeBaseTestData
) -> None:
    ready_document_id = knowledge_base_test_data.ready_document_id
    _authenticate(
        knowledge_base_client,
        user_id=knowledge_base_test_data.member_user_id,
        tenant_id=knowledge_base_test_data.tenant_id,
    )
    forbidden_response = await knowledge_base_client.delete(
        f"/api/v1/documents/{ready_document_id}"
    )

    _authenticate(
        knowledge_base_client,
        user_id=knowledge_base_test_data.admin_user_id,
        tenant_id=knowledge_base_test_data.tenant_id,
    )
    cross_tenant_response = await knowledge_base_client.delete(
        f"/api/v1/documents/{knowledge_base_test_data.other_tenant_document_id}"
    )

    processing_document_id = uuid4()
    failed_document_id = uuid4()
    async with AsyncSessionLocal() as session:
        session.add_all(
            [
                Document(
                    id=processing_document_id,
                    tenant_id=knowledge_base_test_data.tenant_id,
                    knowledge_base_id=knowledge_base_test_data.member_knowledge_base_id,
                    status=DocumentStatus.PROCESSING,
                    source_type=DocumentSourceType.UPLOAD,
                    original_filename="processing.txt",
                    object_key="test/processing.txt",
                    mime_type="text/plain",
                    file_size_bytes=1,
                    checksum="d" * 64,
                    created_by_user_id=knowledge_base_test_data.admin_user_id,
                ),
                Document(
                    id=failed_document_id,
                    tenant_id=knowledge_base_test_data.tenant_id,
                    knowledge_base_id=knowledge_base_test_data.member_knowledge_base_id,
                    status=DocumentStatus.FAILED,
                    source_type=DocumentSourceType.UPLOAD,
                    original_filename="failed.txt",
                    object_key="test/failed.txt",
                    mime_type="text/plain",
                    file_size_bytes=1,
                    checksum="e" * 64,
                    created_by_user_id=knowledge_base_test_data.admin_user_id,
                    failure_reason="parser failed",
                ),
            ]
        )
        await session.commit()

    processing_response = await knowledge_base_client.delete(
        f"/api/v1/documents/{processing_document_id}"
    )
    first_delete_response = await knowledge_base_client.delete(
        f"/api/v1/documents/{ready_document_id}"
    )
    repeated_delete_response = await knowledge_base_client.delete(
        f"/api/v1/documents/{ready_document_id}"
    )
    failed_delete_response = await knowledge_base_client.delete(
        f"/api/v1/documents/{failed_document_id}"
    )

    assert forbidden_response.status_code == 403
    assert cross_tenant_response.status_code == 404
    assert processing_response.status_code == 409
    assert first_delete_response.status_code == 202
    assert failed_delete_response.status_code == 202
    payload = first_delete_response.json()
    assert payload["document"]["id"] == str(ready_document_id)
    assert payload["document"]["status"] == "deleted"
    assert payload["ingestion_job"] == {
        "id": payload["ingestion_job"]["id"],
        "document_id": str(ready_document_id),
        "job_type": "delete",
        "status": "queued",
        "current_stage": "queued",
        "progress": 0,
        "retry_count": 0,
        "max_retries": 3,
        "error_code": None,
        "error_message": None,
        "created_at": ANY,
        "started_at": None,
        "completed_at": None,
    }
    assert repeated_delete_response.status_code == 202
    repeated_payload = repeated_delete_response.json()
    assert repeated_payload["document"]["status"] == "deleted"
    assert repeated_payload["ingestion_job"]["id"] == payload["ingestion_job"]["id"]
    assert repeated_payload["ingestion_job"]["job_type"] == "delete"
    assert repeated_payload["ingestion_job"]["current_stage"] == "queued"

    async with AsyncSessionLocal() as session:
        ready_document = await session.get(Document, ready_document_id)
        processing_document = await session.get(Document, processing_document_id)
        delete_jobs = list(
            (
                await session.scalars(
                    select(IngestionJob).where(
                        IngestionJob.document_id == ready_document_id,
                        IngestionJob.job_type == IngestionJobType.DELETE,
                    )
                )
            ).all()
        )
    assert ready_document is not None
    assert ready_document.status is DocumentStatus.DELETED
    assert ready_document.deleted_at is not None
    assert processing_document is not None
    assert processing_document.status is DocumentStatus.PROCESSING
    assert len(delete_jobs) == 1

    async with AsyncSessionLocal() as session:
        delete_outbox = await session.get(IngestionJobOutbox, UUID(payload["ingestion_job"]["id"]))
    assert delete_outbox is not None
    _assert_queued_event(
        delete_outbox.payload,
        job_id=payload["ingestion_job"]["id"],
        tenant_id=knowledge_base_test_data.tenant_id,
        document_id=str(ready_document_id),
        job_type="delete",
        security_level=1,
    )


@pytest.mark.asyncio
async def test_supported_document_types_document_listing_and_failed_retry(
    knowledge_base_client: AsyncClient, knowledge_base_test_data: KnowledgeBaseTestData
) -> None:
    _authenticate(
        knowledge_base_client,
        user_id=knowledge_base_test_data.admin_user_id,
        tenant_id=knowledge_base_test_data.tenant_id,
    )
    endpoint = (
        f"/api/v1/knowledge-bases/{knowledge_base_test_data.member_knowledge_base_id}/documents"
    )
    uploads = [
        ("file.pdf", b"%PDF-1.7", "application/pdf"),
        (
            "file.docx",
            b"PK\x03\x04",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ),
        ("file.md", b"# Markdown", "text/markdown"),
        ("file.txt", b"Plain text", "text/plain"),
    ]
    uploaded_document_ids: list[str] = []
    for filename, content, mime_type in uploads:
        response = await knowledge_base_client.post(
            endpoint, files={"file": (filename, content, mime_type)}
        )
        assert response.status_code == 201
        uploaded_document_ids.append(response.json()["document"]["id"])

    list_response = await knowledge_base_client.get(endpoint)
    assert list_response.status_code == 200
    listed_documents = list_response.json()["items"]
    assert {item["id"] for item in listed_documents} >= set(uploaded_document_ids)
    uploaded_documents = [item for item in listed_documents if item["id"] in uploaded_document_ids]
    assert all(item["latest_ingestion_job"]["status"] == "queued" for item in uploaded_documents)
    assert all(
        item["latest_ingestion_job"]
        == {
            "id": item["latest_ingestion_job"]["id"],
            "document_id": item["id"],
            "job_type": "ingest",
            "status": "queued",
            "current_stage": "uploaded",
            "progress": 0,
            "retry_count": 0,
            "max_retries": 3,
            "error_code": None,
            "error_message": None,
            "created_at": ANY,
            "started_at": None,
            "completed_at": None,
        }
        for item in uploaded_documents
    )

    document_id = UUID(uploaded_document_ids[0])
    async with AsyncSessionLocal() as session:
        document = await session.get(Document, document_id)
        latest_job = await session.scalar(
            select(IngestionJob)
            .where(IngestionJob.document_id == document_id)
            .order_by(IngestionJob.created_at.desc(), IngestionJob.id.desc())
            .limit(1)
        )
        assert document is not None
        assert latest_job is not None
        document.status = DocumentStatus.FAILED
        document.failure_reason = "parser failed"
        latest_job.status = IngestionJobStatus.FAILED
        latest_job.error_code = "parse_failed"
        latest_job.error_message = "Parser failed"
        await session.commit()

    retry_response = await knowledge_base_client.post(
        f"/api/v1/documents/{document_id}/ingestion-jobs/retry"
    )
    assert retry_response.status_code == 201
    assert retry_response.json()["job_type"] == "reprocess"
    assert retry_response.json()["status"] == "queued"
    assert retry_response.json()["current_stage"] == "uploaded"
    assert "stage" not in retry_response.json()
    async with AsyncSessionLocal() as session:
        retry_outbox = await session.get(IngestionJobOutbox, UUID(retry_response.json()["id"]))
    assert retry_outbox is not None
    _assert_queued_event(
        retry_outbox.payload,
        job_id=retry_response.json()["id"],
        tenant_id=knowledge_base_test_data.tenant_id,
        document_id=str(document_id),
        job_type="reprocess",
        security_level=1,
    )

    _authenticate(
        knowledge_base_client,
        user_id=knowledge_base_test_data.member_user_id,
        tenant_id=knowledge_base_test_data.tenant_id,
    )
    forbidden_retry_response = await knowledge_base_client.post(
        f"/api/v1/documents/{document_id}/ingestion-jobs/retry"
    )
    assert forbidden_retry_response.status_code == 403

    async with AsyncSessionLocal() as session:
        document = await session.get(Document, document_id)
        jobs = list(
            (
                await session.scalars(
                    select(IngestionJob)
                    .where(IngestionJob.document_id == document_id)
                    .order_by(IngestionJob.created_at, IngestionJob.id)
                )
            ).all()
        )
    assert document is not None
    assert document.status is DocumentStatus.UPLOADED
    assert len(jobs) == 2
    assert jobs[0].status is IngestionJobStatus.FAILED
    assert jobs[1].job_type is IngestionJobType.REPROCESS


@pytest.mark.asyncio
async def test_concurrent_manual_retries_create_only_one_job_and_outbox(
    knowledge_base_test_data: KnowledgeBaseTestData,
) -> None:
    document_id = knowledge_base_test_data.ready_document_id
    failed_job = IngestionJob(
        id=uuid4(),
        tenant_id=knowledge_base_test_data.tenant_id,
        document_id=document_id,
        job_type=IngestionJobType.INGEST,
        status=IngestionJobStatus.FAILED,
        current_stage="failed",
        error_code="parse_failed",
        error_message="Parser failed",
    )
    async with AsyncSessionLocal() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        document.status = DocumentStatus.FAILED
        document.failure_reason = "parser failed"
        session.add(failed_job)
        await session.commit()

    lock_attempts = 0
    lock_attempts_guard = asyncio.Lock()
    both_transactions_ready_to_lock = asyncio.Event()

    async def attempt_retry(trace_id: str) -> IngestionJobResponse | DocumentRetryConflictError:
        nonlocal lock_attempts
        async with AsyncSessionLocal() as session:
            user = await session.get(User, knowledge_base_test_data.admin_user_id)
            tenant = await session.get(Tenant, knowledge_base_test_data.tenant_id)
            assert user is not None and tenant is not None
            current_user = CurrentUser(
                user=user,
                tenant=tenant,
                auth=AuthContext(
                    user_id=user.id,
                    tenant_id=tenant.id,
                    user_status=user.status,
                    role_codes=("admin",),
                    trace_id=trace_id,
                ),
            )
            original_scalar = session.scalar
            first_scalar_call = True

            async def barrier_before_document_lock(*args: object, **kwargs: object) -> object:
                nonlocal first_scalar_call, lock_attempts
                if first_scalar_call:
                    first_scalar_call = False
                    async with lock_attempts_guard:
                        lock_attempts += 1
                        if lock_attempts == 2:
                            both_transactions_ready_to_lock.set()
                    await both_transactions_ready_to_lock.wait()
                return await original_scalar(*args, **kwargs)

            session.scalar = barrier_before_document_lock  # type: ignore[method-assign]
            try:
                return await retry_document_ingestion(
                    session,
                    current_user=current_user,
                    document_id=document_id,
                )
            except DocumentRetryConflictError as error:
                return error

    results = await asyncio.gather(attempt_retry("retry-a"), attempt_retry("retry-b"))

    assert sum(isinstance(result, IngestionJobResponse) for result in results) == 1
    assert sum(isinstance(result, DocumentRetryConflictError) for result in results) == 1
    async with AsyncSessionLocal() as session:
        retry_jobs = list(
            (
                await session.scalars(
                    select(IngestionJob).where(
                        IngestionJob.document_id == document_id,
                        IngestionJob.job_type == IngestionJobType.REPROCESS,
                    )
                )
            ).all()
        )
        outbox_job_ids = list(
            (
                await session.scalars(
                    select(IngestionJobOutbox.job_id).where(
                        IngestionJobOutbox.job_id.in_([job.id for job in retry_jobs])
                    )
                )
            ).all()
        )
    assert len(retry_jobs) == 1
    assert outbox_job_ids == [retry_jobs[0].id]


@pytest.mark.asyncio
async def test_database_failure_retains_object_and_schedules_intent_cleanup(
    knowledge_base_test_data: KnowledgeBaseTestData,
) -> None:
    settings = get_settings()
    upload = await validate_upload(
        filename="cleanup.txt",
        content_type="text/plain",
        content=b"cleanup target",
        settings=settings,
    )
    async with AsyncSessionLocal() as session:
        user = await session.get(User, knowledge_base_test_data.admin_user_id)
        tenant = await session.get(Tenant, knowledge_base_test_data.tenant_id)
        assert user is not None
        assert tenant is not None
        current_user = CurrentUser(
            user=user,
            tenant=tenant,
            auth=AuthContext(
                user_id=user.id,
                tenant_id=tenant.id,
                user_status=user.status,
                role_codes=("admin",),
                trace_id="database-cleanup-test",
            ),
        )
        storage = _TrackingObjectStorage(get_object_storage_client())
        cleanup_key: str | None = None
        original_flush = session.flush

        async def failing_flush(*args: object, **kwargs: object) -> None:
            nonlocal cleanup_key
            document = next(
                (entity for entity in session.new if isinstance(entity, Document)), None
            )
            if document is not None:
                cleanup_key = document.object_key
                raise RuntimeError("forced database failure")
            await original_flush(*args, **kwargs)

        session.flush = failing_flush  # type: ignore[method-assign]
        with pytest.raises(ObjectWriteUnavailableError):
            await upload_document(
                session,
                current_user=current_user,
                knowledge_base_id=knowledge_base_test_data.admin_knowledge_base_id,
                upload=upload,
                object_storage=storage,
                security_level=1,
                owner=None,
                effective_date=None,
                expiry_date=None,
            )

    assert cleanup_key is not None
    async with AsyncSessionLocal() as session:
        persisted_intent = await session.scalar(
            select(DocumentObjectWriteIntent).where(
                DocumentObjectWriteIntent.object_key == cleanup_key
            )
        )
    assert persisted_intent is not None
    assert persisted_intent.state is ObjectWriteState.CLEANUP_PENDING
    assert persisted_intent.cleanup_after is not None
    assert await get_object_storage_client().object_exists(key=cleanup_key)
    assert storage.delete_calls == []


@pytest.mark.asyncio
async def test_outbox_flush_failure_retains_object_and_schedules_intent_cleanup(
    knowledge_base_test_data: KnowledgeBaseTestData,
) -> None:
    upload = await validate_upload(
        filename="queue-failure.txt",
        content_type="text/plain",
        content=b"all database facts must commit or roll back together",
        settings=get_settings(),
    )
    async with AsyncSessionLocal() as session:
        user = await session.get(User, knowledge_base_test_data.admin_user_id)
        tenant = await session.get(Tenant, knowledge_base_test_data.tenant_id)
        assert user is not None
        assert tenant is not None
        current_user = CurrentUser(
            user=user,
            tenant=tenant,
            auth=AuthContext(
                user_id=user.id,
                tenant_id=tenant.id,
                user_status=user.status,
                role_codes=("admin",),
                trace_id="queue-failure-test",
            ),
        )
        original_flush = session.flush
        document_id: UUID | None = None
        job_id: UUID | None = None
        object_key: str | None = None
        storage = _TrackingObjectStorage(get_object_storage_client())

        async def fail_when_outbox_is_staged(*args: object, **kwargs: object) -> None:
            nonlocal document_id, job_id, object_key
            if any(isinstance(entity, IngestionJobOutbox) for entity in session.new):
                raise RuntimeError("forced outbox failure")
            document = next(
                (entity for entity in session.new if isinstance(entity, Document)), None
            )
            job = next((entity for entity in session.new if isinstance(entity, IngestionJob)), None)
            if document is not None:
                document_id = document.id
                object_key = document.object_key
            await original_flush(*args, **kwargs)
            if job is not None:
                job_id = job.id

        session.flush = fail_when_outbox_is_staged  # type: ignore[method-assign]
        with pytest.raises(ObjectWriteUnavailableError):
            await upload_document(
                session,
                current_user=current_user,
                knowledge_base_id=knowledge_base_test_data.admin_knowledge_base_id,
                upload=upload,
                object_storage=storage,  # type: ignore[arg-type]
                security_level=1,
                owner=None,
                effective_date=None,
                expiry_date=None,
            )

    assert document_id is not None
    assert job_id is not None
    assert object_key is not None
    async with AsyncSessionLocal() as session:
        assert await session.get(Document, document_id) is None
        assert await session.get(IngestionJob, job_id) is None
        assert await session.get(IngestionJobOutbox, job_id) is None
        persisted_intent = await session.scalar(
            select(DocumentObjectWriteIntent).where(
                DocumentObjectWriteIntent.document_id == document_id
            )
        )
    assert persisted_intent is not None
    assert persisted_intent.state is ObjectWriteState.CLEANUP_PENDING
    assert persisted_intent.cleanup_after is not None
    assert await get_object_storage_client().object_exists(key=object_key)
    assert storage.delete_calls == []


@pytest.mark.asyncio
async def test_outbox_lease_redelivery_and_completion_are_durable(
    knowledge_base_test_data: KnowledgeBaseTestData,
) -> None:
    job = IngestionJob(
        id=uuid4(),
        tenant_id=knowledge_base_test_data.tenant_id,
        document_id=knowledge_base_test_data.ready_document_id,
        job_type=IngestionJobType.INGEST,
        status=IngestionJobStatus.QUEUED,
        current_stage="queued",
    )
    async with AsyncSessionLocal() as session:
        session.add(job)
        await session.flush()
        stage_ingestion_outbox(
            session,
            job=job,
            security_level=1,
            trace_id="lease-test",
            occurred_at=datetime(2000, 1, 1, tzinfo=UTC),
        )
        await session.commit()

    first_repository = PostgresOutboxRepository(AsyncSessionLocal)
    second_repository = PostgresOutboxRepository(AsyncSessionLocal)

    async def claim_eventually(
        repository: PostgresOutboxRepository,
        *,
        owner: str,
    ) -> list[ClaimedOutbox]:
        for _ in range(100):
            claimed = await repository.claim_due(
                owner=owner,
                lease_seconds=0.5,
                batch_size=1,
            )
            if claimed:
                return claimed
            await asyncio.sleep(0.02)
        pytest.fail(f"outbox did not become claimable for {owner}")

    claims = await asyncio.gather(
        first_repository.claim_due(
            owner="relay-a",
            lease_seconds=0.5,
            batch_size=1,
        ),
        second_repository.claim_due(
            owner="relay-b",
            lease_seconds=0.5,
            batch_size=1,
        ),
    )
    claimed = [batch[0] for batch in claims if batch]
    assert len(claimed) == 1
    assert (
        await second_repository.claim_due(
            owner="relay-c",
            lease_seconds=0.5,
            batch_size=1,
        )
        == []
    )
    recovered_after_crash = await claim_eventually(
        second_repository,
        owner="relay-c",
    )
    assert [item.job_id for item in recovered_after_crash] == [job.id]

    assert not await first_repository.record_failed(
        job_id=job.id,
        owner="relay-a",
        retry_delay_seconds=0.05,
        error="IngestionQueueError: stale owner",
    )
    assert await first_repository.record_failed(
        job_id=job.id,
        owner="relay-c",
        retry_delay_seconds=0.05,
        error="IngestionQueueError: unavailable",
    )
    metrics = await first_repository.metrics()
    assert metrics.backlog_count == 1
    assert metrics.failure_count == 1
    assert metrics.last_error == "IngestionQueueError: unavailable"
    assert (
        await second_repository.claim_due(
            owner="relay-b",
            lease_seconds=0.5,
            batch_size=1,
        )
        == []
    )
    retry = await claim_eventually(
        second_repository,
        owner="relay-b",
    )
    assert [item.job_id for item in retry] == [job.id]
    assert retry[0].failure_count == 1
    assert await first_repository.record_published(
        job_id=job.id,
        owner="relay-b",
        republish_delay_seconds=0.05,
        stream_id="40-0",
    )
    redelivery = await claim_eventually(
        second_repository,
        owner="relay-b",
    )
    assert [item.job_id for item in redelivery] == [job.id]
    assert await second_repository.record_published(
        job_id=job.id,
        owner="relay-b",
        republish_delay_seconds=0.05,
        stream_id="41-0",
    )

    async with AsyncSessionLocal() as session:
        stored_job = await session.get(IngestionJob, job.id)
        assert stored_job is not None
        stored_job.status = IngestionJobStatus.RUNNING
        await session.commit()
    assert await second_repository.mark_completed() == 1

    async with AsyncSessionLocal() as session:
        stored = await session.get(IngestionJobOutbox, job.id)
    assert stored is not None
    assert stored.first_published_at is not None
    assert stored.last_published_at is not None
    assert stored.last_published_at > stored.first_published_at
    assert stored.last_stream_id == "41-0"
    assert stored.attempt_count == 3
    assert stored.failure_count == 1
    assert stored.last_error == "IngestionQueueError: unavailable"
    assert stored.completed_at is not None
    assert stored.completed_at >= stored.last_published_at
    assert stored.next_attempt_at - stored.last_attempt_at == timedelta(seconds=0.05)
    completed_metrics = await second_repository.metrics()
    assert completed_metrics.backlog_count == 0
    assert completed_metrics.last_error is None


@pytest.mark.asyncio
async def test_active_lease_survives_worker_completion_until_original_owner_writes_back(
    knowledge_base_test_data: KnowledgeBaseTestData,
) -> None:
    job = IngestionJob(
        id=uuid4(),
        tenant_id=knowledge_base_test_data.tenant_id,
        document_id=knowledge_base_test_data.ready_document_id,
        job_type=IngestionJobType.INGEST,
        status=IngestionJobStatus.QUEUED,
        current_stage="queued",
    )
    async with AsyncSessionLocal() as session:
        session.add(job)
        await session.flush()
        stage_ingestion_outbox(
            session,
            job=job,
            security_level=1,
            trace_id="active-lease-barrier",
            occurred_at=datetime(2000, 1, 1, tzinfo=UTC),
        )
        await session.commit()

    xadd_completed = asyncio.Event()
    allow_relay_writeback = asyncio.Event()

    class BarrierPublisher:
        async def publish(self, payload: dict[str, str]) -> str:
            assert payload["job_id"] == str(job.id)
            await asyncio.sleep(0.02)
            xadd_completed.set()
            await allow_relay_writeback.wait()
            return "barrier-50-0"

    repository = PostgresOutboxRepository(AsyncSessionLocal)
    relay = IngestionOutboxRelay(
        repository=repository,
        publisher=BarrierPublisher(),
        owner="relay-barrier",
        batch_size=1,
        lease_seconds=5,
        retry_base_seconds=1,
        retry_max_seconds=30,
        republish_seconds=60,
        publish_timeout_seconds=1,
    )
    async with AsyncSessionLocal() as session:
        before_xadd = await session.scalar(select(func.clock_timestamp()))
    assert before_xadd is not None

    dispatch = asyncio.create_task(relay.dispatch_once())
    await asyncio.wait_for(xadd_completed.wait(), timeout=1)
    async with AsyncSessionLocal() as session:
        stored_job = await session.get(IngestionJob, job.id)
        assert stored_job is not None
        stored_job.status = IngestionJobStatus.RUNNING
        await session.commit()

    assert await repository.mark_completed() == 0
    allow_relay_writeback.set()
    result = await asyncio.wait_for(dispatch, timeout=1)

    assert (result.published, result.failed, result.lost_lease) == (1, 0, 0)
    async with AsyncSessionLocal() as session:
        stored = await session.get(IngestionJobOutbox, job.id)
    assert stored is not None
    assert stored.completed_at is None
    assert stored.attempt_count == 1
    assert stored.first_published_at is not None
    assert stored.first_published_at > before_xadd
    assert stored.last_published_at == stored.first_published_at
    assert stored.last_attempt_at == stored.first_published_at
    assert stored.next_attempt_at - stored.last_attempt_at == timedelta(seconds=60)
    assert stored.last_stream_id == "barrier-50-0"
    assert await repository.mark_completed() == 1


@pytest.mark.asyncio
async def test_outbox_metrics_exclude_errors_from_completed_history(
    knowledge_base_test_data: KnowledgeBaseTestData,
) -> None:
    job = IngestionJob(
        id=uuid4(),
        tenant_id=knowledge_base_test_data.tenant_id,
        document_id=knowledge_base_test_data.ready_document_id,
        job_type=IngestionJobType.INGEST,
        status=IngestionJobStatus.RUNNING,
        current_stage="parsing",
    )
    async with AsyncSessionLocal() as session:
        session.add(job)
        await session.flush()
        outbox = stage_ingestion_outbox(
            session,
            job=job,
            security_level=1,
            trace_id="completed-error-metrics",
            occurred_at=datetime(2000, 1, 1, tzinfo=UTC),
        )
        outbox.last_error = "IngestionQueueError: historical failure"
        outbox.last_attempt_at = datetime(2000, 1, 2, tzinfo=UTC)
        outbox.completed_at = datetime(2000, 1, 3, tzinfo=UTC)
        await session.commit()

    metrics = await PostgresOutboxRepository(AsyncSessionLocal).metrics()

    assert metrics.backlog_count == 0
    assert metrics.last_error is None


@pytest.mark.asyncio
async def test_queued_job_compensation_creates_one_stable_v2_outbox(
    knowledge_base_test_data: KnowledgeBaseTestData,
) -> None:
    job = IngestionJob(
        id=uuid4(),
        tenant_id=knowledge_base_test_data.tenant_id,
        document_id=knowledge_base_test_data.ready_document_id,
        job_type=IngestionJobType.REPROCESS,
        status=IngestionJobStatus.QUEUED,
        current_stage="queued",
    )
    async with AsyncSessionLocal() as session:
        session.add(job)
        await session.commit()

    repository = PostgresOutboxRepository(AsyncSessionLocal)
    assert await repository.backfill_queued(batch_size=10) == 1
    assert await repository.backfill_queued(batch_size=10) == 0

    async with AsyncSessionLocal() as session:
        stored = await session.get(IngestionJobOutbox, job.id)
    assert stored is not None
    assert stored.payload["event_version"] == "2"
    assert stored.payload["trace_id"] == recovery_trace_id(job.id)


@pytest.mark.asyncio
async def test_document_upload_security_level_persists_and_emits(
    knowledge_base_client: AsyncClient, knowledge_base_test_data: KnowledgeBaseTestData
) -> None:
    _authenticate(
        knowledge_base_client,
        user_id=knowledge_base_test_data.admin_user_id,
        tenant_id=knowledge_base_test_data.tenant_id,
    )
    endpoint = (
        f"/api/v1/knowledge-bases/{knowledge_base_test_data.admin_knowledge_base_id}/documents"
    )

    default_response = await knowledge_base_client.post(
        endpoint, files={"file": ("default.txt", b"default", "text/plain")}
    )
    level_response = await knowledge_base_client.post(
        endpoint,
        files={"file": ("confidential.txt", b"confidential", "text/plain")},
        data={"security_level": "2"},
    )
    invalid_response = await knowledge_base_client.post(
        endpoint,
        files={"file": ("invalid.txt", b"invalid", "text/plain")},
        data={"security_level": "4"},
    )

    assert default_response.status_code == 201
    assert level_response.status_code == 201
    assert invalid_response.status_code == 422

    default_id = UUID(default_response.json()["document"]["id"])
    level_id = UUID(level_response.json()["document"]["id"])
    async with AsyncSessionLocal() as session:
        default_document = await session.get(Document, default_id)
        level_document = await session.get(Document, level_id)
    assert default_document is not None and default_document.security_level == 1
    assert level_document is not None and level_document.security_level == 2

    async with AsyncSessionLocal() as session:
        default_outbox = await session.get(
            IngestionJobOutbox, UUID(default_response.json()["ingestion_job"]["id"])
        )
        level_outbox = await session.get(
            IngestionJobOutbox, UUID(level_response.json()["ingestion_job"]["id"])
        )
    assert default_outbox is not None and default_outbox.payload["security_level"] == "1"
    assert level_outbox is not None and level_outbox.payload["security_level"] == "2"


@pytest.mark.asyncio
async def test_document_upload_governance_metadata(
    knowledge_base_client: AsyncClient, knowledge_base_test_data: KnowledgeBaseTestData
) -> None:
    _authenticate(
        knowledge_base_client,
        user_id=knowledge_base_test_data.admin_user_id,
        tenant_id=knowledge_base_test_data.tenant_id,
    )
    endpoint = (
        f"/api/v1/knowledge-bases/{knowledge_base_test_data.admin_knowledge_base_id}/documents"
    )

    with_metadata = await knowledge_base_client.post(
        endpoint,
        files={"file": ("governed.txt", b"governed", "text/plain")},
        data={
            "owner": "  Data Governance Team  ",
            "effective_date": "2026-01-01",
            "expiry_date": "2026-12-31",
        },
    )
    without_metadata = await knowledge_base_client.post(
        endpoint, files={"file": ("plain.txt", b"plain", "text/plain")}
    )
    invalid_order = await knowledge_base_client.post(
        endpoint,
        files={"file": ("bad.txt", b"bad", "text/plain")},
        data={"effective_date": "2026-12-31", "expiry_date": "2026-01-01"},
    )

    assert with_metadata.status_code == 201
    assert without_metadata.status_code == 201
    assert invalid_order.status_code == 422

    governed = with_metadata.json()["document"]
    assert governed["owner"] == "Data Governance Team"
    assert governed["effective_date"] == "2026-01-01"
    assert governed["expiry_date"] == "2026-12-31"

    plain = without_metadata.json()["document"]
    assert plain["owner"] is None
    assert plain["effective_date"] is None
    assert plain["expiry_date"] is None

    async with AsyncSessionLocal() as session:
        document = await session.get(Document, UUID(governed["id"]))
    assert document is not None
    assert document.owner == "Data Governance Team"
    assert document.effective_date is not None
    assert document.effective_date.isoformat() == "2026-01-01"
    assert document.expiry_date is not None
    assert document.expiry_date.isoformat() == "2026-12-31"


@pytest.mark.asyncio
async def test_document_version_inherits_governance_metadata(
    knowledge_base_client: AsyncClient, knowledge_base_test_data: KnowledgeBaseTestData
) -> None:
    _authenticate(
        knowledge_base_client,
        user_id=knowledge_base_test_data.admin_user_id,
        tenant_id=knowledge_base_test_data.tenant_id,
    )
    endpoint = (
        f"/api/v1/knowledge-bases/{knowledge_base_test_data.admin_knowledge_base_id}/documents"
    )

    initial_response = await knowledge_base_client.post(
        endpoint,
        files={"file": ("handbook.md", b"# v1", "text/markdown")},
        data={
            "owner": "Governance Team",
            "effective_date": "2026-01-01",
            "expiry_date": "2026-12-31",
        },
    )
    assert initial_response.status_code == 201
    initial_id = UUID(initial_response.json()["document"]["id"])
    async with AsyncSessionLocal() as session:
        initial = await session.get(Document, initial_id)
        assert initial is not None
        initial.status = DocumentStatus.READY
        await session.commit()

    version_response = await knowledge_base_client.post(
        f"/api/v1/documents/{initial_id}/versions",
        files={"file": ("handbook.md", b"# v2", "text/markdown")},
    )

    assert version_response.status_code == 201
    replacement = version_response.json()["document"]
    assert replacement["owner"] == "Governance Team"
    assert replacement["effective_date"] == "2026-01-01"
    assert replacement["expiry_date"] == "2026-12-31"

    async with AsyncSessionLocal() as session:
        persisted = await session.get(Document, UUID(replacement["id"]))
    assert persisted is not None
    assert persisted.owner == "Governance Team"
    assert persisted.effective_date is not None
    assert persisted.effective_date.isoformat() == "2026-01-01"
    assert persisted.expiry_date is not None
    assert persisted.expiry_date.isoformat() == "2026-12-31"
