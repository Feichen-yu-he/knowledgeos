from core.config import Settings
from processing.sync import detect_changes
from sync_documents import run_sync


def test_detect_added_modified_deleted() -> None:
    objects = {"a": "h1", "b": "h2-new", "d": "h4"}
    documents = {"a": "h1", "b": "h2-old", "c": "h3"}
    changes = detect_changes(objects, documents)
    assert changes.added == ["d"]
    assert changes.modified == ["b"]
    assert changes.deleted == ["c"]


def test_detect_no_changes() -> None:
    objects = {"a": "h1", "b": "h2"}
    documents = {"a": "h1", "b": "h2"}
    changes = detect_changes(objects, documents)
    assert changes.added == []
    assert changes.modified == []
    assert changes.deleted == []


def test_detect_empty_inputs() -> None:
    assert detect_changes({}, {}).added == []


class FakeStorage:
    def __init__(self, contents: dict[str, bytes]) -> None:
        self.contents = contents

    async def list_objects(self, prefix: str) -> list[tuple[str, str]]:
        return [(key, "etag") for key in self.contents if key.startswith(prefix)]

    async def download(self, object_key: str) -> bytes:
        return self.contents[object_key]


class FakeSession:
    def __init__(self, rows: list[tuple[str, str]]) -> None:
        self.rows = rows

    async def __aenter__(self) -> "FakeSession":
        return self

    async def __aexit__(self, *_: object) -> bool:
        return False

    async def execute(self, _: object) -> list[tuple[str, str]]:
        return self.rows


class FakeSessionFactory:
    def __init__(self, rows: list[tuple[str, str]]) -> None:
        self.rows = rows

    def __call__(self) -> FakeSession:
        return FakeSession(self.rows)


class FakeRepository:
    def __init__(self, rows: list[tuple[str, str]]) -> None:
        self.session_factory = FakeSessionFactory(rows)


class FakeEngine:
    async def dispose(self) -> None:
        return None


async def test_sync_reports_drift() -> None:
    import hashlib

    contents = {
        "tenants/t/kb/d/1/file.pdf": b"same",  # 内容未变
        "tenants/t/kb/d/2/file.pdf": b"new-content",  # 新增
    }
    rows = [
        ("tenants/t/kb/d/1/file.pdf", hashlib.sha256(b"same").hexdigest()),
        ("tenants/t/kb/d/3/file.pdf", hashlib.sha256(b"old").hexdigest()),  # 已删除
    ]
    result = await run_sync(
        Settings(),
        repository_factory=lambda _: (FakeRepository(rows), FakeEngine()),
        storage_factory=lambda _: FakeStorage(contents),
    )
    assert result["objects"] == 2
    assert result["documents"] == 2
    assert result["added"] == ["tenants/t/kb/d/2/file.pdf"]
    assert result["modified"] == []
    assert result["deleted"] == ["tenants/t/kb/d/3/file.pdf"]


async def test_sync_reports_modified_when_content_changed() -> None:
    import hashlib

    contents = {"tenants/t/kb/d/1/file.pdf": b"new-content"}
    rows = [("tenants/t/kb/d/1/file.pdf", hashlib.sha256(b"old-content").hexdigest())]
    result = await run_sync(
        Settings(),
        repository_factory=lambda _: (FakeRepository(rows), FakeEngine()),
        storage_factory=lambda _: FakeStorage(contents),
    )
    assert result["modified"] == ["tenants/t/kb/d/1/file.pdf"]
    assert result["added"] == [] and result["deleted"] == []
