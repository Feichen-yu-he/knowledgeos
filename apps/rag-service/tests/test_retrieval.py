from __future__ import annotations

from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from api.schemas import Actor, RetrievalRequest
from core.config import Settings
from retrieval.service import VectorRetrievalService, map_safe_point


class Embedder:
    def __init__(self) -> None:
        self.calls = 0

    def embed_query(self, _query: str) -> list[float]:
        self.calls += 1
        return [0.1] * 1024


class Searcher:
    def __init__(self, points: list[object] | None = None) -> None:
        self.calls = 0
        self.points = points or []

    async def search(self, **_kwargs: object) -> tuple[list[object], float]:
        self.calls += 1
        return self.points, 2.0


def make_request(tenant_id: UUID, knowledge_base_ids: list[UUID]) -> RetrievalRequest:
    return RetrievalRequest(
        trace_id="trace",
        actor=Actor(user_id=uuid4(), tenant_id=tenant_id, role_codes=[]),
        knowledge_base_ids=knowledge_base_ids,
        query="query",
        top_k=8,
    )


def safe_payload(tenant_id: UUID, knowledge_base_id: UUID) -> dict[str, object]:
    return {
        "tenant_id": str(tenant_id),
        "knowledge_base_id": str(knowledge_base_id),
        "document_id": str(uuid4()),
        "chunk_id": str(uuid4()),
        "document_status": "ready",
        "embedding_model_version": "bge-m3-v1",
        "content": "content",
        "document_version": 1,
        "source_type": "upload",
        "mime_type": "text/plain",
        "content_hash": "a" * 64,
        "ordinal": 0,
        "title": "title",
        "section_path": ["section"],
        "page_number": 1,
    }


@pytest.mark.asyncio
async def test_empty_knowledge_base_scope_does_not_embed_or_query_qdrant() -> None:
    embedder, searcher = Embedder(), Searcher()
    service = VectorRetrievalService(
        Settings(rag_internal_service_token="test"), embedder=embedder, qdrant=searcher
    )
    execution = await service.retrieve(make_request(uuid4(), []))
    assert execution.results == []
    assert execution.outcome == "empty_scope"
    assert embedder.calls == 0 and searcher.calls == 0


def test_unsafe_or_incomplete_qdrant_payloads_are_discarded() -> None:
    tenant_id, knowledge_base_id = uuid4(), uuid4()
    payload = safe_payload(tenant_id, knowledge_base_id)
    point = SimpleNamespace(payload=payload, score=0.8)
    assert (
        map_safe_point(
            point,
            tenant_id=tenant_id,
            allowed_knowledge_bases={knowledge_base_id},
            embedding_model_version="bge-m3-v1",
            security_level=3,
        )
        is not None
    )
    for mutation in (
        lambda value: value.pop("content"),
        lambda value: value.update(tenant_id=str(uuid4())),
        lambda value: value.update(knowledge_base_id=str(uuid4())),
        lambda value: value.update(document_status="processing"),
        lambda value: value.update(embedding_model_version="old"),
    ):
        mutated = dict(payload)
        mutation(mutated)
        assert (
            map_safe_point(
                SimpleNamespace(payload=mutated, score=0.8),
                tenant_id=tenant_id,
                allowed_knowledge_bases={knowledge_base_id},
                embedding_model_version="bge-m3-v1",
                security_level=3,
            )
            is None
        )


def test_high_security_level_document_is_dropped_for_low_level_actor() -> None:
    tenant_id, knowledge_base_id = uuid4(), uuid4()
    payload = safe_payload(tenant_id, knowledge_base_id)
    payload["security_level"] = 2
    point = SimpleNamespace(payload=payload, score=0.8)
    assert (
        map_safe_point(
            point,
            tenant_id=tenant_id,
            allowed_knowledge_bases={knowledge_base_id},
            embedding_model_version="bge-m3-v1",
            security_level=1,
        )
        is None
    )


def test_missing_security_level_is_treated_as_level_1() -> None:
    tenant_id, knowledge_base_id = uuid4(), uuid4()
    point = SimpleNamespace(payload=safe_payload(tenant_id, knowledge_base_id), score=0.8)
    # A level-1 actor can read the legacy point (treated as level 1)...
    assert (
        map_safe_point(
            point,
            tenant_id=tenant_id,
            allowed_knowledge_bases={knowledge_base_id},
            embedding_model_version="bge-m3-v1",
            security_level=1,
        )
        is not None
    )
    # ...but a level-0 (public) actor cannot.
    assert (
        map_safe_point(
            point,
            tenant_id=tenant_id,
            allowed_knowledge_bases={knowledge_base_id},
            embedding_model_version="bge-m3-v1",
            security_level=0,
        )
        is None
    )


