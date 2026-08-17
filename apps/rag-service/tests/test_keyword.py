from __future__ import annotations

from uuid import uuid4

import pytest

from clients.postgres_keyword import _KEYWORD_SEARCH_SQL, map_safe_keyword_row
from core.config import Settings
from core.errors import RetrievalError
from retrieval.keyword import KeywordRetrievalService
from tests.fakes import make_candidate


def keyword_settings() -> Settings:
    return Settings(
        rag_internal_service_token="test",
        rag_database_url="postgresql://readonly:readonly@localhost:5432/knowledgeos",
    )


class FakeFetcher:
    def __init__(
        self,
        results: list | None = None,
        references: dict | None = None,
        *,
        error: bool = False,
    ) -> None:
        self.results = results or []
        self.references = references or {}
        self.error = error
        self.queries: list[tuple] = []

    async def search_chunks(
        self, *, tenant_id, knowledge_base_ids, tsquery_text, limit, security_level
    ):
        self.queries.append((tenant_id, knowledge_base_ids, tsquery_text, limit, security_level))
        if self.error:
            raise RetrievalError("keyword_failed", "fake keyword failure")
        return self.results

    async def fetch_referenced_chunk(
        self,
        *,
        tenant_id,
        allowed_knowledge_bases,
        document_id,
        chunk_id,
        document_version,
        security_level,
    ):
        if self.error:
            raise RetrievalError("keyword_failed", "fake keyword failure")
        return self.references.get((document_id, chunk_id, document_version))


@pytest.mark.asyncio
async def test_channel_is_disabled_without_database_url() -> None:
    service = KeywordRetrievalService(
        Settings(rag_internal_service_token="test"), fetcher=FakeFetcher()
    )
    execution = await service.retrieve(
        tenant_id=uuid4(), knowledge_base_ids=[uuid4()], query="测试", security_level=3
    )
    assert execution.outcome == "disabled"
    assert execution.candidates == []


@pytest.mark.asyncio
async def test_stopword_only_query_does_not_touch_the_database() -> None:
    fetcher = FakeFetcher()
    service = KeywordRetrievalService(keyword_settings(), fetcher=fetcher)
    execution = await service.retrieve(
        tenant_id=uuid4(), knowledge_base_ids=[uuid4()], query="请问", security_level=3
    )
    assert execution.outcome == "empty"
    assert fetcher.queries == []


@pytest.mark.asyncio
async def test_tsquery_tokens_are_forwarded_without_stopwords() -> None:
    fetcher = FakeFetcher()
    service = KeywordRetrievalService(keyword_settings(), fetcher=fetcher)
    await service.retrieve(
        tenant_id=uuid4(), knowledge_base_ids=[uuid4()], query="设备有哪些告警？", security_level=3
    )
    assert len(fetcher.queries) == 1
    tsquery = fetcher.queries[0][2]
    assert tsquery == "(设备 | 告警)"
    assert "哪些" not in tsquery


@pytest.mark.asyncio
async def test_empty_scope_never_queries_the_database() -> None:
    fetcher = FakeFetcher()
    service = KeywordRetrievalService(keyword_settings(), fetcher=fetcher)
    execution = await service.retrieve(
        tenant_id=uuid4(), knowledge_base_ids=[], query="测试", security_level=3
    )
    assert execution.outcome == "empty_scope"
    assert fetcher.queries == []


def test_keyword_sql_forces_all_security_filters() -> None:
    sql = _KEYWORD_SEARCH_SQL
    assert "c.tenant_id = $1" in sql
    assert "d.knowledge_base_id = ANY($2::uuid[])" in sql
    assert "d.status = 'ready'" in sql
    assert "d.is_current" in sql
    assert "d.security_level <= $5" in sql
    assert "to_tsquery('simple', $3)" in sql
    assert "ts_rank_cd" in sql
    assert "search_vector @@" in sql


def test_malformed_keyword_rows_are_discarded() -> None:
    allowed = {uuid4()}
    assert map_safe_keyword_row({}, allowed_knowledge_bases=allowed) is None
    assert map_safe_keyword_row({"chunk_id": "not-a-uuid"}, allowed_knowledge_bases=allowed) is None
    assert map_safe_keyword_row({"chunk_id": uuid4()}, allowed_knowledge_bases=allowed) is None


def test_cross_scope_keyword_rows_are_discarded() -> None:
    allowed = {uuid4()}
    row = {
        "chunk_id": uuid4(),
        "document_id": uuid4(),
        "knowledge_base_id": uuid4(),  # outside the allowed scope
        "ordinal": 0,
        "content": "content",
        "content_hash": "a" * 64,
        "title": None,
        "section_path": None,
        "page_number": None,
        "document_version": 1,
        "mime_type": "application/pdf",
        "source_type": "upload",
    }
    assert map_safe_keyword_row(row, allowed_knowledge_bases=allowed) is None


@pytest.mark.asyncio
async def test_history_revalidation_keeps_valid_and_drops_stale_references() -> None:
    document_id, chunk_id = uuid4(), uuid4()
    candidate = make_candidate(document_id=document_id, chunk_id=chunk_id)
    fetcher = FakeFetcher(references={(document_id, chunk_id, 2): candidate})
    service = KeywordRetrievalService(keyword_settings(), fetcher=fetcher)
    evidence = await service.revalidate_history_evidence(
        tenant_id=uuid4(),
        knowledge_base_ids=[candidate.knowledge_base_id],
        references=[(document_id, chunk_id, 2), (uuid4(), uuid4(), 1)],
        security_level=3,
    )
    assert len(evidence) == 1
    assert evidence[0].chunk_id == chunk_id
    assert evidence[0].source == "history"
    assert evidence[0].score == 1.0


@pytest.mark.asyncio
async def test_history_revalidation_disabled_without_database_url() -> None:
    service = KeywordRetrievalService(
        Settings(rag_internal_service_token="test"), fetcher=FakeFetcher()
    )
    assert (
        await service.revalidate_history_evidence(
            tenant_id=uuid4(),
            knowledge_base_ids=[uuid4()],
            references=[(uuid4(), uuid4(), 1)],
            security_level=3,
        )
        == []
    )
