"""Read-only PostgreSQL full-text search access for the keyword channel."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID

import asyncpg

from core.config import Settings
from core.errors import RetrievalError
from retrieval.candidates import Candidate

_KEYWORD_SEARCH_SQL = """
SELECT c.id                  AS chunk_id,
       c.document_id,
       d.knowledge_base_id,
       c.ordinal,
       c.content,
       c.content_hash,
       c.title,
       c.section_path,
       c.page_number,
       d.version             AS document_version,
       d.mime_type,
       d.source_type,
       ts_rank_cd(c.search_vector, to_tsquery('simple', $3)) AS rank
FROM document_chunks c
JOIN documents d ON d.id = c.document_id AND d.tenant_id = c.tenant_id
WHERE c.tenant_id = $1
  AND d.knowledge_base_id = ANY($2::uuid[])
  AND d.status = 'ready'       -- 'ready' implies the document is not deleted
  AND d.is_current
  AND d.security_level <= $5
  AND c.search_vector IS NOT NULL
  AND c.search_vector @@ to_tsquery('simple', $3)
ORDER BY rank DESC, c.ordinal ASC
LIMIT $4
"""

_HISTORY_EVIDENCE_SQL = """
SELECT c.id                  AS chunk_id,
       c.document_id,
       d.knowledge_base_id,
       c.ordinal,
       c.content,
       c.content_hash,
       c.title,
       c.section_path,
       c.page_number,
       d.version             AS document_version,
       d.mime_type,
       d.source_type
FROM document_chunks c
JOIN documents d ON d.id = c.document_id AND d.tenant_id = c.tenant_id
WHERE c.tenant_id = $1
  AND c.id = $2
  AND d.id = $3
  AND d.version = $4
  AND d.knowledge_base_id = ANY($5::uuid[])
  AND d.status = 'ready'
  AND d.is_current
  AND d.security_level <= $6
LIMIT 1
"""

_ENRICHMENT_SQL = """
SELECT c.id                 AS chunk_id,
       c.parent_chunk_id,
       d.quality_score
FROM document_chunks c
JOIN documents d ON d.id = c.document_id AND d.tenant_id = c.tenant_id
WHERE c.tenant_id = $1
  AND c.id = ANY($2::uuid[])
"""

_PARENT_CONTENT_SQL = """
SELECT parent.id       AS parent_chunk_id,
       parent.content  AS content
FROM document_chunks parent
WHERE parent.tenant_id = $1
  AND parent.id = ANY($2::uuid[])
