"""PostgreSQL-backed quality-dashboard aggregation and authorization tests."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.exc import OperationalError

from core.config import get_settings
from core.security import create_access_token
from main import app
from modules.document.chunk_models import DocumentChunk
from modules.document.models import Document, DocumentSourceType, DocumentStatus
from modules.identity.models import Role, User, UserRole, UserStatus
from modules.ingestion.models import IngestionJob, IngestionJobStatus, IngestionJobType
from modules.knowledge_base.models import KnowledgeBase, KnowledgeBaseStatus
from modules.tenant.models import Tenant, TenantStatus
from repositories.session import AsyncSessionLocal, dispose_engine


@dataclass(frozen=True, slots=True)
class DashboardTestData:
    tenant_id: UUID
    other_tenant_id: UUID
    admin_user_id: UUID
    member_user_id: UUID
    knowledge_base_id: UUID


@pytest_asyncio.fixture
async def dashboard_test_data(isolated_infrastructure: None) -> DashboardTestData:
    try:
        async with AsyncSessionLocal() as probe_session:
            await probe_session.execute(select(1))
    except OperationalError as error:
        pytest.skip(f"PostgreSQL integration database is unavailable: {error}")

    suffix = uuid4().hex
    tenant = Tenant(id=uuid4(), name="Dashboard Tenant", slug=f"dash-{suffix}")
    other_tenant = Tenant(
        id=uuid4(),
        name="Other Dashboard Tenant",
        slug=f"dash-other-{suffix}",
        status=TenantStatus.ACTIVE,
    )
    admin = User(
        id=uuid4(),
        tenant_id=tenant.id,
        email=f"dash-admin-{suffix}@example.test",
        display_name="Dashboard Admin",
        status=UserStatus.ACTIVE,
    )
    member = User(
        id=uuid4(),
        tenant_id=tenant.id,
        email=f"dash-member-{suffix}@example.test",
        display_name="Dashboard Member",
        status=UserStatus.ACTIVE,
    )
    other_user = User(
        id=uuid4(),
        tenant_id=other_tenant.id,
        email=f"dash-other-{suffix}@example.test",
        display_name="Other Dashboard User",
        status=UserStatus.ACTIVE,
    )
    knowledge_base = KnowledgeBase(
        id=uuid4(),
        tenant_id=tenant.id,
        name="Dashboard KB",
        status=KnowledgeBaseStatus.ACTIVE,
        created_by_user_id=admin.id,
    )
    other_knowledge_base = KnowledgeBase(
        id=uuid4(),
        tenant_id=other_tenant.id,
        name="Other Dashboard KB",
        status=KnowledgeBaseStatus.ACTIVE,
        created_by_user_id=other_user.id,
    )

    async with AsyncSessionLocal() as session:
        session.add_all([tenant, other_tenant])
        await session.flush()
        session.add_all([admin, member, other_user])
        await session.flush()
        admin_role = Role(
            id=uuid4(), tenant_id=tenant.id, code="admin", display_name="Administrator"
        )
        session.add(admin_role)
        await session.flush()
        session.add(UserRole(tenant_id=tenant.id, user_id=admin.id, role_id=admin_role.id))
        session.add_all([knowledge_base, other_knowledge_base])
        await session.flush()

        documents: dict[str, Document] = {
            "ready_high": Document(
                id=uuid4(),
                tenant_id=tenant.id,
                knowledge_base_id=knowledge_base.id,
                status=DocumentStatus.READY,
                source_type=DocumentSourceType.UPLOAD,
                original_filename="high.txt",
                object_key=f"dash/{suffix}/high.txt",
                mime_type="text/plain",
                file_size_bytes=1,
                checksum="a" * 64,
                created_by_user_id=admin.id,
                quality_score=0.9,
            ),
            "ready_low": Document(
                id=uuid4(),
                tenant_id=tenant.id,
                knowledge_base_id=knowledge_base.id,
                status=DocumentStatus.READY,
                source_type=DocumentSourceType.UPLOAD,
                original_filename="low.txt",
                object_key=f"dash/{suffix}/low.txt",
                mime_type="text/plain",
                file_size_bytes=1,
                checksum="b" * 64,
                created_by_user_id=admin.id,
                quality_score=0.4,
            ),
            "ready_connector": Document(
                id=uuid4(),
                tenant_id=tenant.id,
                knowledge_base_id=knowledge_base.id,
                status=DocumentStatus.READY,
                source_type=DocumentSourceType.CONNECTOR,
                original_filename="conn.txt",
                object_key=f"dash/{suffix}/conn.txt",
                mime_type="text/plain",
                file_size_bytes=1,
                checksum="c" * 64,
                created_by_user_id=admin.id,
                quality_score=0.6,
            ),
            "failed": Document(
                id=uuid4(),
                tenant_id=tenant.id,
                knowledge_base_id=knowledge_base.id,
                status=DocumentStatus.FAILED,
                source_type=DocumentSourceType.UPLOAD,
                original_filename="failed.txt",
                object_key=f"dash/{suffix}/failed.txt",
                mime_type="text/plain",
                file_size_bytes=1,
                checksum="d" * 64,
                created_by_user_id=admin.id,
                failure_reason="PDF could not be parsed",
            ),
            "deleted": Document(
                id=uuid4(),
                tenant_id=tenant.id,
                knowledge_base_id=knowledge_base.id,
                status=DocumentStatus.DELETED,
                source_type=DocumentSourceType.UPLOAD,
                original_filename="deleted.txt",
                object_key=f"dash/{suffix}/deleted.txt",
                mime_type="text/plain",
                file_size_bytes=1,
                checksum="e" * 64,
                created_by_user_id=admin.id,
                quality_score=0.5,
                deleted_at=datetime.now(UTC),
            ),
            "duplicate": Document(
                id=uuid4(),
                tenant_id=tenant.id,
                knowledge_base_id=knowledge_base.id,
                status=DocumentStatus.FAILED,
                source_type=DocumentSourceType.UPLOAD,
                original_filename="dup.txt",
                object_key=f"dash/{suffix}/dup.txt",
                mime_type="text/plain",
                file_size_bytes=1,
                checksum="f" * 64,
                created_by_user_id=admin.id,
                failure_reason="Document is a near-duplicate of an existing document",
            ),
        }
        session.add_all(list(documents.values()))
        await session.flush()

        chunk_specs = [
            ("ready_high", 0),
            ("ready_high", 1),
            ("ready_low", 0),
            ("ready_connector", 0),
            ("deleted", 0),
        ]
        for name, ordinal in chunk_specs:
            session.add(
                DocumentChunk(
                    id=uuid4(),
                    tenant_id=tenant.id,
                    document_id=documents[name].id,
                    ordinal=ordinal,
                    content="chunk content",
                    content_hash="c" * 64,
                )
            )
        await session.flush()

        session.add(
            IngestionJob(
                tenant_id=tenant.id,
                document_id=documents["duplicate"].id,
                job_type=IngestionJobType.INGEST,
                status=IngestionJobStatus.FAILED,
                current_stage="deduplicating",
                progress=45,
                retry_count=0,
                max_retries=3,
                error_code="duplicate_document",
                error_message="Document is a near-duplicate of an existing document",
            )
        )
        # A second failed job for the same duplicate document must not double-count.
        session.add(
            IngestionJob(
                tenant_id=tenant.id,
                document_id=documents["duplicate"].id,
                job_type=IngestionJobType.REPROCESS,
                status=IngestionJobStatus.FAILED,
                current_stage="deduplicating",
                progress=45,
                retry_count=0,
                max_retries=3,
                error_code="duplicate_document",
                error_message="Document is a near-duplicate of an existing document",
            )
        )

        # A foreign-tenant document that must never leak into the tenant dashboard.
        session.add(
            Document(
                id=uuid4(),
                tenant_id=other_tenant.id,
                knowledge_base_id=other_knowledge_base.id,
                status=DocumentStatus.READY,
                source_type=DocumentSourceType.UPLOAD,
                original_filename="other.txt",
                object_key=f"dash/{suffix}/other.txt",
                mime_type="text/plain",
                file_size_bytes=1,
                checksum="0" * 64,
                created_by_user_id=other_user.id,
                quality_score=0.9,
            )
        )
        await session.commit()

    data = DashboardTestData(
        tenant_id=tenant.id,
        other_tenant_id=other_tenant.id,
        admin_user_id=admin.id,
        member_user_id=member.id,
        knowledge_base_id=knowledge_base.id,
    )
    try:
        yield data
    finally:
        async with AsyncSessionLocal() as session:
            for model in (
                IngestionJob,
                DocumentChunk,
                Document,
                KnowledgeBase,
                UserRole,
                Role,
                User,
                Tenant,
            ):
                await session.execute(delete(model))
            await session.commit()
        await dispose_engine()


@pytest_asyncio.fixture
async def dashboard_client() -> AsyncClient:
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        yield client
    app.dependency_overrides.clear()


def _authenticate(client: AsyncClient, *, user_id: UUID, tenant_id: UUID) -> None:
    settings = get_settings()
    client.cookies.set(
        settings.auth_cookie_name,
        create_access_token(user_id=user_id, tenant_id=tenant_id, settings=settings),
    )


@pytest.mark.asyncio
async def test_quality_dashboard_requires_admin(
    dashboard_client: AsyncClient, dashboard_test_data: DashboardTestData
) -> None:
    assert (await dashboard_client.get("/api/v1/admin/quality-dashboard")).status_code == 401

    _authenticate(
        dashboard_client,
        user_id=dashboard_test_data.member_user_id,
        tenant_id=dashboard_test_data.tenant_id,
    )
    forbidden = await dashboard_client.get("/api/v1/admin/quality-dashboard")
    assert forbidden.status_code == 403


@pytest.mark.asyncio
async def test_quality_dashboard_metrics(
    dashboard_client: AsyncClient, dashboard_test_data: DashboardTestData
) -> None:
    _authenticate(
        dashboard_client,
        user_id=dashboard_test_data.admin_user_id,
        tenant_id=dashboard_test_data.tenant_id,
    )

    response = await dashboard_client.get("/api/v1/admin/quality-dashboard")

    assert response.status_code == 200
    payload = response.json()

    assert payload["data_scale"] == {
        "document_count": 5,  # ready_high, ready_low, ready_connector, failed, duplicate
        "chunk_count": 4,  # ready_high(2) + ready_low(1) + ready_connector(1)
        "source_type_counts": {"upload": 4, "connector": 1},
    }

    quality = payload["quality"]
    assert quality["scored_document_count"] == 3
    assert quality["mean_score"] == pytest.approx((0.9 + 0.4 + 0.6) / 3)
    assert [bucket["count"] for bucket in quality["buckets"]] == [0, 1, 1, 1]
    assert quality["low_quality_document_count"] == 1

    assert payload["processing"] == {
        "failed_document_count": 2,  # failed + duplicate
        "duplicate_document_count": 1,  # distinct document, two jobs deduped
    }
