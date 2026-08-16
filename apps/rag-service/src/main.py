"""KnowledgeOS internal, authorized dense-vector retrieval service."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from api.routes import router
from clients.qdrant import QdrantVectorClient
from core.config import Settings, get_settings
from core.errors import RetrievalError
from core.logging import configure_logging
from embedding.bge_m3 import BgeM3QueryEmbedder
from retrieval.service import VectorRetrievalService


def create_app(
    settings: Settings | None = None,
    *,
    retrieval_service: VectorRetrievalService | None = None,
    qdrant: QdrantVectorClient | None = None,
    embedder: BgeM3QueryEmbedder | None = None,
    validate_collection_on_startup: bool = True,
) -> FastAPI:
    """Create an app that validates Qdrant and warms BGE-M3 before accepting traffic."""
    active_settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging(active_settings.log_level)
        if not active_settings.rag_internal_service_token.get_secret_value():
            raise RetrievalError(
                "configuration_invalid", "RAG_INTERNAL_SERVICE_TOKEN must be configured"
            )
        if validate_collection_on_startup:
            await app.state.qdrant.validate_collection()
        await app.state.retrieval_service.warmup()
        yield

    app = FastAPI(
        title=active_settings.app_name,
        version=active_settings.app_version,
        description="Internal authorized dense-vector retrieval for KnowledgeOS.",
        docs_url="/docs" if active_settings.docs_enabled else None,
        redoc_url=None,
        openapi_url="/openapi.json" if active_settings.docs_enabled else None,
        lifespan=lifespan,
    )
    active_qdrant = qdrant or QdrantVectorClient(active_settings)
    app.state.settings = active_settings
    app.state.qdrant = active_qdrant
    app.state.retrieval_service = retrieval_service or VectorRetrievalService(
        active_settings, embedder=embedder, qdrant=active_qdrant
    )
    app.include_router(router)
    return app


app = create_app()
