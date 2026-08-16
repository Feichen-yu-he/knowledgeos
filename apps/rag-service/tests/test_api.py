from __future__ import annotations

import logging

import httpx
import pytest

from api.schemas import EvidenceChunk
from tests.conftest import FakeRetrievalService, valid_body


@pytest.mark.asyncio
async def test_internal_token_is_required_and_rejects_wrong_value(app, ids) -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post("/internal/v1/retrievals/vector-search", json=valid_body(ids))
        assert response.status_code == 401
        assert (
            await client.post(
                "/internal/v1/retrievals/vector-search",
                json=valid_body(ids),
                headers={"X-KnowledgeOS-Internal-Token": "wrong"},
            )
        ).status_code == 401


@pytest.mark.asyncio
async def test_empty_scope_returns_empty_without_invoking_retrieval(app, ids) -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/internal/v1/retrievals/vector-search",
            json=valid_body(ids, knowledge_base_ids=[]),
            headers={"X-KnowledgeOS-Internal-Token": "test-internal-token"},
        )
    assert response.status_code == 200
    assert response.json() == {
        "trace_id": "trace-123",
        "results": [],
        "outcome": "empty",
    }
    assert app.state.retrieval_service.calls == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "value"),
    [("query", "   "), ("query", "x" * 2001), ("top_k", 0), ("top_k", 21)],
)
async def test_query_and_top_k_bounds_are_enforced(app, ids, field: str, value: object) -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/internal/v1/retrievals/vector-search",
            json=valid_body(ids, **{field: value}),
            headers={"X-KnowledgeOS-Internal-Token": "test-internal-token"},
        )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_response_is_limited_to_evidence_contract_and_logs_are_safe(app, ids, caplog) -> None:
    app.state.retrieval_service = FakeRetrievalService(
        [
            EvidenceChunk(
                chunk_id=ids["chunk"],
                document_id=ids["document"],
                knowledge_base_id=ids["knowledge_base"],
                score=0.99,
                content="approved content",
                title=None,
                section_path=[],
                page_number=None,
                ordinal=0,
                document_version=1,
                source_type="upload",
                mime_type="application/pdf",
                content_hash="a" * 64,
                embedding_model_version="bge-m3-v1",
            )
        ]
    )
    secret_query = "do-not-log-the-complete-query"
    caplog.set_level(logging.INFO)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/internal/v1/retrievals/vector-search",
            json=valid_body(ids, query=secret_query),
            headers={
                "X-KnowledgeOS-Internal-Token": "test-internal-token",
                "Cookie": "session=must-not-log",
                "Authorization": "Bearer must-not-log",
            },
        )
    assert response.status_code == 200
    assert set(response.json()["results"][0]) == set(EvidenceChunk.model_fields)
    assert response.json()["outcome"] == "success"
    logged = caplog.text
    assert secret_query not in logged
    assert "test-internal-token" not in logged
    assert "must-not-log" not in logged
