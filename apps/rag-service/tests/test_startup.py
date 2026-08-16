from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.config import Settings
from core.errors import RetrievalError
from main import create_app
from retrieval.service import VectorRetrievalService


class Qdrant:
    def __init__(self) -> None:
        self.validated = False

    async def validate_collection(self) -> None:
        self.validated = True


class Embedder:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.warmed = False

    def warmup(self) -> None:
        if self.fail:
            raise RetrievalError("embedding_failed", "Warmup failed")
        self.warmed = True

    def embed_query(self, _query: str) -> list[float]:
        return [0.25] * 1024


class Searcher:
    async def search(self, **_kwargs: object) -> tuple[list[object], float]:
        return [], 0.0


def settings() -> Settings:
    return Settings(rag_internal_service_token="test")


def test_application_only_becomes_ready_after_collection_validation_and_warmup() -> None:
    qdrant = Qdrant()
    embedder = Embedder()
    service = VectorRetrievalService(settings(), embedder=embedder, qdrant=Searcher())
    app = create_app(settings(), qdrant=qdrant, retrieval_service=service)

    with TestClient(app) as client:
        assert qdrant.validated is True
        assert embedder.warmed is True
        assert client.get("/openapi.json").status_code == 200


def test_application_startup_fails_when_embedding_warmup_fails() -> None:
    service = VectorRetrievalService(settings(), embedder=Embedder(fail=True), qdrant=Searcher())
    app = create_app(settings(), qdrant=Qdrant(), retrieval_service=service)

    with pytest.raises(RetrievalError, match="Warmup failed"):
        with TestClient(app):
            pass
