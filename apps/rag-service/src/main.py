"""KnowledgeOS internal, authorized retrieval and answer-stream service."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from answering.llm import ChatProvider
from answering.service import AnswersService
from api.routes import router
from clients.postgres_keyword import KeywordDatabaseClient
from clients.qdrant import QdrantVectorClient
from core.config import Settings, get_settings
from core.errors import RetrievalError
from core.logging import configure_logging
from embedding.bge_m3 import BgeM3QueryEmbedder
from retrieval.keyword import KeywordRetrievalService
from retrieval.reranker import BgeCrossEncoderReranker, Reranker
from retrieval.service import VectorRetrievalService
from retrieval.tokenization import warm_tokenization


def create_app(
    settings: Settings | None = None,
    *,
    retrieval_service: VectorRetrievalService | None = None,
    answers_service: AnswersService | None = None,
    qdrant: QdrantVectorClient | None = None,
    embedder: BgeM3QueryEmbedder | None = None,
    keyword_client: KeywordDatabaseClient | None = None,
    reranker: Reranker | None = None,
    chat_provider: ChatProvider | None = None,
    validate_collection_on_startup: bool = True,
) -> FastAPI:
    """Create an app that validates Qdrant and warms models before accepting traffic."""
    active_settings = settings or get_settings()
    active_qdrant = qdrant or QdrantVectorClient(active_settings)
    active_retrieval_service = retrieval_service or VectorRetrievalService(
        active_settings, embedder=embedder, qdrant=active_qdrant
    )
    active_keyword_client = keyword_client or KeywordDatabaseClient(active_settings)
    active_answers_service = answers_service or AnswersService(
        active_settings,
        vector_retriever=active_retrieval_service,
        keyword_retriever=KeywordRetrievalService(active_settings, db_client=active_keyword_client),
        reranker=reranker or BgeCrossEncoderReranker(active_settings),
        provider=chat_provider,
        keyword_db_client=active_keyword_client,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging(active_settings.log_level)
        if not active_settings.rag_internal_service_token.get_secret_value():
            raise RetrievalError(
                "configuration_invalid", "RAG_INTERNAL_SERVICE_TOKEN must be configured"
            )
        if validate_collection_on_startup:
            await app.state.qdrant.validate_collection()
        warm_tokenization()
        await app.state.retrieval_service.warmup()
        await app.state.keyword_client.startup()
        await app.state.answers_service.warmup()
        try:
            yield
        finally:
            await app.state.keyword_client.shutdown()

    app = FastAPI(
        title=active_settings.app_name,
        version=active_settings.app_version,
        description=(
            "Internal authorized hybrid retrieval and citation-grounded answer "
            "stream for KnowledgeOS."
        ),
        docs_url="/docs" if active_settings.docs_enabled else None,
        redoc_url=None,
        openapi_url="/openapi.json" if active_settings.docs_enabled else None,
        lifespan=lifespan,
    )
    app.state.settings = active_settings
    app.state.qdrant = active_qdrant
    app.state.retrieval_service = active_retrieval_service
    app.state.keyword_client = active_keyword_client
    app.state.answers_service = active_answers_service
    app.include_router(router)
    return app


app = create_app()
