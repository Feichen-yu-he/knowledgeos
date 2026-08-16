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


class KeywordClient:
    def __init__(self) -> None:
        self.started = False
        self.stopped = False

    async def startup(self) -> None:
        self.started = True

    async def shutdown(self) -> None:
        self.stopped = True


class Answers:
    """Startup-time stand-in for the answers pipeline (provider + reranker warmup)."""

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.warmed = False

    async def warmup(self) -> None:
        if self.fail:
            raise RetrievalError("configuration_invalid", "Answers warmup failed")
        self.warmed = True


def settings() -> Settings:
    return Settings(rag_internal_service_token="test")


def make_app(**overrides: object) -> object:
    keyword_client = KeywordClient()
    answers = Answers()
    service = VectorRetrievalService(settings(), embedder=Embedder(), qdrant=Searcher())
    app = create_app(
        settings(),
        qdrant=Qdrant(),
        retrieval_service=service,
        keyword_client=keyword_client,
        answers_service=answers,
        **overrides,
    )
    return app, keyword_client, answers


def test_application_only_becomes_ready_after_validation_and_all_warmups() -> None:
    app, keyword_client, answers = make_app()
    service = app.state.retrieval_service

    with TestClient(app) as client:
        assert app.state.qdrant.validated is True
        assert service.embedder.warmed is True
        assert keyword_client.started is True
        assert answers.warmed is True
        assert client.get("/openapi.json").status_code == 200
    assert keyword_client.stopped is True


def test_application_startup_fails_when_embedding_warmup_fails() -> None:
    service = VectorRetrievalService(settings(), embedder=Embedder(fail=True), qdrant=Searcher())
    app = create_app(
        settings(),
        qdrant=Qdrant(),
        retrieval_service=service,
        keyword_client=KeywordClient(),
        answers_service=Answers(),
    )

    with pytest.raises(RetrievalError, match="Warmup failed"):
        with TestClient(app):
            pass


def test_application_startup_fails_when_answers_warmup_fails() -> None:
    app, _, _ = make_app()
    app.state.answers_service = Answers(fail=True)

    with pytest.raises(RetrievalError, match="Answers warmup failed"):
        with TestClient(app):
            pass
