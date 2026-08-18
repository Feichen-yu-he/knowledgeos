"""PostgreSQL-backed conversation, streaming, citation, and feedback route tests."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.exc import OperationalError

from api.routes.conversations import get_rag_answer_client_factory
from clients.rag_service import (
    AnswerStreamEvent,
    InternalAnswerEvidence,
    InternalAnswerStatistics,
    InternalCompletedData,
    InternalDeltaData,
    InternalStatusData,
    RagServiceUnavailableError,
)
from core.config import get_settings
from core.security import create_access_token
from main import app
from modules.conversation.models import (
    Conversation,
    Message,
    MessageCitation,
    MessageFeedback,
    MessageRole,
    MessageStatus,
    RagRun,
    ResultType,
)
from modules.document.chunk_models import DocumentChunk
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
from services.answer_stream import stream_answer_events


@dataclass(frozen=True, slots=True)
class ConversationTestData:
    tenant_id: UUID
    other_tenant_id: UUID
    member_user_id: UUID
    admin_user_id: UUID
    other_tenant_user_id: UUID
    member_knowledge_base_id: UUID
    admin_knowledge_base_id: UUID
    ready_document_id: UUID
    ready_chunk_id: UUID
    deleted_document_id: UUID


@pytest_asyncio.fixture
async def conversation_test_data(isolated_infrastructure: None) -> ConversationTestData:
    try:
        async with AsyncSessionLocal() as probe_session:
            await probe_session.execute(select(1))
    except OperationalError as error:
        pytest.skip(f"PostgreSQL integration database is unavailable: {error}")

    suffix = uuid4().hex
    tenant = Tenant(id=uuid4(), name="Conversation Tenant", slug=f"conv-{suffix}")
    other_tenant = Tenant(id=uuid4(), name="Other Conversation Tenant", slug=f"conv-other-{suffix}")
    admin = User(
        id=uuid4(),
        tenant_id=tenant.id,
        email=f"conv-admin-{suffix}@example.test",
        display_name="Conversation Admin",
        status=UserStatus.ACTIVE,
    )
    member = User(
        id=uuid4(),
        tenant_id=tenant.id,
        email=f"conv-member-{suffix}@example.test",
        display_name="Conversation Member",
        status=UserStatus.ACTIVE,
    )
    other_user = User(
        id=uuid4(),
        tenant_id=other_tenant.id,
        email=f"conv-other-{suffix}@example.test",
        display_name="Other Conversation User",
        status=UserStatus.ACTIVE,
    )
    member_knowledge_base = KnowledgeBase(
        id=uuid4(),
        tenant_id=tenant.id,
        name="Member Conversation KB",
        status=KnowledgeBaseStatus.ACTIVE,
        created_by_user_id=admin.id,
    )
    admin_knowledge_base = KnowledgeBase(
        id=uuid4(),
        tenant_id=tenant.id,
        name="Admin Conversation KB",
        status=KnowledgeBaseStatus.ACTIVE,
        created_by_user_id=admin.id,
    )
    ready_document = Document(
        id=uuid4(),
        tenant_id=tenant.id,
        knowledge_base_id=member_knowledge_base.id,
        status=DocumentStatus.READY,
        source_type=DocumentSourceType.UPLOAD,
        original_filename="safety-handbook.txt",
        object_key=f"conversation/{suffix}/safety.txt",
        mime_type="text/plain",
        file_size_bytes=1,
        checksum="a" * 64,
        created_by_user_id=admin.id,
    )
    ready_chunk = DocumentChunk(
        id=uuid4(),
        tenant_id=tenant.id,
        document_id=ready_document.id,
        ordinal=0,
        content="The emergency stop limit is 10 seconds.",
        content_hash="b" * 64,
        title="Emergency Stop",
        section_path=["Safety", "Limits"],
        page_number=4,
    )
    deleted_document = Document(
        id=uuid4(),
        tenant_id=tenant.id,
        knowledge_base_id=member_knowledge_base.id,
        status=DocumentStatus.DELETED,
        source_type=DocumentSourceType.UPLOAD,
        original_filename="deleted.txt",
        object_key=f"conversation/{suffix}/deleted.txt",
        mime_type="text/plain",
        file_size_bytes=1,
        checksum="c" * 64,
        created_by_user_id=admin.id,
        deleted_at=datetime.now(UTC),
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
        session.add_all([member_knowledge_base, admin_knowledge_base])
        await session.flush()
        session.add(
            KnowledgeBaseMember(
                tenant_id=tenant.id,
                knowledge_base_id=member_knowledge_base.id,
                user_id=member.id,
                member_role=KnowledgeBaseMemberRole.VIEWER,
            )
        )
        session.add_all([ready_document, deleted_document])
        await session.flush()
        session.add(ready_chunk)
        await session.commit()

    data = ConversationTestData(
        tenant_id=tenant.id,
        other_tenant_id=other_tenant.id,
        member_user_id=member.id,
        admin_user_id=admin.id,
        other_tenant_user_id=other_user.id,
        member_knowledge_base_id=member_knowledge_base.id,
        admin_knowledge_base_id=admin_knowledge_base.id,
        ready_document_id=ready_document.id,
        ready_chunk_id=ready_chunk.id,
        deleted_document_id=deleted_document.id,
    )
    try:
        yield data
    finally:
        async with AsyncSessionLocal() as session:
            for model in (
                MessageCitation,
                MessageFeedback,
                Message,
                RagRun,
                Conversation,
                DocumentChunk,
                Document,
                KnowledgeBaseMember,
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
async def conversation_client() -> AsyncClient:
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


class FakeAnswerStreamClient:
    def __init__(
        self,
        *,
        events: list[AnswerStreamEvent] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.events = events or []
        self.error = error
        self.calls: list[dict[str, object]] = []

    async def stream_answer(self, **kwargs: object):  # type: ignore[no-untyped-def]
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        for event in self.events:
            yield event


def _override_answer_client(client: FakeAnswerStreamClient) -> None:
    app.dependency_overrides[get_rag_answer_client_factory] = lambda: lambda: client


def _statistics(**overrides: int) -> InternalAnswerStatistics:
    defaults = {
        "knowledge_base_count": 1,
        "keyword_candidate_count": 10,
        "vector_candidate_count": 20,
        "fused_candidate_count": 15,
        "reranked_candidate_count": 5,
        "context_evidence_count": 1,
    }
    defaults.update(overrides)
    return InternalAnswerStatistics(**defaults)


def _evidence(
    *, document_id: UUID, chunk_id: UUID, evidence_id: str = "E1"
) -> InternalAnswerEvidence:
    return InternalAnswerEvidence(
        evidence_id=evidence_id,
        document_id=document_id,
        chunk_id=chunk_id,
        document_version=1,
    )


def _completed(
    *,
    trace_id: str,
    answer: str,
    citations: list[InternalAnswerEvidence],
    result_type: str = "answered",
) -> AnswerStreamEvent:
    return AnswerStreamEvent(
        "completed",
        InternalCompletedData(
            result_type=result_type,
            answer=answer,
            citations=citations,
            trace_id=trace_id,
            statistics=_statistics(),
        ),
    )


def _status(stage: str = "retrieving") -> AnswerStreamEvent:
    return AnswerStreamEvent("status", InternalStatusData(stage=stage))


def _delta(text: str) -> AnswerStreamEvent:
    return AnswerStreamEvent("delta", InternalDeltaData(text=text))


def _parse_sse(body: str) -> list[tuple[str, dict[str, object]]]:
    events: list[tuple[str, dict[str, object]]] = []
    event_name = "message"
    data_lines: list[str] = []
    for line in body.split("\n"):
        if line == "":
            if data_lines:
                events.append((event_name, json.loads("\n".join(data_lines))))
                event_name = "message"
                data_lines = []
            continue
        if line.startswith("event:"):
            event_name = line[len("event:") :].strip()
        elif line.startswith("data:"):
            raw = line[len("data:") :]
            data_lines.append(raw[1:] if raw.startswith(" ") else raw)
    if data_lines:
        events.append((event_name, json.loads("\n".join(data_lines))))
    return events


async def _create_conversation(
    client: AsyncClient, *, knowledge_base_ids: list[UUID] | None = None
) -> dict[str, object]:
    payload: dict[str, object] = {}
    if knowledge_base_ids is not None:
        payload["knowledge_base_ids"] = [str(item) for item in knowledge_base_ids]
    response = await client.post("/api/v1/conversations", json=payload)
    assert response.status_code == 201
    return response.json()


@pytest.mark.asyncio
async def test_conversation_routes_require_authentication(conversation_client: AsyncClient) -> None:
    assert (await conversation_client.get("/api/v1/conversations")).status_code == 401
    assert (await conversation_client.post("/api/v1/conversations", json={})).status_code == 401
    assert (
        await conversation_client.post(
            f"/api/v1/conversations/{uuid4()}/messages:stream", json={"query": "hi"}
        )
    ).status_code == 401
    assert (
        await conversation_client.post(
            f"/api/v1/messages/{uuid4()}/feedback", json={"rating": "helpful"}
        )
    ).status_code == 401


@pytest.mark.asyncio
async def test_create_conversation_freezes_authorized_scope(
    conversation_client: AsyncClient, conversation_test_data: ConversationTestData
) -> None:
    _authenticate(
        conversation_client,
        user_id=conversation_test_data.member_user_id,
        tenant_id=conversation_test_data.tenant_id,
    )
    narrowed = await _create_conversation(
        conversation_client,
        knowledge_base_ids=[
            conversation_test_data.member_knowledge_base_id,
            conversation_test_data.admin_knowledge_base_id,
        ],
    )
    full = await _create_conversation(conversation_client)

    assert narrowed["knowledge_base_scope"] == [
        str(conversation_test_data.member_knowledge_base_id)
    ]
    assert narrowed["status"] == "active"
    assert narrowed["title"] is None
    assert full["knowledge_base_scope"] == [str(conversation_test_data.member_knowledge_base_id)]


@pytest.mark.asyncio
async def test_list_conversations_returns_own_newest_first(
    conversation_client: AsyncClient, conversation_test_data: ConversationTestData
) -> None:
    _authenticate(
        conversation_client,
        user_id=conversation_test_data.member_user_id,
        tenant_id=conversation_test_data.tenant_id,
    )
    first = await _create_conversation(conversation_client)
    second = await _create_conversation(conversation_client)

    response = await conversation_client.get("/api/v1/conversations")

    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["id"] for item in items] == [second["id"], first["id"]]
    assert set(items[0]) == {"id", "title", "status", "created_at", "updated_at"}


@pytest.mark.asyncio
async def test_get_conversation_hides_other_users_and_tenants(
    conversation_client: AsyncClient, conversation_test_data: ConversationTestData
) -> None:
    _authenticate(
        conversation_client,
        user_id=conversation_test_data.member_user_id,
        tenant_id=conversation_test_data.tenant_id,
    )
    conversation_id = (await _create_conversation(conversation_client))["id"]

    owner_response = await conversation_client.get(f"/api/v1/conversations/{conversation_id}")
    _authenticate(
        conversation_client,
        user_id=conversation_test_data.admin_user_id,
        tenant_id=conversation_test_data.tenant_id,
    )
    admin_response = await conversation_client.get(f"/api/v1/conversations/{conversation_id}")
    _authenticate(
        conversation_client,
        user_id=conversation_test_data.other_tenant_user_id,
        tenant_id=conversation_test_data.other_tenant_id,
    )
    cross_tenant_response = await conversation_client.get(
        f"/api/v1/conversations/{conversation_id}"
    )

    assert owner_response.status_code == 200
    assert admin_response.status_code == 404
    assert cross_tenant_response.status_code == 404
    assert admin_response.json() == {"detail": "Conversation not found"}


@pytest.mark.asyncio
async def test_stream_completed_relays_sse_and_persists(
    conversation_client: AsyncClient, conversation_test_data: ConversationTestData
) -> None:
    _authenticate(
        conversation_client,
        user_id=conversation_test_data.member_user_id,
        tenant_id=conversation_test_data.tenant_id,
    )
    conversation_id = UUID(
        (
            await _create_conversation(
                conversation_client,
                knowledge_base_ids=[conversation_test_data.member_knowledge_base_id],
            )
        )["id"]
    )
    fake = FakeAnswerStreamClient(
        events=[
            _status("retrieving"),
            _delta("The "),
            _completed(
                trace_id="completed-trace",
                answer="The emergency stop limit is 10 seconds. [E1]",
                citations=[
                    _evidence(
                        document_id=conversation_test_data.ready_document_id,
                        chunk_id=conversation_test_data.ready_chunk_id,
                    )
                ],
            ),
        ]
    )
    _override_answer_client(fake)

    response = await conversation_client.post(
        f"/api/v1/conversations/{conversation_id}/messages:stream",
        headers={"X-Trace-Id": "completed-trace"},
        json={"query": "What is the emergency stop limit?"},
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = _parse_sse(response.text)
    assert [event for event, _ in events] == ["status", "delta", "completed"]
    completed = events[-1][1]
    assert completed["result_type"] == "answered"
    assert completed["trace_id"] == "completed-trace"
    assert completed["answer"] == "The emergency stop limit is 10 seconds. [E1]"
    assert completed["message_id"]
    citation = completed["citations"][0]
    assert set(citation) == {
        "evidence_id",
        "original_filename",
        "document_version",
        "section_path",
        "page_number",
        "title",
        "chunk_snapshot",
        "ordinal",
    }
    assert citation["evidence_id"] == "E1"
    assert citation["original_filename"] == "safety-handbook.txt"
    assert citation["chunk_snapshot"] == "The emergency stop limit is 10 seconds."
    assert "document_id" not in citation and "chunk_id" not in citation

    # The internal RAG request carries only the trusted scope, actor, and query.
    assert set(fake.calls[0]) == {
        "trace_id",
        "actor_user_id",
        "actor_tenant_id",
        "actor_role_codes",
        "actor_security_level",
        "knowledge_base_ids",
        "query",
        "history",
        "retrieval_config_version",
    }
    assert fake.calls[0]["knowledge_base_ids"] == [conversation_test_data.member_knowledge_base_id]
    assert fake.calls[0]["actor_user_id"] == conversation_test_data.member_user_id
    assert fake.calls[0]["actor_security_level"] == 1
    assert fake.calls[0]["retrieval_config_version"] == "v6"

    async with AsyncSessionLocal() as session:
        assistant = await session.scalar(
            select(Message).where(
                Message.tenant_id == conversation_test_data.tenant_id,
                Message.conversation_id == conversation_id,
                Message.role == MessageRole.ASSISTANT,
            )
        )
        citations = list(
            (
                await session.scalars(
                    select(MessageCitation).where(
                        MessageCitation.tenant_id == conversation_test_data.tenant_id,
                        MessageCitation.message_id == assistant.id,
                    )
                )
            ).all()
        )
        run = await session.scalar(
            select(RagRun).where(RagRun.tenant_id == conversation_test_data.tenant_id)
        )
    assert assistant is not None
    assert assistant.status is MessageStatus.COMPLETED
    assert assistant.result_type is ResultType.ANSWERED
    assert assistant.llm_model is None
    assert len(citations) == 1
    assert citations[0].chunk_content_snapshot == "The emergency stop limit is 10 seconds."
    assert run is not None
    assert run.result_type is ResultType.ANSWERED
    assert run.keyword_candidate_count == 10
    assert run.rag_pipeline_version == "v1"


@pytest.mark.asyncio
async def test_stream_scope_not_subset_returns_400(
    conversation_client: AsyncClient, conversation_test_data: ConversationTestData
) -> None:
    _authenticate(
        conversation_client,
        user_id=conversation_test_data.member_user_id,
        tenant_id=conversation_test_data.tenant_id,
    )
    conversation_id = UUID(
        (
            await _create_conversation(
                conversation_client,
                knowledge_base_ids=[conversation_test_data.member_knowledge_base_id],
            )
        )["id"]
    )
    fake = FakeAnswerStreamClient()
    _override_answer_client(fake)

    response = await conversation_client.post(
        f"/api/v1/conversations/{conversation_id}/messages:stream",
        json={
            "query": "policy",
            "knowledge_base_ids": [str(conversation_test_data.admin_knowledge_base_id)],
        },
    )

    assert response.status_code == 400
    assert fake.calls == []


@pytest.mark.asyncio
async def test_stream_empty_scope_refuses_without_calling_rag(
    conversation_client: AsyncClient, conversation_test_data: ConversationTestData
) -> None:
    _authenticate(
        conversation_client,
        user_id=conversation_test_data.member_user_id,
        tenant_id=conversation_test_data.tenant_id,
    )
    conversation_id = UUID(
        (
            await _create_conversation(
                conversation_client,
                knowledge_base_ids=[conversation_test_data.member_knowledge_base_id],
            )
        )["id"]
    )
    # Revoke membership after creation so live re-authorization resolves to empty.
    async with AsyncSessionLocal() as session:
        await session.execute(
            delete(KnowledgeBaseMember).where(
                KnowledgeBaseMember.tenant_id == conversation_test_data.tenant_id,
                KnowledgeBaseMember.knowledge_base_id
                == conversation_test_data.member_knowledge_base_id,
            )
        )
        await session.commit()

    fake = FakeAnswerStreamClient()
    _override_answer_client(fake)

    response = await conversation_client.post(
        f"/api/v1/conversations/{conversation_id}/messages:stream",
        json={"query": "policy"},
    )

    assert response.status_code == 200
    events = _parse_sse(response.text)
    assert [event for event, _ in events] == ["refusal"]
    refusal = events[0][1]
    assert refusal["result_type"] == "refused_no_scope"
    assert refusal["message"]
    assert fake.calls == []


@pytest.mark.asyncio
async def test_stream_citation_verification_failure_refuses(
    conversation_client: AsyncClient, conversation_test_data: ConversationTestData
) -> None:
    _authenticate(
        conversation_client,
        user_id=conversation_test_data.member_user_id,
        tenant_id=conversation_test_data.tenant_id,
    )
    conversation_id = UUID(
        (
            await _create_conversation(
                conversation_client,
                knowledge_base_ids=[conversation_test_data.member_knowledge_base_id],
            )
        )["id"]
    )
    fake = FakeAnswerStreamClient(
        events=[
            _completed(
                trace_id="citation-trace",
                answer="This answer cites deleted material. [E1]",
                citations=[
                    _evidence(
                        document_id=conversation_test_data.deleted_document_id,
                        chunk_id=uuid4(),
                    )
                ],
            )
        ]
    )
    _override_answer_client(fake)

    response = await conversation_client.post(
        f"/api/v1/conversations/{conversation_id}/messages:stream",
        headers={"X-Trace-Id": "citation-trace"},
        json={"query": "policy"},
    )

    assert response.status_code == 200
    events = _parse_sse(response.text)
    assert [event for event, _ in events] == ["refusal"]
    assert events[0][1]["result_type"] == "refused_no_evidence"

    async with AsyncSessionLocal() as session:
        assistant = await session.scalar(
            select(Message).where(
                Message.tenant_id == conversation_test_data.tenant_id,
                Message.conversation_id == conversation_id,
                Message.role == MessageRole.ASSISTANT,
            )
        )
        citations = list(
            (
                await session.scalars(
                    select(MessageCitation).where(
                        MessageCitation.tenant_id == conversation_test_data.tenant_id
                    )
                )
            ).all()
        )
    assert assistant is not None
    assert assistant.status is MessageStatus.COMPLETED
    assert assistant.result_type is ResultType.REFUSED_NO_EVIDENCE
    assert citations == []


@pytest.mark.asyncio
async def test_stream_in_flight_returns_409(
    conversation_client: AsyncClient, conversation_test_data: ConversationTestData
) -> None:
    _authenticate(
        conversation_client,
        user_id=conversation_test_data.member_user_id,
        tenant_id=conversation_test_data.tenant_id,
    )
    conversation_id = UUID(
        (
            await _create_conversation(
                conversation_client,
                knowledge_base_ids=[conversation_test_data.member_knowledge_base_id],
            )
        )["id"]
    )
    async with AsyncSessionLocal() as session:
        session.add(
            Message(
                tenant_id=conversation_test_data.tenant_id,
                conversation_id=conversation_id,
                ordinal=0,
                role=MessageRole.ASSISTANT,
                content="",
                status=MessageStatus.STREAMING,
                trace_id="in-flight-trace",
            )
        )
        await session.commit()

    response = await conversation_client.post(
        f"/api/v1/conversations/{conversation_id}/messages:stream",
        json={"query": "policy"},
    )

    assert response.status_code == 409
    assert response.json() == {"detail": "Another message is still being generated"}


@pytest.mark.asyncio
async def test_stream_rag_unavailable_emits_safe_error(
    conversation_client: AsyncClient, conversation_test_data: ConversationTestData
) -> None:
    _authenticate(
        conversation_client,
        user_id=conversation_test_data.member_user_id,
        tenant_id=conversation_test_data.tenant_id,
    )
    conversation_id = UUID(
        (
            await _create_conversation(
                conversation_client,
                knowledge_base_ids=[conversation_test_data.member_knowledge_base_id],
            )
        )["id"]
    )
    _override_answer_client(FakeAnswerStreamClient(error=RagServiceUnavailableError("ReadTimeout")))

    response = await conversation_client.post(
        f"/api/v1/conversations/{conversation_id}/messages:stream",
        headers={"X-Trace-Id": "error-trace"},
        json={"query": "policy"},
    )

    assert response.status_code == 200
    events = _parse_sse(response.text)
    assert [event for event, _ in events] == ["error"]
    error = events[0][1]
    assert error["code"] == "rag_unavailable"
    assert error["trace_id"] == "error-trace"
    assert "ReadTimeout" not in response.text
    assert "internal" not in response.text

    async with AsyncSessionLocal() as session:
        assistant = await session.scalar(
            select(Message).where(
                Message.tenant_id == conversation_test_data.tenant_id,
                Message.conversation_id == conversation_id,
                Message.role == MessageRole.ASSISTANT,
            )
        )
    assert assistant is not None
    assert assistant.status is MessageStatus.FAILED
    assert assistant.result_type is ResultType.FAILED


@pytest.mark.asyncio
async def test_feedback_upsert_and_authorization(
    conversation_client: AsyncClient, conversation_test_data: ConversationTestData
) -> None:
    _authenticate(
        conversation_client,
        user_id=conversation_test_data.member_user_id,
        tenant_id=conversation_test_data.tenant_id,
    )
    conversation_id = UUID(
        (
            await _create_conversation(
                conversation_client,
                knowledge_base_ids=[conversation_test_data.member_knowledge_base_id],
            )
        )["id"]
    )
    fake = FakeAnswerStreamClient(
        events=[
            _completed(
                trace_id="feedback-trace",
                answer="Answer [E1]",
                citations=[
                    _evidence(
                        document_id=conversation_test_data.ready_document_id,
                        chunk_id=conversation_test_data.ready_chunk_id,
                    )
                ],
            )
        ]
    )
    _override_answer_client(fake)
    stream_response = await conversation_client.post(
        f"/api/v1/conversations/{conversation_id}/messages:stream",
        headers={"X-Trace-Id": "feedback-trace"},
        json={"query": "policy"},
    )
    assistant_message_id = _parse_sse(stream_response.text)[-1][1]["message_id"]

    submit = await conversation_client.post(
        f"/api/v1/messages/{assistant_message_id}/feedback",
        json={"rating": "helpful", "reason": "  precise  "},
    )
    overwrite = await conversation_client.post(
        f"/api/v1/messages/{assistant_message_id}/feedback",
        json={"rating": "not_helpful"},
    )

    assert submit.status_code == 200
    assert submit.json()["rating"] == "helpful"
    assert submit.json()["reason"] == "precise"
    assert overwrite.status_code == 200
    assert overwrite.json()["rating"] == "not_helpful"
    assert overwrite.json()["reason"] is None
    assert overwrite.json()["id"] == submit.json()["id"]

    async with AsyncSessionLocal() as session:
        feedback_rows = list(
            (
                await session.scalars(
                    select(MessageFeedback).where(
                        MessageFeedback.tenant_id == conversation_test_data.tenant_id,
                        MessageFeedback.message_id == UUID(assistant_message_id),
                        MessageFeedback.user_id == conversation_test_data.member_user_id,
                    )
                )
            ).all()
        )
    assert len(feedback_rows) == 1
    assert feedback_rows[0].rating.value == "not_helpful"
    assert feedback_rows[0].reason is None

    # Feedback on a user message is rejected.
    async with AsyncSessionLocal() as session:
        user_message_id = await session.scalar(
            select(Message.id).where(
                Message.tenant_id == conversation_test_data.tenant_id,
                Message.conversation_id == conversation_id,
                Message.role == MessageRole.USER,
            )
        )
    assert user_message_id is not None
    user_feedback = await conversation_client.post(
        f"/api/v1/messages/{user_message_id}/feedback", json={"rating": "helpful"}
    )
    assert user_feedback.status_code == 422

    # Another user cannot see or feed back on the message.
    _authenticate(
        conversation_client,
        user_id=conversation_test_data.admin_user_id,
        tenant_id=conversation_test_data.tenant_id,
    )
    hidden_feedback = await conversation_client.post(
        f"/api/v1/messages/{assistant_message_id}/feedback", json={"rating": "helpful"}
    )
    assert hidden_feedback.status_code == 404


@pytest.mark.asyncio
async def test_client_disconnect_finalizes_cancelled(
    conversation_test_data: ConversationTestData,
) -> None:
    data = conversation_test_data
    conversation_id = uuid4()
    async with AsyncSessionLocal() as session:
        conversation = Conversation(
            id=conversation_id,
            tenant_id=data.tenant_id,
            created_by_user_id=data.member_user_id,
            knowledge_base_scope=[str(data.member_knowledge_base_id)],
        )
        session.add(conversation)
        await session.flush()
        rag_run = RagRun(
            tenant_id=data.tenant_id,
            conversation_id=conversation_id,
            knowledge_base_scope=[str(data.member_knowledge_base_id)],
        )
        session.add(rag_run)
        await session.flush()
        assistant = Message(
            tenant_id=data.tenant_id,
            conversation_id=conversation_id,
            ordinal=0,
            role=MessageRole.ASSISTANT,
            content="",
            status=MessageStatus.STREAMING,
            trace_id="disconnect-trace",
            rag_run_id=rag_run.id,
        )
        session.add(assistant)
        await session.flush()
        assistant_id = assistant.id
        rag_run_id = rag_run.id
        await session.commit()

    class DisconnectedRequest:
        def __init__(self) -> None:
            self.calls = 0

        async def is_disconnected(self) -> bool:
            self.calls += 1
            return self.calls > 1

    class SlowClient:
        def __init__(self) -> None:
            self.closed = False

        async def stream_answer(self, **kwargs: object):  # type: ignore[no-untyped-def]
            try:
                yield AnswerStreamEvent("status", InternalStatusData(stage="retrieving"))
                await asyncio.Event().wait()
            finally:
                self.closed = True

    client = SlowClient()
    chunks: list[str] = []
    async for chunk in stream_answer_events(
        tenant_id=data.tenant_id,
        user_id=data.member_user_id,
        role_codes=(),
        security_level=1,
        trace_id="disconnect-trace",
        conversation_id=conversation_id,
        allowed_scope=[data.member_knowledge_base_id],
        history=[],
        query="policy",
        assistant_message_id=assistant_id,
        rag_run_id=rag_run_id,
        settings=get_settings(),
        client_factory=lambda: client,
        request=DisconnectedRequest(),
    ):
        chunks.append(chunk)

    assert len(chunks) == 1
    assert client.closed is True

    async with AsyncSessionLocal() as session:
        assistant = await session.get(Message, assistant_id)
        run = await session.get(RagRun, rag_run_id)
    assert assistant is not None
    assert assistant.status is MessageStatus.CANCELLED
    assert run is not None


@pytest.mark.asyncio
async def test_cancelled_error_shield_finalizes_cancelled(
    conversation_test_data: ConversationTestData,
) -> None:
    """A CancelledError (from the middleware cancel scope) still persists cancelled."""
    data = conversation_test_data
    conversation_id = uuid4()
    async with AsyncSessionLocal() as session:
        conversation = Conversation(
            id=conversation_id,
            tenant_id=data.tenant_id,
            created_by_user_id=data.member_user_id,
            knowledge_base_scope=[str(data.member_knowledge_base_id)],
        )
        session.add(conversation)
        await session.flush()
        rag_run = RagRun(
            tenant_id=data.tenant_id,
            conversation_id=conversation_id,
            knowledge_base_scope=[str(data.member_knowledge_base_id)],
        )
        session.add(rag_run)
        await session.flush()
        assistant = Message(
            tenant_id=data.tenant_id,
            conversation_id=conversation_id,
            ordinal=0,
            role=MessageRole.ASSISTANT,
            content="",
            status=MessageStatus.STREAMING,
            trace_id="shield-trace",
            rag_run_id=rag_run.id,
        )
        session.add(assistant)
        await session.flush()
        assistant_id = assistant.id
        rag_run_id = rag_run.id
        await session.commit()

    class NeverDisconnectedRequest:
        async def is_disconnected(self) -> bool:
            return False

    class SlowClient:
        async def stream_answer(self, **kwargs: object):  # type: ignore[no-untyped-def]
            yield AnswerStreamEvent("status", InternalStatusData(stage="retrieving"))
            await asyncio.Event().wait()

    generator = stream_answer_events(
        tenant_id=data.tenant_id,
        user_id=data.member_user_id,
        role_codes=(),
        security_level=1,
        trace_id="shield-trace",
        conversation_id=conversation_id,
        allowed_scope=[data.member_knowledge_base_id],
        history=[],
        query="policy",
        assistant_message_id=assistant_id,
        rag_run_id=rag_run_id,
        settings=get_settings(),
        client_factory=lambda: SlowClient(),
        request=NeverDisconnectedRequest(),
    )
    await generator.__anext__()

    with pytest.raises(asyncio.CancelledError):
        await generator.athrow(asyncio.CancelledError())

    async with AsyncSessionLocal() as session:
        assistant = await session.get(Message, assistant_id)
    assert assistant is not None
    assert assistant.status is MessageStatus.CANCELLED


@pytest.mark.asyncio
async def test_get_detail_self_heals_orphan_streaming_message(
    conversation_client: AsyncClient, conversation_test_data: ConversationTestData
) -> None:
    data = conversation_test_data
    _authenticate(conversation_client, user_id=data.member_user_id, tenant_id=data.tenant_id)
    conversation_id = UUID((await _create_conversation(conversation_client))["id"])

    async with AsyncSessionLocal() as session:
        session.add(
            Message(
                tenant_id=data.tenant_id,
                conversation_id=conversation_id,
                ordinal=0,
                role=MessageRole.ASSISTANT,
                content="",
                status=MessageStatus.STREAMING,
                trace_id="orphan-trace",
                created_at=datetime.now(UTC) - timedelta(minutes=11),
            )
        )
        await session.commit()

    response = await conversation_client.get(f"/api/v1/conversations/{conversation_id}")

    assert response.status_code == 200
    assistant = next(
        message for message in response.json()["messages"] if message["role"] == "assistant"
    )
    assert assistant["status"] == "cancelled"

    async with AsyncSessionLocal() as session:
        persisted = await session.scalar(
            select(Message).where(
                Message.tenant_id == data.tenant_id,
                Message.conversation_id == conversation_id,
                Message.role == MessageRole.ASSISTANT,
            )
        )
    assert persisted is not None
    assert persisted.status is MessageStatus.CANCELLED


@pytest.mark.asyncio
async def test_delete_conversation_archives_and_hides(
    conversation_client: AsyncClient, conversation_test_data: ConversationTestData
) -> None:
    data = conversation_test_data
    _authenticate(conversation_client, user_id=data.member_user_id, tenant_id=data.tenant_id)
    conversation_a = await _create_conversation(conversation_client)
    conversation_b = await _create_conversation(conversation_client)
    conversation_a_id = conversation_a["id"]

    # A same-tenant non-owner cannot delete.
    _authenticate(conversation_client, user_id=data.admin_user_id, tenant_id=data.tenant_id)
    assert (
        await conversation_client.delete(f"/api/v1/conversations/{conversation_a_id}")
    ).status_code == 404

    # A cross-tenant user cannot delete.
    _authenticate(
        conversation_client, user_id=data.other_tenant_user_id, tenant_id=data.other_tenant_id
    )
    assert (
        await conversation_client.delete(f"/api/v1/conversations/{conversation_a_id}")
    ).status_code == 404

    # The owner deletes (archives) successfully.
    _authenticate(conversation_client, user_id=data.member_user_id, tenant_id=data.tenant_id)
    assert (
        await conversation_client.delete(f"/api/v1/conversations/{conversation_a_id}")
    ).status_code == 204

    list_response = await conversation_client.get("/api/v1/conversations")
    assert list_response.status_code == 200
    listed_ids = [item["id"] for item in list_response.json()["items"]]
    assert conversation_a_id not in listed_ids
    assert conversation_b["id"] in listed_ids

    assert (
        await conversation_client.get(f"/api/v1/conversations/{conversation_a_id}")
    ).status_code == 404
    assert (
        await conversation_client.delete(f"/api/v1/conversations/{conversation_a_id}")
    ).status_code == 404
    assert (
        await conversation_client.post(
            f"/api/v1/conversations/{conversation_a_id}/messages:stream", json={"query": "hi"}
        )
    ).status_code == 404


@pytest.mark.asyncio
async def test_feedback_on_archived_conversation_returns_404(
    conversation_client: AsyncClient, conversation_test_data: ConversationTestData
) -> None:
    data = conversation_test_data
    _authenticate(conversation_client, user_id=data.member_user_id, tenant_id=data.tenant_id)
    conversation_id = UUID((await _create_conversation(conversation_client))["id"])

    fake = FakeAnswerStreamClient(
        events=[
            _completed(
                trace_id="feedback-archive-trace",
                answer="Answer [E1]",
                citations=[
                    _evidence(document_id=data.ready_document_id, chunk_id=data.ready_chunk_id)
                ],
            )
        ]
    )
    _override_answer_client(fake)
    stream_response = await conversation_client.post(
        f"/api/v1/conversations/{conversation_id}/messages:stream",
        headers={"X-Trace-Id": "feedback-archive-trace"},
        json={"query": "policy"},
    )
    assistant_message_id = _parse_sse(stream_response.text)[-1][1]["message_id"]

    assert (
        await conversation_client.delete(f"/api/v1/conversations/{conversation_id}")
    ).status_code == 204

    feedback_response = await conversation_client.post(
        f"/api/v1/messages/{assistant_message_id}/feedback", json={"rating": "helpful"}
    )
    assert feedback_response.status_code == 404


@pytest.mark.asyncio
async def test_stream_actor_security_level_admin_forced_to_3(
    conversation_client: AsyncClient, conversation_test_data: ConversationTestData
) -> None:
    _authenticate(
        conversation_client,
        user_id=conversation_test_data.admin_user_id,
        tenant_id=conversation_test_data.tenant_id,
    )
    conversation_id = UUID(
        (
            await _create_conversation(
                conversation_client,
                knowledge_base_ids=[conversation_test_data.member_knowledge_base_id],
            )
        )["id"]
    )
    fake = FakeAnswerStreamClient(
        events=[
            _completed(
                trace_id="admin-sec-trace",
                answer="Answer [E1]",
                citations=[
                    _evidence(
                        document_id=conversation_test_data.ready_document_id,
                        chunk_id=conversation_test_data.ready_chunk_id,
                    )
                ],
            )
        ]
    )
    _override_answer_client(fake)

    response = await conversation_client.post(
        f"/api/v1/conversations/{conversation_id}/messages:stream",
        headers={"X-Trace-Id": "admin-sec-trace"},
        json={"query": "policy"},
    )

    assert response.status_code == 200
    assert fake.calls[0]["actor_security_level"] == 3
