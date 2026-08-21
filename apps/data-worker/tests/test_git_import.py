import subprocess
from pathlib import Path
from uuid import uuid4

import pytest

from core.config import Settings
from git_import import import_git_repo
from repositories.database import DocumentRecord


def _run(command: list[str]) -> None:
    subprocess.run(command, check=True, capture_output=True)


@pytest.fixture
def git_repo(tmp_path: Path) -> str:
    repo = tmp_path / "repo"
    repo.mkdir()
    _run(["git", "init", str(repo)])
    _run(["git", "-C", str(repo), "branch", "-m", "main"])
    (repo / "readme.md").write_text("# Title\n\nSome content here.", encoding="utf-8")
    (repo / "docs").mkdir()
    (repo / "docs" / "guide.txt").write_text("guide text body", encoding="utf-8")
    _run(["git", "-C", str(repo), "add", "."])
    _run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.email=t@e.com",
            "-c",
            "user.name=t",
            "commit",
            "-m",
            "init",
        ]
    )
    return str(repo)


class FakeEmbedder:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def warmup(self) -> None:
        return None

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [[0.0] * 1024 for _ in texts]


class FakeIndex:
    def __init__(self) -> None:
        self.replaced: list[dict] = []
        self.deleted: list[list] = []

    async def initialize_collection(self) -> None:
        raise AssertionError("Git import must not initialize Qdrant")

    async def validate_collection(self) -> None:
        return None

    async def replace_document(self, **kwargs: object) -> list:
        self.replaced.append(kwargs)
        return []

    async def delete_point_ids(self, point_ids: list) -> None:
        self.deleted.append(point_ids)


class FakeSession:
    def __init__(self, added: list[object]) -> None:
        self.added = added

    async def __aenter__(self) -> "FakeSession":
        return self

    async def __aexit__(self, *_: object) -> bool:
        return False

    def add(self, obj: object) -> None:
        self.added.append(obj)

    def add_all(self, objs: list[object]) -> None:
        self.added.extend(objs)

    async def flush(self) -> None:
        return None


class FakeSessionFactory:
    def __init__(self, added: list[object]) -> None:
        self.added = added

    def begin(self) -> FakeSession:
        return FakeSession(self.added)


class FakeRepository:
    def __init__(self, duplicates: list = None) -> None:
        self.duplicates = duplicates or []
        self.added: list[object] = []
        self.session_factory = FakeSessionFactory(self.added)

    async def find_near_duplicates(self, **_: object) -> list:
        return self.duplicates


class FakeEngine:
    async def dispose(self) -> None:
        return None


def _settings() -> Settings:
    return Settings()


async def test_import_writes_documents_and_index(git_repo: str) -> None:
    repository = FakeRepository()
    index = FakeIndex()
    result = await import_git_repo(
        _settings(),
        repo_url=git_repo,
        branch="main",
        tenant_id=uuid4(),
        knowledge_base_id=uuid4(),
        created_by_user_id=uuid4(),
        embedder_factory=FakeEmbedder,
        repository_factory=lambda _: (repository, FakeEngine()),
        index_factory=lambda _: index,
    )
    assert result == {"imported": 2, "skipped": 0}
    assert len(index.replaced) == 2
    documents = [obj for obj in repository.added if isinstance(obj, DocumentRecord)]
    assert len(documents) == 2
    assert all(doc.source_type == "connector" for doc in documents)
    assert all(doc.object_key.startswith("git://") for doc in documents)
    assert all(doc.fingerprint is not None for doc in documents)


async def test_duplicate_import_is_skipped(git_repo: str) -> None:
    repository = FakeRepository(duplicates=[uuid4()])
    index = FakeIndex()
    result = await import_git_repo(
        _settings(),
        repo_url=git_repo,
        branch="main",
        tenant_id=uuid4(),
        knowledge_base_id=uuid4(),
        created_by_user_id=uuid4(),
        embedder_factory=FakeEmbedder,
        repository_factory=lambda _: (repository, FakeEngine()),
        index_factory=lambda _: index,
    )
    assert result == {"imported": 0, "skipped": 2}
    assert index.replaced == []
    assert repository.added == []


async def test_import_validates_qdrant_before_repository_construction(git_repo: str) -> None:
    events: list[str] = []

    class RecordingIndex(FakeIndex):
        async def validate_collection(self) -> None:
            events.append("validate_collection")

    def repository_factory(_: str) -> tuple[FakeRepository, FakeEngine]:
        assert events == ["validate_collection"]
        return FakeRepository(duplicates=[uuid4()]), FakeEngine()

    result = await import_git_repo(
        _settings(),
        repo_url=git_repo,
        branch="main",
        tenant_id=uuid4(),
        knowledge_base_id=uuid4(),
        created_by_user_id=uuid4(),
        embedder_factory=FakeEmbedder,
        repository_factory=repository_factory,
        index_factory=lambda _: RecordingIndex(),
    )

    assert result == {"imported": 0, "skipped": 2}
    assert events == ["validate_collection"]
