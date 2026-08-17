import subprocess
from pathlib import Path

import pytest

from connectors.git import GitConnector
from core.errors import ProcessingError


def _run(command: list[str]) -> None:
    subprocess.run(command, check=True, capture_output=True)


def _commit(repo: Path) -> None:
    _run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.email=test@example.com",
            "-c",
            "user.name=test",
            "commit",
            "-m",
            "init",
        ]
    )


@pytest.fixture
def git_repo(tmp_path: Path) -> str:
    repo = tmp_path / "repo"
    repo.mkdir()
    _run(["git", "init", str(repo)])
    _run(["git", "-C", str(repo), "branch", "-m", "main"])
    (repo / "readme.md").write_text("# Title\n\nSome content here.", encoding="utf-8")
    (repo / "docs").mkdir()
    (repo / "docs" / "guide.txt").write_text("guide text body", encoding="utf-8")
    (repo / "code.py").write_text("print('not text')", encoding="utf-8")
    _run(["git", "-C", str(repo), "add", "."])
    _commit(repo)
    return str(repo)


async def test_discover_lists_only_md_and_txt(git_repo: str) -> None:
    found = await GitConnector(git_repo, "main").discover()
    assert "readme.md" in found
    assert "docs/guide.txt" in found
    assert "code.py" not in found


async def test_fetch_produces_documents_with_source(git_repo: str) -> None:
    documents = await GitConnector(git_repo, "main").fetch()
    assert len(documents) == 2
    readme = next(doc for doc in documents if doc.source_object_id == "readme.md")
    assert readme.title == "readme.md"
    assert readme.source_type == "connector"
    assert any("Some content here." in segment.text for segment in readme.segments)
    guide = next(doc for doc in documents if doc.source_object_id == "docs/guide.txt")
    assert guide.segments[0].section_path == ["docs"]


async def test_repo_without_text_files_returns_empty(tmp_path: Path) -> None:
    repo = tmp_path / "empty"
    repo.mkdir()
    _run(["git", "init", str(repo)])
    _run(["git", "-C", str(repo), "branch", "-m", "main"])
    (repo / "code.py").write_text("print('hi')", encoding="utf-8")
    _run(["git", "-C", str(repo), "add", "."])
    _commit(repo)
    assert await GitConnector(str(repo), "main").fetch() == []


async def test_clone_failure_is_clear() -> None:
    connector = GitConnector("/nonexistent/repo", "main")
    with pytest.raises(ProcessingError, match="clone failed"):
        await connector.fetch()
