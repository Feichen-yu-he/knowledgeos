"""PostgreSQL-backed public retrieval authorization and strict RAG-proxy tests."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.exc import OperationalError

from api.routes.retrievals import get_rag_service_client_factory
from clients.rag_service import RagServiceClient, RagServiceUnavailableError
from core.config import Settings, get_settings
from core.security import create_access_token
from main import app
from modules.document.models import Document, DocumentSourceType, DocumentStatus
from modules.identity.models import Role, User, UserRole, UserStatus
from modules.knowledge_base.models import (
    KnowledgeBase,
    KnowledgeBaseMember,
    KnowledgeBaseMemberRole,
    KnowledgeBaseStatus,
)
from modules.tenant.models import Tenant
from repositories.session import AsyncSessionLocal, dispose_engine


@dataclass(frozen=True, slots=True)
class RetrievalTestData:
    tenant_id: UUID
    other_tenant_id: UUID
    admin_user_id: UUID
    manager_user_id: UUID
    member_user_id: UUID
    inactive_user_id: UUID
    member_knowledge_base_id: UUID
    other_knowledge_base_id: UUID
    archived_knowledge_base_id: UUID
    other_tenant_knowledge_base_id: UUID
    ready_document_id: UUID
    deleted_document_id: UUID


@pytest_asyncio.fixture
async def retrieval_test_data(isolated_infrastructure: None) -> RetrievalTestData:
    try:
        async with AsyncSessionLocal() as probe_session:
            await probe_session.execute(select(1))
    except OperationalError as error:
        pytest.skip(f"PostgreSQL integration database is unavailable: {error}")

    suffix = uuid4().hex
    tenant = Tenant(id=uuid4(), name="Retrieval Tenant", slug=f"retrieval-{suffix}")
    other_tenant = Tenant(
        id=uuid4(), name="Other Retrieval Tenant", slug=f"retrieval-other-{suffix}"
    )
    admin = User(
        id=uuid4(),
        tenant_id=tenant.id,
        email=f"admin-{suffix}@example.test",
        display_name="Retrieval Admin",
        status=UserStatus.ACTIVE,
    )
    manager = User(
        id=uuid4(),
        tenant_id=tenant.id,
        email=f"manager-{suffix}@example.test",
        display_name="Retrieval Manager",
        status=UserStatus.ACTIVE,
    )
    member = User(
        id=uuid4(),
        tenant_id=tenant.id,
        email=f"member-{suffix}@example.test",
        display_name="Retrieval Member",
        status=UserStatus.ACTIVE,
    )
    inactive_user = User(
        id=uuid4(),
        tenant_id=tenant.id,
        email=f"inactive-{suffix}@example.test",
        display_name="Inactive Retrieval User",
        status=UserStatus.DISABLED,
    )
    other_user = User(
        id=uuid4(),
        tenant_id=other_tenant.id,
        email=f"other-{suffix}@example.test",
        display_name="Other Retrieval User",
        status=UserStatus.ACTIVE,
    )
    async with AsyncSessionLocal() as session:
        session.add_all([tenant, other_tenant])
        await session.flush()
        session.add_all([admin, manager, member, inactive_user, other_user])
        await session.flush()
        admin_role = Role(
            id=uuid4(), tenant_id=tenant.id, code="admin", display_name="Administrator"
        )
        manager_role = Role(
            id=uuid4(),
            tenant_id=tenant.id,
            code="knowledge_manager",
            display_name="Knowledge Manager",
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
            id=uuid4(),
            tenant_id=tenant.id,
            name="Member Retrieval KB",
            status=KnowledgeBaseStatus.ACTIVE,
            created_by_user_id=admin.id,
        )
        other_knowledge_base = KnowledgeBase(
            id=uuid4(),
            tenant_id=tenant.id,
            name="Other Retrieval KB",
            status=KnowledgeBaseStatus.ACTIVE,
            created_by_user_id=admin.id,
        )
        archived_knowledge_base = KnowledgeBase(
            id=uuid4(),
            tenant_id=tenant.id,
            name="Archived Retrieval KB",
            status=KnowledgeBaseStatus.ARCHIVED,
            created_by_user_id=admin.id,
        )
        other_tenant_knowledge_base = KnowledgeBase(
            id=uuid4(),
            tenant_id=other_tenant.id,
            name="Other Tenant Retrieval KB",
            status=KnowledgeBaseStatus.ACTIVE,
            created_by_user_id=other_user.id,
        )
        session.add_all(
            [
                member_knowledge_base,
                other_knowledge_base,
                archived_knowledge_base,
                other_tenant_knowledge_base,
            ]
        )
        await session.flush()
        session.add(
            KnowledgeBaseMember(
                tenant_id=tenant.id,
                knowledge_base_id=member_knowledge_base.id,
                user_id=member.id,
                member_role=KnowledgeBaseMemberRole.VIEWER,
            )
        )
        ready_document = Document(
            id=uuid4(),
            tenant_id=tenant.id,
            knowledge_base_id=member_knowledge_base.id,
            status=DocumentStatus.READY,
            source_type=DocumentSourceType.UPLOAD,
            original_filename="ready.txt",
            object_key=f"retrieval/{suffix}/ready.txt",
            mime_type="text/plain",
            file_size_bytes=1,
            checksum="a" * 64,
            created_by_user_id=admin.id,
        )
        deleted_document = Document(
            id=uuid4(),
            tenant_id=tenant.id,
            knowledge_base_id=member_knowledge_base.id,
            status=DocumentStatus.DELETED,
            source_type=DocumentSourceType.UPLOAD,
            original_filename="deleted.txt",
            object_key=f"retrieval/{suffix}/deleted.txt",
            mime_type="text/plain",
            file_size_bytes=1,
            checksum="b" * 64,
            created_by_user_id=admin.id,
            deleted_at=datetime.now(UTC),
        )
        session.add_all([ready_document, deleted_document])
        await session.commit()

    data = RetrievalTestData(
        tenant_id=tenant.id,
        other_tenant_id=other_tenant.id,
        admin_user_id=admin.id,
        manager_user_id=manager.id,
        member_user_id=member.id,
        inactive_user_id=inactive_user.id,
        member_knowledge_base_id=member_knowledge_base.id,
        other_knowledge_base_id=other_knowledge_base.id,
        archived_knowledge_base_id=archived_knowledge_base.id,
        other_tenant_knowledge_base_id=other_tenant_knowledge_base.id,
        ready_document_id=ready_document.id,
        deleted_document_id=deleted_document.id,
    )
    try:
        yield data
    finally:
        async with AsyncSessionLocal() as session:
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
        await dispose_engine()


@pytest_asyncio.fixture
async def retrieval_client() -> AsyncClient:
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


class RecordingRagClient:
    def __init__(
        self, *, response: dict[str, object] | None = None, error: Exception | None = None
    ) -> None:
        self.response = response
        self.error = error
        self.calls: list[dict[str, object]] = []

    async def vector_search(self, **kwargs: object):  # type: ignore[no-untyped-def]
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        from clients.rag_service import InternalRetrievalResponse, RagServiceCallResult

        return RagServiceCallResult(
            response=InternalRetrievalResponse.model_validate(self.response), elapsed_ms=1.5
        )


def test_rag_service_timeout_default_is_30_seconds() -> None:
    assert Settings.model_fields["rag_service_timeout_seconds"].default == 30


def test_retrieval_min_score_is_server_configurable(monkeypatch: pytest.MonkeyPatch) -> None:
    assert Settings.model_fields["retrieval_min_score"].default == 0.55
    monkeypatch.setenv("RETRIEVAL_MIN_SCORE", "0.61")
    get_settings.cache_clear()

    assert get_settings().retrieval_min_score == 0.61

    get_settings.cache_clear()


def _response(
    *,
    trace_id: str,
    knowledge_base_id: UUID,
    document_id: UUID | None = None,
    result_count: int = 1,
    score: float = 0.9,
) -> dict[str, object]:
    return {
        "trace_id": trace_id,
        "outcome": "success",
        "results": [
            {
                "chunk_id": str(uuid4()),
                "document_id": str(document_id or uuid4()),
                "knowledge_base_id": str(knowledge_base_id),
                "score": score,
                "content": "safe evidence",
                "title": "Title",
                "section_path": ["Chapter"],
                "page_number": 1,
                "ordinal": 0,
                "document_version": 1,
                "source_type": "upload",
                "mime_type": "application/pdf",
                "content_hash": "a" * 64,
                "embedding_model_version": "bge-m3-v1",
            }
            for _ in range(result_count)
        ],
    }


def _override_rag(client: RecordingRagClient) -> None:
    app.dependency_overrides[get_rag_service_client_factory] = lambda: lambda: client


@pytest.mark.asyncio
async def test_search_requires_active_authentication(retrieval_client: AsyncClient) -> None:
    response = await retrieval_client.post("/api/v1/retrievals/search", json={"query": "policy"})

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_member_scope_intersection_and_empty_scope_skip_rag(
    retrieval_client: AsyncClient, retrieval_test_data: RetrievalTestData
) -> None:
    _authenticate(
        retrieval_client,
        user_id=retrieval_test_data.member_user_id,
        tenant_id=retrieval_test_data.tenant_id,
    )
    rag = RecordingRagClient(
        response=_response(
            trace_id="member-trace",
            knowledge_base_id=retrieval_test_data.member_knowledge_base_id,
        )
    )
    _override_rag(rag)
    mixed_response = await retrieval_client.post(
        "/api/v1/retrievals/search",
        headers={"X-Trace-Id": "member-trace"},
        json={
            "query": " policy ",
            "knowledge_base_ids": [
                str(retrieval_test_data.member_knowledge_base_id),
                str(retrieval_test_data.other_knowledge_base_id),
            ],
        },
    )
    empty_response = await retrieval_client.post(
        "/api/v1/retrievals/search",
        json={
            "query": "policy",
            "knowledge_base_ids": [str(retrieval_test_data.other_tenant_knowledge_base_id)],
        },
    )

    assert mixed_response.status_code == 200
    assert rag.calls[0]["knowledge_base_ids"] == [retrieval_test_data.member_knowledge_base_id]
    assert rag.calls[0]["trace_id"] == "member-trace"
    assert rag.calls[0]["actor_user_id"] == retrieval_test_data.member_user_id
    assert rag.calls[0]["actor_tenant_id"] == retrieval_test_data.tenant_id
    assert rag.calls[0]["actor_role_codes"] == ()
    assert rag.calls[0]["top_k"] == 8
    assert empty_response.status_code == 200
    assert empty_response.json()["results"] == []
    assert len(rag.calls) == 1


@pytest.mark.asyncio
async def test_postgres_visibility_filter_hides_deleted_retrieval_evidence(
    retrieval_client: AsyncClient, retrieval_test_data: RetrievalTestData
) -> None:
    _authenticate(
        retrieval_client,
        user_id=retrieval_test_data.member_user_id,
        tenant_id=retrieval_test_data.tenant_id,
    )
    response_payload = _response(
        trace_id="document-visibility-trace",
        knowledge_base_id=retrieval_test_data.member_knowledge_base_id,
        document_id=retrieval_test_data.ready_document_id,
    )
    response_payload["results"].append(
        _response(
            trace_id="document-visibility-trace",
            knowledge_base_id=retrieval_test_data.member_knowledge_base_id,
            document_id=retrieval_test_data.deleted_document_id,
        )["results"][0]
    )
    _override_rag(RecordingRagClient(response=response_payload))

    response = await retrieval_client.post(
        "/api/v1/retrievals/search",
        headers={"X-Trace-Id": "document-visibility-trace"},
        json={
            "query": "policy",
            "knowledge_base_ids": [str(retrieval_test_data.member_knowledge_base_id)],
        },
    )

    assert response.status_code == 200
    assert [item["document_id"] for item in response.json()["results"]] == [
        str(retrieval_test_data.ready_document_id)
    ]
    assert response.json()["results"][0]["original_filename"] == "ready.txt"


@pytest.mark.asyncio
async def test_api_score_threshold_has_an_inclusive_boundary_and_low_relevance_outcome(
    retrieval_client: AsyncClient,
    retrieval_test_data: RetrievalTestData,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    _authenticate(
        retrieval_client,
        user_id=retrieval_test_data.member_user_id,
        tenant_id=retrieval_test_data.tenant_id,
    )
    low_score_rag = RecordingRagClient(
        response=_response(
            trace_id="low-relevance-trace",
            knowledge_base_id=retrieval_test_data.member_knowledge_base_id,
            document_id=retrieval_test_data.ready_document_id,
            score=0.5499,
        )
    )
    _override_rag(low_score_rag)

    response = await retrieval_client.post(
        "/api/v1/retrievals/search",
        headers={"X-Trace-Id": "low-relevance-trace"},
        json={
            "query": "unrelated roadmap request",
            "knowledge_base_ids": [str(retrieval_test_data.member_knowledge_base_id)],
        },
    )

    assert response.status_code == 200
    assert response.json() == {"trace_id": "low-relevance-trace", "results": []}
    assert "candidate_result_count=1" in caplog.text
    assert "filtered_result_count=1" in caplog.text
    assert "outcome=low_relevance" in caplog.text

    boundary_rag = RecordingRagClient(
        response=_response(
            trace_id="threshold-boundary-trace",
            knowledge_base_id=retrieval_test_data.member_knowledge_base_id,
            document_id=retrieval_test_data.ready_document_id,
            score=0.55,
        )
    )
    _override_rag(boundary_rag)
    boundary_response = await retrieval_client.post(
        "/api/v1/retrievals/search",
        headers={"X-Trace-Id": "threshold-boundary-trace"},
        json={
            "query": "known relevant evidence",
            "knowledge_base_ids": [str(retrieval_test_data.member_knowledge_base_id)],
        },
    )

    assert boundary_response.status_code == 200
    assert [item["score"] for item in boundary_response.json()["results"]] == [0.55]
    assert boundary_response.json()["results"][0]["original_filename"] == "ready.txt"


def test_public_retrieval_openapi_requires_original_filename() -> None:
    properties = app.openapi()["components"]["schemas"]["RetrievalSearchResult"]["properties"]

    assert "original_filename" in properties


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("evaluation_id", "score", "expected_result_count"),
    [
        *[(f"R{index:02d}", 0.55, 1) for index in range(1, 13)],
        ("R13", 0.5499, 0),
        ("R14", 0.5499, 0),
        ("R15", 0.5499, 0),
    ],
)
async def test_sprint_evaluation_score_outcomes(
    retrieval_client: AsyncClient,
    retrieval_test_data: RetrievalTestData,
    evaluation_id: str,
    score: float,
    expected_result_count: int,
) -> None:
    """Keep the R01-R15 pass/fail split covered by the API-owned score policy."""
    _authenticate(
        retrieval_client,
        user_id=retrieval_test_data.member_user_id,
        tenant_id=retrieval_test_data.tenant_id,
    )
    _override_rag(
        RecordingRagClient(
            response=_response(
                trace_id=f"evaluation-{evaluation_id}",
                knowledge_base_id=retrieval_test_data.member_knowledge_base_id,
                document_id=retrieval_test_data.ready_document_id,
                score=score,
            )
        )
    )

    response = await retrieval_client.post(
        "/api/v1/retrievals/search",
        headers={"X-Trace-Id": f"evaluation-{evaluation_id}"},
        json={
            "query": f"Sprint 0 evaluation {evaluation_id}",
            "knowledge_base_ids": [str(retrieval_test_data.member_knowledge_base_id)],
        },
    )

    assert response.status_code == 200
    assert len(response.json()["results"]) == expected_result_count
    if expected_result_count:
        assert response.json()["results"][0]["original_filename"] == "ready.txt"


@pytest.mark.asyncio
async def test_tenant_managers_get_all_active_scopes_and_no_browser_credentials_forwarded(
    retrieval_client: AsyncClient, retrieval_test_data: RetrievalTestData
) -> None:
    _authenticate(
        retrieval_client,
        user_id=retrieval_test_data.admin_user_id,
        tenant_id=retrieval_test_data.tenant_id,
    )
    rag = RecordingRagClient(
        response=_response(
            trace_id="admin-trace",
            knowledge_base_id=retrieval_test_data.member_knowledge_base_id,
        )
    )
    _override_rag(rag)
    response = await retrieval_client.post(
        "/api/v1/retrievals/search",
        headers={"X-Trace-Id": "admin-trace"},
        json={"query": "policy"},
    )

    assert response.status_code == 200
    assert set(rag.calls[0]["knowledge_base_ids"]) == {
        retrieval_test_data.member_knowledge_base_id,
        retrieval_test_data.other_knowledge_base_id,
    }
    assert retrieval_test_data.archived_knowledge_base_id not in rag.calls[0]["knowledge_base_ids"]
    assert (
        retrieval_test_data.other_tenant_knowledge_base_id not in rag.calls[0]["knowledge_base_ids"]
    )
    assert set(rag.calls[0]) == {
        "trace_id",
        "actor_user_id",
        "actor_tenant_id",
        "actor_role_codes",
        "knowledge_base_ids",
        "query",
        "top_k",
    }


@pytest.mark.asyncio
async def test_knowledge_manager_gets_all_current_tenant_active_scopes(
    retrieval_client: AsyncClient, retrieval_test_data: RetrievalTestData
) -> None:
    _authenticate(
        retrieval_client,
        user_id=retrieval_test_data.manager_user_id,
        tenant_id=retrieval_test_data.tenant_id,
    )
    rag = RecordingRagClient(
        response=_response(
            trace_id="manager-trace",
            knowledge_base_id=retrieval_test_data.other_knowledge_base_id,
        )
    )
    _override_rag(rag)

    response = await retrieval_client.post(
        "/api/v1/retrievals/search",
        headers={"X-Trace-Id": "manager-trace"},
        json={"query": "policy"},
    )

    assert response.status_code == 200
    assert set(rag.calls[0]["knowledge_base_ids"]) == {
        retrieval_test_data.member_knowledge_base_id,
        retrieval_test_data.other_knowledge_base_id,
    }


@pytest.mark.asyncio
async def test_inactive_blank_and_overlong_queries_are_rejected(
    retrieval_client: AsyncClient,
    retrieval_test_data: RetrievalTestData,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _authenticate(
        retrieval_client,
        user_id=retrieval_test_data.inactive_user_id,
        tenant_id=retrieval_test_data.tenant_id,
    )
    inactive_response = await retrieval_client.post(
        "/api/v1/retrievals/search", json={"query": "policy"}
    )
    _authenticate(
        retrieval_client,
        user_id=retrieval_test_data.member_user_id,
        tenant_id=retrieval_test_data.tenant_id,
    )
    blank_response = await retrieval_client.post("/api/v1/retrievals/search", json={"query": "   "})
    monkeypatch.setenv("RETRIEVAL_QUERY_MAX_LENGTH", "4")
    get_settings.cache_clear()
    overlong_response = await retrieval_client.post(
        "/api/v1/retrievals/search", json={"query": "longer"}
    )
    get_settings.cache_clear()

    assert inactive_response.status_code == 401
    assert blank_response.status_code == 422
    assert overlong_response.status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [
        RagServiceUnavailableError("internal_status_401"),
        RagServiceUnavailableError("internal_status_500"),
        RagServiceUnavailableError("ReadTimeout"),
    ],
)
async def test_rag_failures_and_unsafe_payloads_are_public_503(
    retrieval_client: AsyncClient, retrieval_test_data: RetrievalTestData, error: Exception
) -> None:
    _authenticate(
        retrieval_client,
        user_id=retrieval_test_data.member_user_id,
        tenant_id=retrieval_test_data.tenant_id,
    )
    _override_rag(RecordingRagClient(error=error))
    response = await retrieval_client.post("/api/v1/retrievals/search", json={"query": "policy"})

    assert response.status_code == 503
    assert response.json() == {"detail": "检索服务暂时不可用"}
    assert "internal_status" not in response.text


@pytest.mark.asyncio
async def test_unsafe_internal_payload_is_rejected(
    retrieval_client: AsyncClient, retrieval_test_data: RetrievalTestData
) -> None:
    _authenticate(
        retrieval_client,
        user_id=retrieval_test_data.member_user_id,
        tenant_id=retrieval_test_data.tenant_id,
    )
    unsafe = _response(
        trace_id="wrong-trace", knowledge_base_id=retrieval_test_data.other_knowledge_base_id
    )
    _override_rag(RecordingRagClient(response=unsafe))

    response = await retrieval_client.post("/api/v1/retrievals/search", json={"query": "policy"})

    assert response.status_code == 503
    assert response.json() == {"detail": "检索服务暂时不可用"}


@pytest.mark.asyncio
async def test_real_rag_client_maps_http_failures_without_leaking_internal_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(
        rag_service_base_url="http://private-rag.internal",
        rag_internal_service_token="private-token",
    )

    original_async_client = httpx.AsyncClient
    captured_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(request)
        return httpx.Response(500)

    def client_factory(*args: object, **kwargs: object) -> httpx.AsyncClient:
        return original_async_client(transport=httpx.MockTransport(handler))

    monkeypatch.setattr(httpx, "AsyncClient", client_factory)
    client = RagServiceClient(settings)
    with pytest.raises(RagServiceUnavailableError) as error:
        await client.vector_search(
            trace_id="trace",
            actor_user_id=uuid4(),
            actor_tenant_id=uuid4(),
            actor_role_codes=(),
            knowledge_base_ids=[uuid4()],
            query="query",
            top_k=8,
        )
    assert "private" not in str(error.value)
    assert captured_requests[0].headers["X-KnowledgeOS-Internal-Token"] == "private-token"
    assert "cookie" not in captured_requests[0].headers
    assert "authorization" not in captured_requests[0].headers
    assert set(json.loads(captured_requests[0].content)) == {
        "trace_id",
        "actor",
        "knowledge_base_ids",
        "query",
        "top_k",
    }


@pytest.mark.asyncio
async def test_real_rag_client_rejects_incomplete_payload_as_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original_async_client = httpx.AsyncClient

    def client_factory(*args: object, **kwargs: object) -> httpx.AsyncClient:
        return original_async_client(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json={"trace_id": "trace", "results": [{}]})
            )
        )

    monkeypatch.setattr(httpx, "AsyncClient", client_factory)
    client = RagServiceClient(Settings(rag_internal_service_token="private-token"))

    with pytest.raises(RagServiceUnavailableError) as error:
        await client.vector_search(
            trace_id="trace",
            actor_user_id=uuid4(),
            actor_tenant_id=uuid4(),
            actor_role_codes=(),
            knowledge_base_ids=[uuid4()],
            query="query",
            top_k=8,
        )

    assert str(error.value) == "ValidationError"
