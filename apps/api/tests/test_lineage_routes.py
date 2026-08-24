"""PostgreSQL-backed document-lineage trace and authorization tests."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.exc import OperationalError

from core.config import get_settings
from core.security import create_access_token
from main import app
from modules.conversation.models import (
    Conversation,
    Message,
    MessageCitation,
    MessageRole,
    MessageStatus,
    ResultType,
)
from modules.document.chunk_models import DocumentChunk
from modules.document.models import Document, DocumentSourceType, DocumentStatus
from modules.identity.models import Role, User, UserRole, UserStatus
from modules.knowledge_base.models import KnowledgeBase, KnowledgeBaseStatus
from modules.tenant.models import Tenant, TenantStatus
from repositories.session import AsyncSessionLocal, dispose_engine
from services.lineage import _build_lineage_citation


@dataclass(frozen=True, slots=True)
class LineageTestData:
    tenant_id: UUID
    other_tenant_id: UUID
    admin_user_id: UUID
    member_user_id: UUID
    knowledge_base_id: UUID
    message_id: UUID
    other_tenant_message_id: UUID


class _FixtureTimeUnavailableSession:
    async def __aenter__(self) -> _FixtureTimeUnavailableSession:
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    async def execute(self, statement: object) -> None:
        raise OperationalError(
            "SELECT 1",
            {},
            ConnectionError("PostgreSQL disappeared after the session probe"),
        )


@pytest_asyncio.fixture
async def lineage_test_data(isolated_database_url: str) -> LineageTestData:
    try:
        async with AsyncSessionLocal() as probe_session:
            await probe_session.execute(select(1))
    except OperationalError:
        pytest.fail("PostgreSQL is unavailable", pytrace=False)

    suffix = uuid4().hex
    tenant = Tenant(id=uuid4(), name="Lineage Tenant", slug=f"lineage-{suffix}")
    other_tenant = Tenant(
        id=uuid4(),
        name="Other Lineage Tenant",
        slug=f"lineage-other-{suffix}",
        status=TenantStatus.ACTIVE,
    )
    admin = User(
        id=uuid4(),
        tenant_id=tenant.id,
        email=f"lineage-admin-{suffix}@example.test",
        display_name="Lineage Admin",
        status=UserStatus.ACTIVE,
    )
    member = User(
        id=uuid4(),
        tenant_id=tenant.id,
        email=f"lineage-member-{suffix}@example.test",
        display_name="Lineage Member",
        status=UserStatus.ACTIVE,
    )
    other_user = User(
        id=uuid4(),
        tenant_id=other_tenant.id,
        email=f"lineage-other-{suffix}@example.test",
        display_name="Other Lineage User",
        status=UserStatus.ACTIVE,
    )
    knowledge_base = KnowledgeBase(
        id=uuid4(),
        tenant_id=tenant.id,
        name="Lineage KB",
        status=KnowledgeBaseStatus.ACTIVE,
        created_by_user_id=admin.id,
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
        session.add(knowledge_base)
        await session.flush()

        document = Document(
            id=uuid4(),
            tenant_id=tenant.id,
            knowledge_base_id=knowledge_base.id,
            status=DocumentStatus.READY,
            source_type=DocumentSourceType.UPLOAD,
            original_filename="handbook.pdf",
            object_key=f"tenants/{tenant.id}/knowledge-bases/{knowledge_base.id}/documents/x/v1/handbook.pdf",
            mime_type="application/pdf",
            file_size_bytes=1234,
            checksum="a" * 64,
            created_by_user_id=admin.id,
        )
        session.add(document)
        await session.flush()

        parent_chunk = DocumentChunk(
            id=uuid4(),
            tenant_id=tenant.id,
            document_id=document.id,
            ordinal=0,
            content="Chapter 1: safety rules",
            content_hash="p" * 64,
            metadata_json={
                "parser_version": "pdf-v2",
                "chunker_version": "pc-v1",
                "embedding_model_version": "bge-m3-v1",
            },
        )
        session.add(parent_chunk)
        await session.flush()
        child_chunk = DocumentChunk(
            id=uuid4(),
            tenant_id=tenant.id,
            document_id=document.id,
            ordinal=1,
            content="The emergency stop limit is 10 seconds.",
            content_hash="c" * 64,
            parent_chunk_id=parent_chunk.id,
            title="Emergency Stop",
            section_path=["Safety"],
            page_number=4,
            metadata_json={
                "parser_version": "pdf-v2",
                "chunker_version": "pc-v1",
                "embedding_model_version": "bge-m3-v1",
            },
        )
        session.add(child_chunk)
        await session.flush()

        conversation = Conversation(
            id=uuid4(),
            tenant_id=tenant.id,
            created_by_user_id=member.id,
            knowledge_base_scope=[str(knowledge_base.id)],
        )
        session.add(conversation)
        await session.flush()
        message = Message(
            id=uuid4(),
            tenant_id=tenant.id,
            conversation_id=conversation.id,
            role=MessageRole.ASSISTANT,
            content="The emergency stop limit is 10 seconds. [E1]",
            status=MessageStatus.COMPLETED,
            result_type=ResultType.ANSWERED,
            trace_id="lineage-trace",
        )
        session.add(message)
        await session.flush()
        session.add(
            MessageCitation(
                tenant_id=tenant.id,
                message_id=message.id,
                evidence_id="E1",
                document_id=document.id,
                chunk_id=child_chunk.id,
                document_version=1,
                section_path=["Safety"],
                page_number=4,
                chunk_content_snapshot="The emergency stop limit is 10 seconds.",
                title="Emergency Stop",
                original_filename="handbook.pdf",
            )
        )

        # A foreign-tenant message that must return 404 for the tenant admin.
        other_conversation = Conversation(
            id=uuid4(),
            tenant_id=other_tenant.id,
            created_by_user_id=other_user.id,
            knowledge_base_scope=[],
        )
        session.add(other_conversation)
        await session.flush()
        other_message = Message(
            id=uuid4(),
            tenant_id=other_tenant.id,
            conversation_id=other_conversation.id,
            role=MessageRole.ASSISTANT,
            content="foreign",
            status=MessageStatus.COMPLETED,
            trace_id="other-trace",
        )
        session.add(other_message)
        await session.flush()
        await session.commit()

    data = LineageTestData(
        tenant_id=tenant.id,
        other_tenant_id=other_tenant.id,
        admin_user_id=admin.id,
        member_user_id=member.id,
        knowledge_base_id=knowledge_base.id,
        message_id=message.id,
        other_tenant_message_id=other_message.id,
    )
    try:
        yield data
    finally:
        async with AsyncSessionLocal() as session:
            for model in (
                MessageCitation,
                Message,
                Conversation,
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


@pytest.mark.asyncio
async def test_route_fixture_fails_if_postgresql_disappears_after_session_probe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        sys.modules[__name__],
        "AsyncSessionLocal",
        _FixtureTimeUnavailableSession,
    )
    fixture = lineage_test_data.__wrapped__("postgresql-already-probed")

    with pytest.raises((pytest.fail.Exception, pytest.skip.Exception)) as raised:
        await anext(fixture)

    assert isinstance(raised.value, pytest.fail.Exception)
    assert str(raised.value) == "PostgreSQL is unavailable"


@pytest_asyncio.fixture
async def lineage_client() -> AsyncClient:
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
async def test_lineage_requires_admin(
    lineage_client: AsyncClient, lineage_test_data: LineageTestData
) -> None:
    url = f"/api/v1/admin/lineage/{lineage_test_data.message_id}"
    assert (await lineage_client.get(url)).status_code == 401

    _authenticate(
        lineage_client,
        user_id=lineage_test_data.member_user_id,
        tenant_id=lineage_test_data.tenant_id,
    )
    assert (await lineage_client.get(url)).status_code == 403


@pytest.mark.asyncio
async def test_lineage_returns_full_trace_chain(
    lineage_client: AsyncClient, lineage_test_data: LineageTestData
) -> None:
    _authenticate(
        lineage_client,
        user_id=lineage_test_data.admin_user_id,
        tenant_id=lineage_test_data.tenant_id,
    )

    response = await lineage_client.get(f"/api/v1/admin/lineage/{lineage_test_data.message_id}")

    assert response.status_code == 200
    payload = response.json()

    assert payload["message_id"] == str(lineage_test_data.message_id)
    assert payload["role"] == "assistant"
    assert payload["result_type"] == "answered"
    assert payload["trace_id"] == "lineage-trace"
    assert payload["answer"] == "The emergency stop limit is 10 seconds. [E1]"

    assert len(payload["citations"]) == 1
    citation = payload["citations"][0]
    assert citation["evidence_id"] == "E1"

    document = citation["document"]
    assert document["original_filename"] == "handbook.pdf"
    assert document["version"] == 1
    assert document["source_type"] == "upload"
    assert document["checksum"] == "a" * 64
    assert document["object_key"].endswith("/v1/handbook.pdf")

    chunk = citation["chunk"]
    assert chunk["content"] == "The emergency stop limit is 10 seconds."
    assert chunk["parent_chunk_id"] is not None
    assert chunk["processing"] == {
        "parser_version": "pdf-v2",
        "chunker_version": "pc-v1",
        "embedding_model_version": "bge-m3-v1",
    }

    parent = citation["parent_chunk"]
    assert parent is not None
    assert parent["content"] == "Chapter 1: safety rules"


@pytest.mark.asyncio
async def test_lineage_cross_tenant_returns_404(
    lineage_client: AsyncClient, lineage_test_data: LineageTestData
) -> None:
    _authenticate(
        lineage_client,
        user_id=lineage_test_data.admin_user_id,
        tenant_id=lineage_test_data.tenant_id,
    )

    response = await lineage_client.get(
        f"/api/v1/admin/lineage/{lineage_test_data.other_tenant_message_id}"
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "Message not found"}


def test_lineage_citation_falls_back_when_chunk_missing() -> None:
    """A missing chunk/document degrades to the citation snapshot without erroring."""
    citation = MessageCitation(
        tenant_id=uuid4(),
        message_id=uuid4(),
        evidence_id="E1",
        document_id=uuid4(),
        chunk_id=uuid4(),
        document_version=1,
        chunk_content_snapshot="frozen chunk text",
    )

    result = _build_lineage_citation(citation, chunk=None, document=None, parent_chunks={})

    assert result.chunk.chunk_available is False
    assert result.chunk.content == "frozen chunk text"
    assert result.chunk.parent_chunk_id is None
    assert result.chunk.processing.parser_version is None
    assert result.chunk.processing.chunker_version is None
    assert result.chunk.processing.embedding_model_version is None
    assert result.document is None
    assert result.parent_chunk is None
