"""Authorization-preserving vector retrieval orchestration."""

from __future__ import annotations

import asyncio
import math
from collections.abc import Mapping
from dataclasses import dataclass
from time import perf_counter
from typing import Any, Literal, Protocol
from uuid import UUID

from api.schemas import EvidenceChunk, RetrievalRequest
from clients.qdrant import QdrantVectorClient
from core.config import Settings
from embedding.bge_m3 import BgeM3QueryEmbedder


class QueryEmbedder(Protocol):
    def embed_query(self, query: str) -> list[float]: ...

    def warmup(self) -> None: ...


class VectorSearcher(Protocol):
    async def search(
        self,
        *,
        query_vector: list[float],
        tenant_id: UUID,
        knowledge_base_ids: list[UUID],
        limit: int,
        security_level: int,
    ) -> tuple[list[Any], float]: ...


@dataclass(frozen=True, slots=True)
class RetrievalExecution:
    """Validated, authorized candidates and non-sensitive retrieval diagnostics."""

    results: list[EvidenceChunk]
    embedding_ms: float
    qdrant_ms: float
    candidate_result_count: int
    outcome: Literal["success", "empty_scope", "empty"]


class VectorRetrievalService:
    """Embed and retrieve only inside the caller-supplied, backend-authorized KB scope."""

    def __init__(
        self,
        settings: Settings,
        *,
        embedder: QueryEmbedder | None = None,
        qdrant: VectorSearcher | None = None,
    ) -> None:
        self.settings = settings
        self.embedder = embedder or BgeM3QueryEmbedder(settings)
        self.qdrant = qdrant or QdrantVectorClient(settings)

    async def retrieve(self, request: RetrievalRequest) -> RetrievalExecution:
        """Return validated score-descending evidence without expanding authorization."""
        total_started = perf_counter()
        if not request.knowledge_base_ids:
            return RetrievalExecution(
                results=[],
                embedding_ms=0.0,
                qdrant_ms=(perf_counter() - total_started) * 1000,
                candidate_result_count=0,
                outcome="empty_scope",
            )
        embedding_started = perf_counter()
        vector = await asyncio.to_thread(self.embedder.embed_query, request.query)
        embedding_ms = (perf_counter() - embedding_started) * 1000
        points, qdrant_ms = await self.qdrant.search(
            query_vector=vector,
            tenant_id=request.actor.tenant_id,
            knowledge_base_ids=request.knowledge_base_ids,
            limit=request.top_k,
            security_level=request.actor.security_level,
        )
        allowed_knowledge_bases = set(request.knowledge_base_ids)
        results: list[EvidenceChunk] = []
        for point in points:
            # RAG owns payload authorization safety, but never relevance filtering.
            evidence = map_safe_point(
                point,
                tenant_id=request.actor.tenant_id,
                allowed_knowledge_bases=allowed_knowledge_bases,
                embedding_model_version=self.settings.embedding_model_version,
                security_level=request.actor.security_level,
            )
            if evidence is None:
                continue
            results.append(evidence)
        results.sort(key=lambda evidence: evidence.score, reverse=True)
        return RetrievalExecution(
            results=results[: request.top_k],
            embedding_ms=embedding_ms,
            qdrant_ms=qdrant_ms,
            candidate_result_count=len(points),
            outcome="success" if results else "empty",
        )

    async def warmup(self) -> None:
        """Complete model load and one validated embedding before accepting traffic."""
        await asyncio.to_thread(self.embedder.warmup)


def map_safe_point(
    point: Any,
    *,
    tenant_id: UUID,
    allowed_knowledge_bases: set[UUID],
    embedding_model_version: str,
    security_level: int,
) -> EvidenceChunk | None:
    """Fail closed on malformed, stale, or cross-boundary Qdrant payloads.

    A payload with no ``security_level`` is a legacy point and is treated as
    level 1 (internal); a point whose level exceeds the actor's is dropped.
    """
    payload = getattr(point, "payload", None)
    if not isinstance(payload, Mapping):
        return None
    required = {
        "tenant_id",
        "knowledge_base_id",
        "document_id",
        "chunk_id",
        "document_status",
        "embedding_model_version",
        "content",
        "document_version",
        "source_type",
        "mime_type",
        "content_hash",
        "ordinal",
    }
    if not required <= payload.keys():
        return None
    try:
        payload_tenant_id = UUID(str(payload["tenant_id"]))
        knowledge_base_id = UUID(str(payload["knowledge_base_id"]))
        score = float(point.score)
        if not math.isfinite(score):
            return None
        raw_security = payload.get("security_level")
        effective_security = 1 if raw_security is None else int(raw_security)
        evidence = EvidenceChunk(
            chunk_id=UUID(str(payload["chunk_id"])),
            document_id=UUID(str(payload["document_id"])),
            knowledge_base_id=knowledge_base_id,
            score=score,
            content=payload["content"],
            title=payload.get("title"),
            section_path=payload.get("section_path", []),
            page_number=payload.get("page_number"),
            ordinal=payload["ordinal"],
            document_version=payload["document_version"],
            source_type=payload["source_type"],
            mime_type=payload["mime_type"],
            content_hash=payload["content_hash"],
            embedding_model_version=payload["embedding_model_version"],
        )
    except (TypeError, ValueError):
        return None
    if (
        payload_tenant_id != tenant_id
        or knowledge_base_id not in allowed_knowledge_bases
        or payload["document_status"] != "ready"
        or evidence.embedding_model_version != embedding_model_version
        or effective_security > security_level
    ):
        return None
    return evidence
