"""Fail-closed Git provenance helpers for evaluation runners."""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

_COMMIT_PATTERN = re.compile(r"^[0-9a-f]{40}$")


class EvaluationConfigurationError(ValueError):
    """Evaluation cannot start because repository provenance is invalid."""


@dataclass(frozen=True, slots=True)
class GitState:
    commit: str
    dirty: bool


def _git(repo_root: Path, *args: str, text: bool = True) -> str | bytes:
    try:
        result = subprocess.run(
            ["git", "-C", str(repo_root), *args],
            check=True,
            capture_output=True,
            text=text,
        )
    except (OSError, subprocess.CalledProcessError) as error:
        detail = getattr(error, "stderr", "") or str(error)
        raise EvaluationConfigurationError(f"Git command failed: {detail}") from error
    return result.stdout


def capture_git_state(
    repo_root: Path, requested_commit: str | None = None, require_clean: bool = False
) -> GitState:
    commit = str(_git(repo_root, "rev-parse", "HEAD")).strip()
    if not _COMMIT_PATTERN.fullmatch(commit):
        raise EvaluationConfigurationError(f"Git HEAD is not a full commit SHA: {commit!r}")
    if requested_commit is not None:
        if not _COMMIT_PATTERN.fullmatch(requested_commit) or requested_commit != commit:
            raise EvaluationConfigurationError(
                f"requested commit {requested_commit!r} does not equal HEAD {commit}"
            )
    dirty = bool(str(_git(repo_root, "status", "--porcelain=v1", "-uall")).strip())
    if require_clean and dirty:
        raise EvaluationConfigurationError("Git worktree is dirty")
    return GitState(commit=commit, dirty=dirty)


def is_ancestor(repo_root: Path, ancestor: str, descendant: str = "HEAD") -> bool:
    if not _COMMIT_PATTERN.fullmatch(ancestor):
        return False
    result = subprocess.run(
        ["git", "-C", str(repo_root), "merge-base", "--is-ancestor", ancestor, descendant],
        check=False,
        capture_output=True,
    )
    return result.returncode == 0


def read_file_at_commit(repo_root: Path, commit: str, path: str | PurePosixPath) -> bytes:
    normalized = PurePosixPath(path)
    if normalized.is_absolute() or ".." in normalized.parts:
        raise EvaluationConfigurationError("Git asset path must be normalized repository-relative")
    return bytes(_git(repo_root, "show", f"{commit}:{normalized.as_posix()}", text=False))
