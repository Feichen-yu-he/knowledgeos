"""Authorization-forced PostgreSQL FTS keyword retrieval."""

from __future__ import annotations

from dataclasses import dataclass
from time import perf_counter
from typing import Literal, Protocol
from uuid import UUID

from clients.postgres_keyword import KeywordDatabaseClient
from core.config import Settings
from retrieval.candidates import Candidate
from retrieval.context import Evidence
from retrieval.tokenization import build_keyword_tsquery_text


class KeywordFetcher(Protocol):
    async def search_chunks(
        self,
        *,
        tenant_id: UUID,
        knowledge_base_ids: list[UUID],
        tsquery_text: str,
        limit: int,
        security_level: int,
    ) -> list[Candidate]: ...

    async def fetch_referenced_chunk(
        self,
        *,
        tenant_id: UUID,
        allowed_knowledge_bases: set[UUID],
        document_id: UUID,
        chunk_id: UUID,
        document_version: int,
        security_level: int,
    ) -> Candidate | None: ...


@dataclass(frozen=True, slots=True)
class KeywordExecution:
    candidates: list[Candidate]
    database_ms: float
    outcome: Literal["success", "empty", "empty_scope", "disabled"]


class KeywordRetrievalService:
    """Run the FTS channel with the same jieba tokens the worker wrote into search_text."""

    def __init__(
        self,
        settings: Settings,
        *,
        fetcher: KeywordFetcher | None = None,
        db_client: KeywordDatabaseClient | None = None,
    ) -> None:
        self.settings = settings
        self._db = db_client or KeywordDatabaseClient(settings)
        self._fetcher = fetcher

    @property
    def enabled(self) -> bool:
        return bool(self.settings.rag_database_url)

    async def retrieve(
        self,
        *,
        tenant_id: UUID,
        knowledge_base_ids: list[UUID],
        query: str,
        security_level: int,
        extra_terms: list[str] | None = None,
    ) -> KeywordExecution:
        started = perf_counter()
        if not knowledge_base_ids:
            return KeywordExecution(candidates=[], database_ms=0.0, outcome="empty_scope")
        if not self.enabled:
            return KeywordExecution(candidates=[], database_ms=0.0, outcome="disabled")
        tsquery_text = build_keyword_tsquery_text(
            query,
            max_tokens=self.settings.keyword_query_max_tokens,
            extra_terms=extra_terms,
        )
        if tsquery_text is None:
            return KeywordExecution(
                candidates=[],
                database_ms=(perf_counter() - started) * 1000,
                outcome="empty",
            )
        fetcher: KeywordFetcher = self._fetcher if self._fetcher is not None else self._db
        candidates = await fetcher.search_chunks(
            tenant_id=tenant_id,
            knowledge_base_ids=knowledge_base_ids,
            tsquery_text=tsquery_text,
            limit=self.settings.keyword_retrieval_top_k,
            security_level=security_level,
        )
        return KeywordExecution(
            candidates=candidates,
            database_ms=(perf_counter() - started) * 1000,
            outcome="success" if candidates else "empty",
        )

    async def revalidate_history_evidence(
        self,
        *,
        tenant_id: UUID,
        knowledge_base_ids: list[UUID],
        references: list[tuple[UUID, UUID, int]],
        security_level: int,
    ) -> list[Evidence]:
        """Re-validate historical references against current tenant/scope/ready/is_current facts.

        Stale references (document deleted, not ready, superseded version, moved
        out of scope, or above the actor's security level) are silently dropped;
        only surviving chunks may enter the Context as history evidence.
        """
        if not self.enabled or not references:
            return []
        fetcher: KeywordFetcher = self._fetcher if self._fetcher is not None else self._db
        allowed_knowledge_bases = set(knowledge_base_ids)
        evidence: list[Evidence] = []
        for document_id, chunk_id, document_version in references:
            candidate = await fetcher.fetch_referenced_chunk(
                tenant_id=tenant_id,
                allowed_knowledge_bases=allowed_knowledge_bases,
                document_id=document_id,
                chunk_id=chunk_id,
                document_version=document_version,
                security_level=security_level,
            )
            if candidate is None:
                continue
            evidence.append(
                Evidence(
                    evidence_id="",
                    chunk_id=candidate.chunk_id,
                    document_id=candidate.document_id,
                    knowledge_base_id=candidate.knowledge_base_id,
                    document_version=candidate.document_version,
                    title=candidate.title,
                    section_path=candidate.section_path,
                    page_number=candidate.page_number,
                    content=candidate.content,
                    score=1.0,
                    source="history",
                )
            )
        return evidence
