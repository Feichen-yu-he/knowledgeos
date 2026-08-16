from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

import pytest

from api.schemas import EvidenceChunk
from core.config import Settings
from main import create_app
from retrieval.service import RetrievalExecution


@dataclass
class FakeRetrievalService:
    results: list[EvidenceChunk]
    calls: int = 0

    async def retrieve(self, _request: object) -> RetrievalExecution:
        self.calls += 1
        return RetrievalExecution(
            results=self.results,
            embedding_ms=1.5,
            qdrant_ms=2.5,
            candidate_result_count=len(self.results),
            outcome="success" if self.results else "empty",
        )


@pytest.fixture
def settings() -> Settings:
    return Settings(rag_internal_service_token="test-internal-token")


@pytest.fixture
def app(settings: Settings):
    service = FakeRetrievalService([])
    return create_app(settings, retrieval_service=service, validate_collection_on_startup=False)


@pytest.fixture
def ids() -> dict[str, UUID]:
    from uuid import uuid4

    return {name: uuid4() for name in ("user", "tenant", "knowledge_base", "document", "chunk")}


def valid_body(ids: dict[str, UUID], **overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "trace_id": "trace-123",
        "actor": {
            "user_id": str(ids["user"]),
            "tenant_id": str(ids["tenant"]),
            "role_codes": ["employee"],
        },
        "knowledge_base_ids": [str(ids["knowledge_base"])],
        "query": "what is the policy?",
        "top_k": 8,
    }
    body.update(overrides)
    return body