def test_admin_level_3_retrieves_everything() -> None:
    tenant_id, knowledge_base_id = uuid4(), uuid4()
    payload = safe_payload(tenant_id, knowledge_base_id)
    payload["security_level"] = 3
    point = SimpleNamespace(payload=payload, score=0.8)
    assert (
        map_safe_point(
            point,
            tenant_id=tenant_id,
            allowed_knowledge_bases={knowledge_base_id},
            embedding_model_version="bge-m3-v1",
            security_level=3,
        )
        is not None
    )


@pytest.mark.asyncio
async def test_authorized_results_are_score_descending_and_match_exact_contract() -> None:
    tenant_id, knowledge_base_id = uuid4(), uuid4()
    points = [
        SimpleNamespace(payload=safe_payload(tenant_id, knowledge_base_id), score=0.5499),
        SimpleNamespace(payload=safe_payload(tenant_id, knowledge_base_id), score=0.2),
        SimpleNamespace(payload=safe_payload(tenant_id, knowledge_base_id), score=0.9),
    ]
    service = VectorRetrievalService(
        Settings(rag_internal_service_token="test"), embedder=Embedder(), qdrant=Searcher(points)
    )
    execution = await service.retrieve(make_request(tenant_id, [knowledge_base_id]))
    assert [result.score for result in execution.results] == [0.9, 0.5499, 0.2]
    assert execution.candidate_result_count == 3
    assert execution.outcome == "success"
    assert set(execution.results[0].model_dump()) == {
        "chunk_id",
        "document_id",
        "knowledge_base_id",
        "score",
        "content",
        "title",
        "section_path",
        "page_number",
        "ordinal",
        "document_version",
        "source_type",
        "mime_type",
        "content_hash",
        "embedding_model_version",
    }


@pytest.mark.asyncio
async def test_rag_does_not_apply_an_api_score_threshold(monkeypatch: pytest.MonkeyPatch) -> None:
    tenant_id, knowledge_base_id = uuid4(), uuid4()
    monkeypatch.setenv("RETRIEVAL_MIN_SCORE", "0.99")
    points = [
        SimpleNamespace(payload=safe_payload(tenant_id, knowledge_base_id), score=0.54),
        SimpleNamespace(payload=safe_payload(tenant_id, knowledge_base_id), score=0.1),
    ]
    service = VectorRetrievalService(
        Settings(rag_internal_service_token="test"), embedder=Embedder(), qdrant=Searcher(points)
    )

    execution = await service.retrieve(make_request(tenant_id, [knowledge_base_id]))

    assert [result.score for result in execution.results] == [0.54, 0.1]
    assert execution.candidate_result_count == 2
    assert execution.outcome == "success"


@pytest.mark.asyncio
async def test_authorization_filtering_never_expands_the_backend_scope() -> None:
    tenant_id, knowledge_base_id = uuid4(), uuid4()
    unauthorized = SimpleNamespace(payload=safe_payload(uuid4(), knowledge_base_id), score=0.99)
    authorized = SimpleNamespace(payload=safe_payload(tenant_id, knowledge_base_id), score=0.2)
    service = VectorRetrievalService(
        Settings(rag_internal_service_token="test"),
        embedder=Embedder(),
        qdrant=Searcher([unauthorized, authorized]),
    )

    execution = await service.retrieve(make_request(tenant_id, [knowledge_base_id]))

    assert [result.score for result in execution.results] == [0.2]
    assert execution.candidate_result_count == 2
    assert execution.outcome == "success"


@pytest.mark.asyncio
async def test_unsafe_payloads_produce_an_empty_candidate_outcome() -> None:
    tenant_id, knowledge_base_id = uuid4(), uuid4()
    unsafe_tenant = SimpleNamespace(payload=safe_payload(uuid4(), knowledge_base_id), score=0.9)
    unsafe_status_payload = safe_payload(tenant_id, knowledge_base_id)
    unsafe_status_payload["document_status"] = "processing"
    unsafe_status = SimpleNamespace(payload=unsafe_status_payload, score=0.8)
    service = VectorRetrievalService(
        Settings(rag_internal_service_token="test"),
        embedder=Embedder(),
        qdrant=Searcher([unsafe_tenant, unsafe_status]),
    )

    execution = await service.retrieve(make_request(tenant_id, [knowledge_base_id]))

    assert execution.results == []
    assert execution.candidate_result_count == 2
    assert execution.outcome == "empty"
