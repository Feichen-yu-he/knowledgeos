from __future__ import annotations

import json
import logging

import httpx
import pytest

from api.schemas import (
    AnswerEvidence,
    CompletedData,
    DeltaData,
    ErrorData,
    RefusalData,
    StatisticsData,
    StatusData,
)
from core.errors import RetrievalError

ANSWERS_PATH = "/internal/v1/answers:stream"


class FakeAnswersService:
    """Route-level fake: replays scripted events, optionally raising like the real pipeline."""

    def __init__(self, events: list[tuple[str, object]] | None = None, *, error: str | None = None):
        self.events = events or []
        self.error = error

    async def run(self, request: object, emit) -> None:
        for name, data in self.events:
            await emit(name, data)
        if self.error:
            raise RetrievalError(self.error, "fake pipeline failure")


def parse_sse(text: str) -> list[tuple[str | None, dict]]:
    events: list[tuple[str | None, dict]] = []
    for block in text.strip().split("\n\n"):
        if not block:
            continue
        name: str | None = None
        data: dict | None = None
        for line in block.split("\n"):
            if line.startswith("event: "):
                name = line[len("event: ") :]
            elif line.startswith("data: "):
                data = json.loads(line[len("data: ") :])
        events.append((name, data or {}))
    return events


def answers_body(ids: dict, **overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "trace_id": "trace-answers-1",
        "actor": {
            "user_id": str(ids["user"]),
            "tenant_id": str(ids["tenant"]),
            "role_codes": ["employee"],
        },
        "knowledge_base_ids": [str(ids["knowledge_base"])],
        "query": "设备有哪些告警？",
        "history": [],
        "retrieval_config_version": "v2",
    }
    body.update(overrides)
    return body


def install_fake(app, events: list[tuple[str, object]], *, error: str | None = None) -> None:
    app.state.answers_service = FakeAnswersService(events, error=error)


@pytest.mark.asyncio
async def test_internal_token_is_required(app, ids) -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(ANSWERS_PATH, json=answers_body(ids))
        assert response.status_code == 401
        response = await client.post(
            ANSWERS_PATH,
            json=answers_body(ids),
            headers={"X-KnowledgeOS-Internal-Token": "wrong"},
        )
        assert response.status_code == 401


@pytest.mark.asyncio
async def test_unknown_retrieval_config_version_is_rejected(app, ids) -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            ANSWERS_PATH,
            json=answers_body(ids, retrieval_config_version="v99"),
            headers={"X-KnowledgeOS-Internal-Token": "test-internal-token"},
        )
    assert response.status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("query", "   "),
        ("query", "x" * 2001),
        ("retrieval_config_version", ""),
        ("history", [{"role": "user", "content": "m"}] * 9),
    ],
)
async def test_contract_bounds_are_enforced(app, ids, field: str, value: object) -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            ANSWERS_PATH,
            json=answers_body(ids, **{field: value}),
            headers={"X-KnowledgeOS-Internal-Token": "test-internal-token"},
        )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_sse_framing_and_terminal_completed_event(app, ids) -> None:
    completed = CompletedData(
        result_type="answered",
        answer="结论 [E1]。",
        citations=[
            AnswerEvidence(
                evidence_id="E1",
                document_id=ids["document"],
                chunk_id=ids["chunk"],
                document_version=1,
                section_path=["第二章"],
                page_number=12,
            )
        ],
        trace_id="trace-answers-1",
        statistics=StatisticsData(
            knowledge_base_count=1,
            keyword_candidate_count=3,
            vector_candidate_count=4,
            fused_candidate_count=5,
            reranked_candidate_count=6,
            context_evidence_count=2,
        ),
    )
    install_fake(
        app,
        [
            ("status", StatusData(stage="retrieving")),
            ("delta", DeltaData(text="结论 ")),
            ("delta", DeltaData(text="[E1]。")),
            ("completed", completed),
        ],
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            ANSWERS_PATH,
            json=answers_body(ids),
            headers={"X-KnowledgeOS-Internal-Token": "test-internal-token"},
        )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = parse_sse(response.text)
    assert [name for name, _ in events] == ["status", "delta", "delta", "completed"]
    assert response.text.startswith("event: status\ndata: ")
    terminal = events[-1][1]
    assert set(terminal) == {
        "result_type",
        "answer",
        "citations",
        "trace_id",
        "statistics",
        "degradation_reasons",
    }
    assert set(terminal["statistics"]) == {
        "knowledge_base_count",
        "keyword_candidate_count",
        "vector_candidate_count",
        "fused_candidate_count",
        "reranked_candidate_count",
        "context_evidence_count",
    }
    assert set(terminal["citations"][0]) == {
        "evidence_id",
        "document_id",
        "chunk_id",
        "document_version",
        "section_path",
        "page_number",
    }


@pytest.mark.asyncio
async def test_refusal_event_contract(app, ids) -> None:
    install_fake(
        app,
        [
            (
                "refusal",
                RefusalData(
                    result_type="refused_no_evidence",
                    message="无有效资料",
                    trace_id="trace-answers-1",
                ),
            )
        ],
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            ANSWERS_PATH,
            json=answers_body(ids, knowledge_base_ids=[]),
            headers={"X-KnowledgeOS-Internal-Token": "test-internal-token"},
        )
    events = parse_sse(response.text)
    assert [name for name, _ in events] == ["refusal"]
    assert set(events[0][1]) == {"result_type", "message", "trace_id"}


@pytest.mark.asyncio
async def test_pipeline_error_is_mapped_to_safe_error_event(app, ids) -> None:
    install_fake(app, [], error="qdrant_failed")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            ANSWERS_PATH,
            json=answers_body(ids),
            headers={"X-KnowledgeOS-Internal-Token": "test-internal-token"},
        )
    events = parse_sse(response.text)
    assert [name for name, _ in events] == ["error"]
    error = ErrorData.model_validate(events[0][1])
    assert error.code == "qdrant_failed"
    assert "内部错误" in error.message
    assert error.trace_id == "trace-answers-1"


@pytest.mark.asyncio
async def test_stream_logs_are_safe(app, ids, caplog) -> None:
    secret_query = "do-not-log-this-complete-query"
    install_fake(
        app,
        [
            (
                "refusal",
                RefusalData(
                    result_type="refused_no_scope",
                    message="无范围",
                    trace_id="trace-answers-1",
                ),
            )
        ],
        error="qdrant_failed",
    )
    caplog.set_level(logging.WARNING)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            ANSWERS_PATH,
            json=answers_body(ids, query=secret_query),
            headers={
                "X-KnowledgeOS-Internal-Token": "test-internal-token",
                "Cookie": "session=must-not-log",
            },
        )
    assert response.status_code == 200
    logged = caplog.text
    assert secret_query not in logged
    assert "must-not-log" not in logged
    assert "test-internal-token" not in logged
