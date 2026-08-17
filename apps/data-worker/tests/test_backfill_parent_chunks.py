from uuid import uuid4

import pytest
from sqlalchemy.sql.dml import Update

from backfill_parent_chunks import _backfill_document
from parsers.models import ParsedDocument, ParsedSegment
from processing.chunking import clean_and_chunk
from repositories.database import ChunkRecord


class FakeResult:
    def __init__(self, rows: list[object] | None = None) -> None:
        self._rows = rows or []

    def all(self) -> list[object]:
        return self._rows


class FakeSession:
    def __init__(self, inserted: list[ChunkRecord], updated: list[object]) -> None:
        self.inserted = inserted
        self.updated = updated

    async def __aenter__(self) -> "FakeSession":
        return self

    async def __aexit__(self, *_: object) -> bool:
        return False

    def add(self, record: ChunkRecord) -> None:
        self.inserted.append(record)

    async def execute(self, statement: object) -> FakeResult:
        if isinstance(statement, Update):
            values = {column.name: param.value for column, param in statement._values.items()}
            self.updated.append(values["parent_chunk_id"])
        return FakeResult()

    async def commit(self) -> None:
        return None


class FakeSessionFactory:
    def __init__(self, inserted: list[ChunkRecord], updated: list[object]) -> None:
        self.inserted = inserted
        self.updated = updated

    def __call__(self) -> FakeSession:
        return FakeSession(self.inserted, self.updated)


def _record(
    *, content_hash: str, ordinal: int = 0, parent_chunk_id: object | None = None
) -> ChunkRecord:
    return ChunkRecord(
        id=uuid4(),
        tenant_id=uuid4(),
        document_id=uuid4(),
        ordinal=ordinal,
        content="x",
        content_hash=content_hash,
        parent_chunk_id=parent_chunk_id,
        metadata_json={},
    )


def _new_chunks(text: str) -> list:
    parsed = ParsedDocument([ParsedSegment(text, "T", ["T"])])
    return clean_and_chunk(parsed, target_size=700, overlap=120)


@pytest.mark.asyncio
async def test_backfill_creates_parent_and_links_children() -> None:
    new_chunks = _new_chunks("甲" * 1500)
    children = [chunk for chunk in new_chunks if not chunk.is_parent]
    existing = [
        _record(content_hash=chunk.content_hash, ordinal=index)
        for index, chunk in enumerate(children)
    ]
    inserted: list[ChunkRecord] = []
    updated: list[object] = []

    result = await _backfill_document(
        FakeSessionFactory(inserted, updated),
        document_id=uuid4(),
        tenant_id=uuid4(),
        new_chunks=new_chunks,
        existing=existing,
        dry_run=False,
    )

    assert result["aligned"] == len(children)
    assert result["parents_created"] == 1
    assert len(inserted) == 1
    assert inserted[0].search_text is None  # parent never keyword-matched
    assert inserted[0].parent_chunk_id is None
    assert len(updated) == len(children)


@pytest.mark.asyncio
async def test_self_contained_chunk_needs_no_parent() -> None:
    new_chunks = _new_chunks("短文")
    assert len(new_chunks) == 1 and not new_chunks[0].is_parent
    existing = [_record(content_hash=new_chunks[0].content_hash)]
    inserted: list[ChunkRecord] = []
    updated: list[object] = []

    result = await _backfill_document(
        FakeSessionFactory(inserted, updated),
        document_id=uuid4(),
        tenant_id=uuid4(),
        new_chunks=new_chunks,
        existing=existing,
        dry_run=False,
    )

    assert result["aligned"] == 0
    assert result["parents_created"] == 0
    assert inserted == [] and updated == []


@pytest.mark.asyncio
async def test_alignment_miss_leaves_chunk_self_contained() -> None:
    new_chunks = _new_chunks("甲" * 1500)
    existing = [_record(content_hash="definitely-not-matching")]
    inserted: list[ChunkRecord] = []
    updated: list[object] = []

    result = await _backfill_document(
        FakeSessionFactory(inserted, updated),
        document_id=uuid4(),
        tenant_id=uuid4(),
        new_chunks=new_chunks,
        existing=existing,
        dry_run=False,
    )

    assert result["failed"] == 1
    assert result["parents_created"] == 0
    assert inserted == [] and updated == []


@pytest.mark.asyncio
async def test_force_reuses_existing_parent_chunk() -> None:
    new_chunks = _new_chunks("乙" * 1500)
    parent = next(chunk for chunk in new_chunks if chunk.is_parent)
    children = [chunk for chunk in new_chunks if not chunk.is_parent]
    parent_record = _record(content_hash=parent.content_hash, ordinal=0)
    existing = [parent_record] + [
        _record(
            content_hash=chunk.content_hash,
            ordinal=index + 1,
            parent_chunk_id=parent_record.id,
        )
        for index, chunk in enumerate(children)
    ]
    inserted: list[ChunkRecord] = []
    updated: list[object] = []

    result = await _backfill_document(
        FakeSessionFactory(inserted, updated),
        document_id=uuid4(),
        tenant_id=uuid4(),
        new_chunks=new_chunks,
        existing=existing,
        dry_run=False,
    )

    assert result["aligned"] == 0
    assert result["parents_created"] == 0
    assert inserted == [] and updated == []


@pytest.mark.asyncio
async def test_dry_run_counts_without_writing() -> None:
    new_chunks = _new_chunks("丙" * 1500)
    children = [chunk for chunk in new_chunks if not chunk.is_parent]
    existing = [_record(content_hash=chunk.content_hash) for chunk in children]
    inserted: list[ChunkRecord] = []
    updated: list[object] = []

    result = await _backfill_document(
        FakeSessionFactory(inserted, updated),
        document_id=uuid4(),
        tenant_id=uuid4(),
        new_chunks=new_chunks,
        existing=existing,
        dry_run=True,
    )

    assert result["aligned"] == len(children)
    assert result["parents_created"] == 1
    assert inserted == [] and updated == []
