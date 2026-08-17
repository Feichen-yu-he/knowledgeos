"""Parent-child context expansion and quality-score enrichment for candidates."""

from __future__ import annotations

import logging
from dataclasses import replace
from uuid import UUID

from clients.postgres_keyword import KeywordDatabaseClient
from core.config import Settings
from core.errors import RetrievalError
from retrieval.candidates import Candidate

logger = logging.getLogger(__name__)


class ChunkEnrichmentService:
    """Enriches retrieval candidates from the read-only PostgreSQL source.

    Parent chunks are stored in PostgreSQL only (they are never vector-indexed),
    and the document quality score is authoritative in PostgreSQL, so both are
    fetched here rather than from Qdrant payloads. Both operations are fail-soft:
    on a database error the candidates pass through unchanged (missing quality is
    neutral, missing parent means no expansion).
    """

    def __init__(
        self,
        settings: Settings,
        db_client: KeywordDatabaseClient | None = None,
    ) -> None:
        self.settings = settings
        self._db = db_client

    def _available(self) -> bool:
        return bool(self.settings.rag_database_url) and self._db is not None

    async def enrich(self, candidates: list[Candidate], *, tenant_id: UUID) -> list[Candidate]:
        """Fill ``quality_score`` and ``parent_chunk_id`` for fusion-time ranking."""
        if not candidates or not self._available():
            return candidates
        chunk_ids = [candidate.chunk_id for candidate in candidates]
        try:
            info = await self._db.fetch_chunk_enrichment(  # type: ignore[union-attr]
                tenant_id=tenant_id, chunk_ids=chunk_ids
            )
        except RetrievalError:
            logger.warning("chunk_enrichment_failed tenant_id=%s", tenant_id)
            return candidates
        enriched: list[Candidate] = []
        for candidate in candidates:
            parent_chunk_id, quality_score = info.get(candidate.chunk_id, (None, None))
            enriched.append(
                replace(
                    candidate,
                    parent_chunk_id=parent_chunk_id,
                    quality_score=quality_score,
                )
            )
        return enriched

    async def expand_parents(
        self, candidates: list[Candidate], *, tenant_id: UUID
    ) -> list[Candidate]:
        """Attach parent chunk content for candidates that carry a ``parent_chunk_id``."""
        parent_ids = {
            candidate.parent_chunk_id
            for candidate in candidates
            if candidate.parent_chunk_id is not None
        }
        if not parent_ids or not self._available():
            return candidates
        try:
            contents = await self._db.fetch_parent_contents(  # type: ignore[union-attr]
                tenant_id=tenant_id, parent_chunk_ids=list(parent_ids)
            )
        except RetrievalError:
            logger.warning("parent_expansion_failed tenant_id=%s", tenant_id)
            return candidates
        if not contents:
            return candidates
        return [
            replace(candidate, parent_content=contents.get(candidate.parent_chunk_id))
            if candidate.parent_chunk_id is not None
            else candidate
            for candidate in candidates
        ]
