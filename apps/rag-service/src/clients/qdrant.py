"""Qdrant collection validation and tightly scoped vector queries."""

from __future__ import annotations

import asyncio
from time import perf_counter
from typing import Any
from uuid import UUID

from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchAny,
    MatchValue,
    Range,
    VectorParams,
)

from core.config import Settings
from core.errors import RetrievalError
from embedding.bge_m3 import VECTOR_SIZE


class QdrantVectorClient:
    """The sole Qdrant access point; every query receives an authorization filter."""

    def __init__(self, settings: Settings, client: QdrantClient | None = None) -> None:
        self.settings = settings
        self.collection = settings.qdrant_collection_name
        api_key = settings.qdrant_api_key.get_secret_value() if settings.qdrant_api_key else None
        self.client = client or QdrantClient(url=settings.qdrant_url, api_key=api_key)

    async def validate_collection(self) -> None:
        """Refuse service startup if its immutable vector schema is unavailable or incompatible."""
        try:
            exists = await asyncio.to_thread(self.client.collection_exists, self.collection)
            if not exists:
                raise RetrievalError(
                    "collection_invalid", f"Qdrant collection {self.collection!r} is missing"
                )
            info = await asyncio.to_thread(self.client.get_collection, self.collection)
            vectors = info.config.params.vectors
            if not isinstance(vectors, VectorParams):
                raise RetrievalError(
                    "collection_invalid", "Qdrant collection must use one dense vector"
                )
            if vectors.size != VECTOR_SIZE:
                raise RetrievalError(
                    "collection_invalid", "Qdrant collection vector dimension must be 1024"
                )
            if vectors.distance != Distance.COSINE:
                raise RetrievalError(
                    "collection_invalid", "Qdrant collection distance must be Cosine"
                )
        except RetrievalError:
            raise
        except Exception as error:
            raise RetrievalError(
                "collection_invalid", "Qdrant collection could not be validated"
            ) from error

    async def search(
        self,
        *,
        query_vector: list[float],
        tenant_id: UUID,
        knowledge_base_ids: list[UUID],
        limit: int,
        security_level: int,
    ) -> tuple[list[Any], float]:
        """Run filtered Qdrant retrieval and return raw points plus elapsed milliseconds."""
        filter_ = build_retrieval_filter(
            tenant_id=tenant_id,
            knowledge_base_ids=knowledge_base_ids,
            embedding_model_version=self.settings.embedding_model_version,
            security_level=security_level,
        )
        started = perf_counter()
        try:
            results = await asyncio.to_thread(
                self.client.search,
                collection_name=self.collection,
                query_vector=query_vector,
                query_filter=filter_,
                limit=limit,
                with_payload=True,
                with_vectors=False,
            )
        except Exception as error:
            raise RetrievalError("qdrant_failed", "Qdrant vector search failed") from error
        return list(results), (perf_counter() - started) * 1000


def build_retrieval_filter(
    *,
    tenant_id: UUID,
    knowledge_base_ids: list[UUID],
    embedding_model_version: str,
    security_level: int,
) -> Filter:
    """Build the non-optional pre-retrieval tenant, authorization, status, and version filter.

    Document security is enforced with a ``must_not`` clause that excludes points
    whose ``security_level`` is above the actor's. Legacy points with no
    ``security_level`` are NOT matched by that range, so they survive here and
    are re-checked precisely (treated as level 1) by ``map_safe_point``.
    """
    return Filter(
        must=[
            FieldCondition(key="tenant_id", match=MatchValue(value=str(tenant_id))),
            FieldCondition(
                key="knowledge_base_id",
                match=MatchAny(
                    any=[str(knowledge_base_id) for knowledge_base_id in knowledge_base_ids]
                ),
            ),
            FieldCondition(key="document_status", match=MatchValue(value="ready")),
            FieldCondition(
                key="embedding_model_version", match=MatchValue(value=embedding_model_version)
            ),
        ],
        must_not=[
            FieldCondition(key="security_level", range=Range(gt=security_level)),
        ],
    )
