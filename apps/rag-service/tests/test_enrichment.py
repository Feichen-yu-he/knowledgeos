from __future__ import annotations

from uuid import uuid4

import pytest

from core.config import Settings
from core.errors import RetrievalError
from retrieval.enrichment import ChunkEnrichmentService
from tests.fakes import make_candidate


def settings_with_db() -> Settings:
    return Settings(
        rag_internal_service_token="test",
        rag_database_url="postgresql://readonly:readonly@localhost:5432/knowledgeos",
    )


class FakeDbClient:
    def __init__(
        self,
        enrichment: dict | None = None,
        parent_contents: dict | None = None,
        *,
        error: bool = False,
    ) -> None:
        self.enrichment = enrichment or {}
        self.parent_contents = parent_contents or {}
        self.error = error
        self.enrich_calls = 0
        self.expand_calls = 0

    async def fetch_chunk_enrichment(self, *, tenant_id, chunk_ids):
        self.enrich_calls += 1
        if self.error:
            raise RetrievalError("keyword_failed", "fake")
        return {chunk_id: self.enrichment.get(chunk_id, (None, None)) for chunk_id in chunk_ids}

    async def fetch_parent_contents(self, *, tenant_id, parent_chunk_ids):
        self.expand_calls += 1
        if self.error:
            raise RetrievalError("keyword_failed", "fake")
        return {
            pid: self.parent_contents[pid]
            for pid in parent_chunk_ids
            if pid in self.parent_contents
        }


@pytest.mark.asyncio
async def test_enrich_fills_quality_and_parent() -> None:
    candidate = make_candidate()
    parent_id = uuid4()
    db = FakeDbClient(enrichment={candidate.chunk_id: (parent_id, 0.8)})
    service = ChunkEnrichmentService(settings_with_db(), db_client=db)

    enriched = await service.enrich([candidate], tenant_id=uuid4())

    assert enriched[0].quality_score == 0.8
    assert enriched[0].parent_chunk_id == parent_id
    assert db.enrich_calls == 1


@pytest.mark.asyncio
async def test_enrich_leaves_missing_entries_neutral() -> None:
    candidate = make_candidate()
    db = FakeDbClient()  # empty enrichment
    service = ChunkEnrichmentService(settings_with_db(), db_client=db)

    enriched = await service.enrich([candidate], tenant_id=uuid4())

    assert enriched[0].quality_score is None
    assert enriched[0].parent_chunk_id is None


@pytest.mark.asyncio
async def test_enrich_is_fail_soft_on_database_error() -> None:
    candidate = make_candidate()
    db = FakeDbClient(error=True)
    service = ChunkEnrichmentService(settings_with_db(), db_client=db)

    enriched = await service.enrich([candidate], tenant_id=uuid4())

    assert enriched[0] == candidate  # unchanged on failure


@pytest.mark.asyncio
async def test_enrich_is_noop_without_database() -> None:
    candidate = make_candidate()
    service = ChunkEnrichmentService(Settings(rag_internal_service_token="test"), db_client=None)
    assert await service.enrich([candidate], tenant_id=uuid4()) == [candidate]


@pytest.mark.asyncio
async def test_expand_parents_attaches_parent_content() -> None:
    parent_id = uuid4()
    candidate = make_candidate(parent_chunk_id=parent_id)
    db = FakeDbClient(parent_contents={parent_id: "父级完整章节内容"})
    service = ChunkEnrichmentService(settings_with_db(), db_client=db)

    expanded = await service.expand_parents([candidate], tenant_id=uuid4())

    assert expanded[0].parent_content == "父级完整章节内容"
    assert db.expand_calls == 1


@pytest.mark.asyncio
async def test_expand_parents_skips_candidates_without_parent() -> None:
    candidate = make_candidate()  # parent_chunk_id None
    db = FakeDbClient()
    service = ChunkEnrichmentService(settings_with_db(), db_client=db)

    expanded = await service.expand_parents([candidate], tenant_id=uuid4())

    assert expanded[0] == candidate
    assert db.expand_calls == 0


@pytest.mark.asyncio
async def test_expand_parents_is_fail_soft_on_database_error() -> None:
    parent_id = uuid4()
    candidate = make_candidate(parent_chunk_id=parent_id)
    db = FakeDbClient(error=True)
    service = ChunkEnrichmentService(settings_with_db(), db_client=db)

    expanded = await service.expand_parents([candidate], tenant_id=uuid4())

    assert expanded[0] == candidate
