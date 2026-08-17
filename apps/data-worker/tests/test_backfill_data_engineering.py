from uuid import uuid4

import pytest
from sqlalchemy.sql.dml import Update

from backfill_data_engineering import run_backfill
from core.config import Settings
from core.errors import ProcessingError
from parsers.document_parser import parse_document
from processing.quality import score_quality
from processing.simhash import compute_simhash, encode_fingerprint


class FakeResult:
    def __init__(self, rows: list[object] | None = None) -> None:
        self._rows = rows or []

    def all(self) -> list[object]:
        return self._rows


class FakeSession:
    def __init__(self, targets: list[object], updates: list[dict], selects: list[str]) -> None:
        self.targets = targets
        self.updates = updates
        self.selects = selects

    async def __aenter__(self) -> "FakeSession":
        return self

    async def __aexit__(self, *_: object) -> bool:
        return False

    async def execute(self, statement: object) -> FakeResult:
        if isinstance(statement, Update):
            values = {column.name: param.value for column, param in statement._values.items()}
            self.updates.append(values)
            return FakeResult()
        self.selects.append(str(statement))
        return FakeResult(self.targets)

    async def commit(self) -> None:
        return None


class FakeSessionFactory:
    def __init__(self, targets: list[object], updates: list[dict], selects: list[str]) -> None:
        self.targets = targets
        self.updates = updates
        self.selects = selects

    def __call__(self) -> FakeSession:
        return FakeSession(self.targets, self.updates, self.selects)


class FakeRepository:
    def __init__(self, targets: list[object], updates: list[dict], selects: list[str]) -> None:
        self.targets = targets
        self.updates = updates
        self.selects = selects
        self.session_factory = FakeSessionFactory(targets, updates, selects)


class FakeEngine:
    async def dispose(self) -> None:
        return None


class FakeStorage:
    def __init__(self, *, fail_keys: set[str] | None = None) -> None:
        self.fail_keys = fail_keys or set()
        self.downloaded: list[str] = []

    async def download(self, object_key: str) -> bytes:
        self.downloaded.append(object_key)
        if object_key in self.fail_keys:
            raise ProcessingError("download_failed", "boom")
        return b"usable text"


def _targets(n: int) -> list[tuple[object, str, str, str]]:
    return [(uuid4(), f"key-{index}", "text/plain", "doc.txt") for index in range(n)]


def _repository(targets: list[object]) -> tuple[FakeRepository, list[dict], list[str]]:
    updates: list[dict] = []
    selects: list[str] = []
    return FakeRepository(targets, updates, selects), updates, selects


@pytest.mark.asyncio
async def test_dry_run_counts_without_downloading() -> None:
    repository, _, _ = _repository(_targets(3))
    storage = FakeStorage()
    result = await run_backfill(
        Settings(),
        dry_run=True,
        repository_factory=lambda _: (repository, FakeEngine()),
        storage_factory=lambda _: storage,
    )
    assert result == {"documents": 3, "failed": 0}
    assert storage.downloaded == []


@pytest.mark.asyncio
async def test_backfill_updates_quality_and_fingerprint() -> None:
    targets = _targets(2)
    repository, updates, _ = _repository(targets)
    result = await run_backfill(
        Settings(),
        repository_factory=lambda _: (repository, FakeEngine()),
        storage_factory=lambda _: FakeStorage(),
    )
    assert result == {"documents": 2, "failed": 0}
    assert len(updates) == 2
    parsed = parse_document(content=b"usable text", mime_type="text/plain", filename="doc.txt")
    expected_fingerprint = encode_fingerprint(
        compute_simhash("\n".join(segment.text for segment in parsed.segments))
    )
    expected_quality = score_quality(parsed)
    for update in updates:
        assert update["fingerprint"] == expected_fingerprint
        assert update["quality_score"] == expected_quality


@pytest.mark.asyncio
async def test_failed_document_is_recorded_not_fatal() -> None:
    targets = _targets(3)
    repository, updates, _ = _repository(targets)
    storage = FakeStorage(fail_keys={targets[1][1]})
    result = await run_backfill(
        Settings(),
        repository_factory=lambda _: (repository, FakeEngine()),
        storage_factory=lambda _: storage,
    )
    assert result == {"documents": 2, "failed": 1}
    assert len(updates) == 2


@pytest.mark.asyncio
async def test_default_query_filters_null_values() -> None:
    repository, _, selects = _repository(_targets(1))
    await run_backfill(
        Settings(),
        dry_run=True,
        repository_factory=lambda _: (repository, FakeEngine()),
        storage_factory=lambda _: FakeStorage(),
    )
    assert "IS NULL" in selects[0]


@pytest.mark.asyncio
async def test_force_skips_null_filter() -> None:
    repository, _, selects = _repository(_targets(1))
    await run_backfill(
        Settings(),
        dry_run=True,
        force=True,
        repository_factory=lambda _: (repository, FakeEngine()),
        storage_factory=lambda _: FakeStorage(),
    )
    assert "IS NULL" not in selects[0]
