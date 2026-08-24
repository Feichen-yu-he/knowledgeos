#!/usr/bin/env python3
"""Create the non-circular raw-byte manifest for frozen evaluation assets."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.evaluation.git_state import (  # noqa: E402
    EvaluationConfigurationError,
    is_ancestor,
    read_file_at_commit,
)

_COMMIT_PATTERN = re.compile(r"^[0-9a-f]{40}$")
_FROZEN_AT_PATTERN = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")
_DATASET_PATTERN = re.compile(
    r"^(?P<name>sprint(?P<sprint>[0-3])-[a-z0-9-]+?)"
    r"(?:-(?P<split>dev|validation|final))?-(?P<version>v[1-9][0-9]*)\.jsonl$"
)


class ManifestFreezeError(ValueError):
    """The evaluation asset set cannot be frozen safely."""


def discover_registered_assets(repo_root: Path) -> tuple[Path, ...]:
    evaluation = repo_root / "docs/evaluation"
    paths = [path for path in evaluation.glob("*.jsonl") if path.is_file() or path.is_symlink()]
    fixtures = evaluation / "fixtures"
    if fixtures.exists():
        paths.extend(path for path in fixtures.rglob("*") if path.is_file() or path.is_symlink())
    return tuple(sorted(paths, key=lambda path: path.relative_to(repo_root).as_posix()))


def build_manifest(repo_root: Path, frozen_commit: str, frozen_at: str) -> dict[str, object]:
    repo_root = repo_root.resolve()
    if not _COMMIT_PATTERN.fullmatch(frozen_commit):
        raise ManifestFreezeError("frozen commit must be 40 lowercase hexadecimal characters")
    if not is_ancestor(repo_root, frozen_commit):
        raise ManifestFreezeError("frozen commit must exist and be an ancestor of HEAD")
    _validate_frozen_at(frozen_at)
    paths = discover_registered_assets(repo_root)
    if not paths:
        raise ManifestFreezeError("no evaluation assets were discovered")
    datasets = [_dataset_metadata(repo_root, path) for path in paths if path.suffix == ".jsonl"]
    entries = [_entry_for_path(repo_root, path, frozen_commit, datasets) for path in paths]
    return {
        "manifest_version": "1",
        "frozen_at": frozen_at,
        "frozen_commit": frozen_commit,
        "datasets": entries,
    }


def write_manifest(path: Path, manifest: dict[str, object]) -> None:
    data = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_bytes(data)
    temporary.replace(path)


def _entry_for_path(
    repo_root: Path,
    path: Path,
    frozen_commit: str,
    datasets: list[dict[str, object]],
) -> dict[str, object]:
    relative = path.relative_to(repo_root)
    normalized = PurePosixPath(relative.as_posix())
    if _contains_symlink(repo_root, normalized):
        raise ManifestFreezeError(f"symbolic link evaluation asset is forbidden: {normalized}")
    try:
        current = path.read_bytes()
    except OSError as error:
        raise ManifestFreezeError(
            f"evaluation asset cannot be read: {normalized}: {error}"
        ) from error
    if not current:
        raise ManifestFreezeError(f"zero-byte evaluation asset is forbidden: {normalized}")
    try:
        frozen = read_file_at_commit(repo_root, frozen_commit, normalized)
    except EvaluationConfigurationError as error:
        raise ManifestFreezeError(
            f"evaluation asset is absent from frozen commit: {normalized}"
        ) from error
    if current != frozen:
        raise ManifestFreezeError(f"evaluation asset differs from frozen commit: {normalized}")
    metadata = (
        _dataset_metadata(repo_root, path)
        if path.suffix == ".jsonl"
        else _fixture_metadata(path, datasets)
    )
    return {
        **metadata,
        "path": normalized.as_posix(),
        "bytes": len(current),
        "sha256": hashlib.sha256(current).hexdigest(),
        "status": "frozen",
        "kind": "dataset" if path.suffix == ".jsonl" else "fixture",
    }


def _dataset_metadata(repo_root: Path, path: Path) -> dict[str, object]:
    match = _DATASET_PATTERN.fullmatch(path.name)
    if match is None:
        relative = path.relative_to(repo_root).as_posix()
        raise ManifestFreezeError(f"evaluation dataset filename is not versioned: {relative}")
    return {
        "sprint": int(match["sprint"]),
        "name": match["name"],
        "version": match["version"],
        "split": match["split"] or "all",
    }


def _fixture_metadata(path: Path, datasets: list[dict[str, object]]) -> dict[str, object]:
    parent = path.parent.name
    if not re.fullmatch(r"sprint[0-3]", parent):
        raise ManifestFreezeError(f"fixture must be under a versioned sprint directory: {path}")
    sprint = int(parent.removeprefix("sprint"))
    candidates = {
        (str(item["name"]), str(item["version"])) for item in datasets if item["sprint"] == sprint
    }
    if len(candidates) != 1:
        raise ManifestFreezeError(
            f"fixture sprint {sprint} has ambiguous dataset ownership: {path}"
        )
    name, version = candidates.pop()
    return {
        "sprint": sprint,
        "name": name,
        "version": version,
        "split": "all",
    }


def _contains_symlink(repo_root: Path, relative: PurePosixPath) -> bool:
    current = repo_root
    for part in relative.parts:
        current /= part
        if current.is_symlink():
            return True
    return False


def _validate_frozen_at(value: str) -> None:
    if not _FROZEN_AT_PATTERN.fullmatch(value):
        raise ManifestFreezeError("frozen_at must be a UTC RFC 3339 timestamp with seconds")
    try:
        datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError as error:
        raise ManifestFreezeError("frozen_at is not a valid calendar timestamp") from error


def _now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--frozen-commit", required=True)
    parser.add_argument("--frozen-at", default=_now())
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        manifest = build_manifest(ROOT, args.frozen_commit, args.frozen_at)
        write_manifest(args.output.resolve(), manifest)
    except (ManifestFreezeError, OSError) as error:
        print(error, file=sys.stderr)
        return 2
    print(f"Frozen {len(manifest['datasets'])} evaluation assets at {args.frozen_commit}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
