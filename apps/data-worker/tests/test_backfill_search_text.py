"""Backfill orchestration tests using a fake session factory.

The fake drives the exact async session protocol the backfill uses (scalars(...).all() per
batch, commit per non-empty batch) without a live PostgreSQL, while still asserting that the
emitted SQL carries the idempotent NULL filter and that rows are mutated by the same
normalization used on the ingestion path.
"""

from dataclasses import dataclass
from uuid import UUID, uuid4

import pytest

from backfill_search_text import _backfill_tenant, _tenant_ids
from processing.tokenization import normalize_search_text


@dataclass
class FakeChunk:
    id: UUID
    tenant_id: UUID
    content: str
    search_text: str | None = None


class FakeScalarResult:
    def __init__(self, rows: list[object]) -> None:
        self._rows = rows

    def all(self) -> list[object]:
        return self._rows


class FakeSession:
    def __init__(self, factory: "FakeSessionFactory") -> None:
        self.factory = factory

    async def __aenter__(self) -> "FakeSession":
        return self

    async def __aexit__(self, *_: object) -> bool:
        return False

    async def scalars(self, statement: object) -> FakeScalarResult:
        self.factory.log.append(str(statement))
        return FakeScalarResult(self.factory.results.pop(0))

    async def commit(self) -> None:
        self.factory.commits += 1


class FakeSessionFactory:
    def __init__(self, results: list[list[object]]) -> None:
        self.results = results
        self.log: list[str] = []
        self.commits = 0

    def __call__(self) -> FakeSession:
        return FakeSession(self)


@pytest.mark.asyncio
async def test_tenant_ids_filters_null_by_default() -> None:
    tenant_a, tenant_b = uuid4(), uuid4()
    factory = FakeSessionFactory([[tenant_a, tenant_b]])
    result = await _tenant_ids(factory, full=False, tenant_filter=None)  # type: ignore[arg-type]
    assert result == [tenant_a, tenant_b]
    assert "search_text IS NULL" in factory.log[0]


@pytest.mark.asyncio
async def test_tenant_ids_skips_null_filter_in_full_mode() -> None:
    tenant_a = uuid4()
    factory = FakeSessionFactory([[tenant_a]])
    await _tenant_ids(factory, full=True, tenant_filter=None)  # type: ignore[arg-type]
    assert "search_text IS NULL" not in factory.log[0]


@pytest.mark.asyncio
async def test_backfill_tenant_mutates_each_chunk_and_commits_per_batch() -> None:
    tenant_id = uuid4()
    chunks = [
        FakeChunk(uuid4(), tenant_id, "错误码 ERR-1001 表示数据库连接失败。"),
        FakeChunk(uuid4(), tenant_id, "型号 BGE-M3 支持中英双语。"),
        FakeChunk(uuid4(), tenant_id, "KnowledgeOS 企业知识问答。"),
    ]
    factory = FakeSessionFactory([[chunks[0], chunks[1]], [chunks[2]], []])
    count = await _backfill_tenant(
        factory,  # type: ignore[arg-type]
        tenant_id,
        batch_size=2,
        full=False,
        dry_run=False,
    )
    assert count == 3
    assert factory.commits == 2
    for chunk in chunks:
        assert chunk.search_text == normalize_search_text(chunk.content)
    assert all("search_text IS NULL" in sql for sql in factory.log)


@pytest.mark.asyncio
async def test_backfill_tenant_dry_run_counts_without_writing() -> None:
    tenant_id = uuid4()
    chunk = FakeChunk(uuid4(), tenant_id, "错误码 ERR-1001。")
    factory = FakeSessionFactory([[chunk], []])
    count = await _backfill_tenant(
        factory,  # type: ignore[arg-type]
        tenant_id,
        batch_size=2,
        full=False,
        dry_run=True,
    )
    assert count == 1
    assert factory.commits == 0
    assert chunk.search_text is None


@pytest.mark.asyncio
async def test_backfill_tenant_full_mode_omits_null_filter() -> None:
    tenant_id = uuid4()
    chunk = FakeChunk(uuid4(), tenant_id, "错误码 ERR-1001。", search_text="stale")
    factory = FakeSessionFactory([[chunk], []])
    await _backfill_tenant(
        factory,  # type: ignore[arg-type]
        tenant_id,
        batch_size=2,
        full=True,
        dry_run=False,
    )
    assert factory.commits == 1
    assert chunk.search_text == normalize_search_text(chunk.content)
    assert all("search_text IS NULL" not in sql for sql in factory.log)