"""


class KeywordDatabaseClient:
    """The sole PostgreSQL access point for the keyword channel.

    Connects with the dedicated ``RAG_DATABASE_URL`` (read-only account) and
    performs no writes. Every query hard-codes tenant, knowledge-base scope,
    ready, current-version, and not-deleted conditions before returning rows.
    """

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._pool: asyncpg.Pool | None = None

    async def startup(self) -> None:
        """Open the read-only pool and fail fast when the database is unreachable."""
        if not self.settings.rag_database_url:
            return
        self._pool = await asyncpg.create_pool(
            self.settings.rag_database_url, min_size=1, max_size=4
        )
        async with self._pool.acquire() as connection:
            await connection.execute("SELECT 1")

    async def shutdown(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    async def search_chunks(
        self,
        *,
        tenant_id: UUID,
        knowledge_base_ids: list[UUID],
        tsquery_text: str,
        limit: int,
        security_level: int,
    ) -> list[Candidate]:
        """Run the filtered FTS query and fail closed on malformed rows."""
        pool = self._pool
        if pool is None:
            raise RetrievalError("keyword_unavailable", "Keyword database pool is not started")
        try:
            rows = await pool.fetch(
                _KEYWORD_SEARCH_SQL,
                tenant_id,
                [str(knowledge_base_id) for knowledge_base_id in knowledge_base_ids],
                tsquery_text,
                limit,
                security_level,
            )
        except Exception as error:
            raise RetrievalError("keyword_failed", "PostgreSQL keyword search failed") from error
        allowed_knowledge_bases = set(knowledge_base_ids)
        candidates: list[Candidate] = []
        for rank, row in enumerate(rows, start=1):
            candidate = map_safe_keyword_row(
                row, allowed_knowledge_bases=allowed_knowledge_bases, keyword_rank=rank
            )
            if candidate is None:
                continue
            candidates.append(candidate)
        return candidates

    async def fetch_referenced_chunk(
        self,
        *,
        tenant_id: UUID,
        allowed_knowledge_bases: set[UUID],
        document_id: UUID,
        chunk_id: UUID,
        document_version: int,
        security_level: int,
    ) -> Candidate | None:
        """Re-validate one historical evidence reference against current facts.

        Returns the chunk only when its document is still ready, current, in the
        authorized scope, in the same tenant, on the same version, and at or below
        the actor's security level; otherwise the stale reference is dropped.
        """
        pool = self._pool
        if pool is None:
            raise RetrievalError("keyword_unavailable", "Keyword database pool is not started")
        try:
            row = await pool.fetchrow(
                _HISTORY_EVIDENCE_SQL,
                tenant_id,
                chunk_id,
                document_id,
                document_version,
                [str(knowledge_base_id) for knowledge_base_id in allowed_knowledge_bases],
                security_level,
            )
        except Exception as error:
            raise RetrievalError(
                "keyword_failed", "PostgreSQL history evidence validation failed"
            ) from error
        if row is None:
            return None
        return map_safe_keyword_row(row, allowed_knowledge_bases=allowed_knowledge_bases)

    async def fetch_chunk_enrichment(
        self, *, tenant_id: UUID, chunk_ids: list[UUID]
    ) -> dict[UUID, tuple[UUID | None, float | None]]:
        """Batch-fetch ``parent_chunk_id`` and document ``quality_score`` per chunk.

        Missing or malformed rows are dropped; callers treat an absent entry as
        "no parent" and "neutral quality".
        """
        pool = self._pool
        if pool is None:
            raise RetrievalError("keyword_unavailable", "Keyword database pool is not started")
        if not chunk_ids:
            return {}
        try:
            rows = await pool.fetch(
                _ENRICHMENT_SQL, tenant_id, [str(chunk_id) for chunk_id in chunk_ids]
            )
        except Exception as error:
            raise RetrievalError("keyword_failed", "PostgreSQL chunk enrichment failed") from error
        result: dict[UUID, tuple[UUID | None, float | None]] = {}
        for row in rows:
            try:
                chunk_id = UUID(str(row["chunk_id"]))
                parent_chunk_id = (
                    UUID(str(row["parent_chunk_id"]))
                    if row["parent_chunk_id"] is not None
                    else None
                )
                quality_score = (
                    float(row["quality_score"]) if row["quality_score"] is not None else None
                )
            except (TypeError, ValueError, KeyError):
                continue
            result[chunk_id] = (parent_chunk_id, quality_score)
        return result

    async def fetch_parent_contents(
        self, *, tenant_id: UUID, parent_chunk_ids: list[UUID]
    ) -> dict[UUID, str]:
        """Fetch the content of parent chunks for parent-child context expansion."""
        pool = self._pool
        if pool is None:
            raise RetrievalError("keyword_unavailable", "Keyword database pool is not started")
        if not parent_chunk_ids:
            return {}
        try:
            rows = await pool.fetch(
                _PARENT_CONTENT_SQL, tenant_id, [str(pid) for pid in parent_chunk_ids]
            )
        except Exception as error:
            raise RetrievalError(
                "keyword_failed", "PostgreSQL parent content fetch failed"
            ) from error
        result: dict[UUID, str] = {}
        for row in rows:
            try:
                parent_chunk_id = UUID(str(row["parent_chunk_id"]))
                content = str(row["content"])
            except (TypeError, ValueError, KeyError):
                continue
            if content:
                result[parent_chunk_id] = content
        return result


def map_safe_keyword_row(
    row: Mapping[str, Any],
    *,
    allowed_knowledge_bases: set[UUID],
    keyword_rank: int | None = None,
) -> Candidate | None:
    """Fail closed on malformed, unexpected, or cross-boundary database rows."""
    try:
        chunk_id = UUID(str(row["chunk_id"]))
        document_id = UUID(str(row["document_id"]))
        knowledge_base_id = UUID(str(row["knowledge_base_id"]))
        ordinal = int(row["ordinal"])
        content = str(row["content"])
        content_hash = str(row["content_hash"])
        document_version = int(row["document_version"])
        mime_type = str(row["mime_type"])
        source_type = str(row["source_type"])
        title = str(row["title"]) if row["title"] is not None else None
        raw_section_path = row["section_path"]
        section_path = (
            tuple(raw_section_path)
            if isinstance(raw_section_path, list)
            and all(isinstance(part, str) for part in raw_section_path)
            else ()
        )
        page_number = int(row["page_number"]) if row["page_number"] is not None else None
    except (TypeError, ValueError, KeyError):
        return None
    if (
        knowledge_base_id not in allowed_knowledge_bases
        or document_version < 1
        or ordinal < 0
        or (page_number is not None and page_number < 1)
    ):
        return None
    return Candidate(
        chunk_id=chunk_id,
        document_id=document_id,
        knowledge_base_id=knowledge_base_id,
        content=content,
        title=title,
        section_path=section_path,
        page_number=page_number,
        ordinal=ordinal,
        document_version=document_version,
        source_type=source_type,
        mime_type=mime_type,
        content_hash=content_hash,
        keyword_rank=keyword_rank,
    )
