"""Raw-byte evaluation manifest loading and provenance enforcement."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath

from scripts.evaluation.git_state import (
    EvaluationConfigurationError,
    is_ancestor,
    read_file_at_commit,
)
from scripts.evaluation.jsonl import AssetValidationError, ValidationIssue

_SHA_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_COMMIT_PATTERN = re.compile(r"^[0-9a-f]{40}$")
_SPLITS = {"dev", "validation", "final", "all"}
_KINDS = {"dataset", "fixture"}
_NAME_PATTERN = re.compile(r"^[a-z0-9-]+$")
_VERSION_PATTERN = re.compile(r"^v[1-9][0-9]*$")
_FROZEN_AT_PATTERN = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")


@dataclass(frozen=True, slots=True)
class ManifestEntry:
    sprint: int
    name: str
    version: str
    split: str
    path: PurePosixPath
    bytes: int
    sha256: str
    status: str
    kind: str


@dataclass(frozen=True, slots=True)
class EvaluationManifest:
    manifest_version: str
    frozen_at: str
    frozen_commit: str
    datasets: tuple[ManifestEntry, ...]


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_manifest(path: Path) -> EvaluationManifest:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise AssetValidationError(f"{path} invalid manifest JSON: {error}") from error
    if not isinstance(value, dict) or set(value) != {
        "manifest_version",
        "frozen_at",
        "frozen_commit",
        "datasets",
    }:
        raise AssetValidationError(f"{path} manifest has unknown or missing top-level fields")
    if value["manifest_version"] != "1" or not isinstance(value["frozen_at"], str):
        raise AssetValidationError(f"{path} manifest_version/frozen_at is invalid")
    if not _FROZEN_AT_PATTERN.fullmatch(value["frozen_at"]):
        raise AssetValidationError(f"{path} frozen_at must be a UTC timestamp with seconds")
    try:
        datetime.strptime(value["frozen_at"], "%Y-%m-%dT%H:%M:%SZ")
    except ValueError as error:
        raise AssetValidationError(f"{path} frozen_at is not a calendar timestamp") from error
    if not isinstance(value["frozen_commit"], str) or not _COMMIT_PATTERN.fullmatch(
        value["frozen_commit"]
    ):
        raise AssetValidationError(f"{path} frozen_commit must be 40 lowercase hex characters")
    if not isinstance(value["datasets"], list) or not value["datasets"]:
        raise AssetValidationError(f"{path} datasets must be a non-empty array")
    entries: list[ManifestEntry] = []
    expected_fields = {
        "sprint",
        "name",
        "version",
        "split",
        "path",
        "bytes",
        "sha256",
        "status",
        "kind",
    }
    for index, item in enumerate(value["datasets"]):
        if not isinstance(item, dict) or set(item) != expected_fields:
            raise AssetValidationError(f"{path} datasets[{index}] has unknown or missing fields")
        try:
            entry = ManifestEntry(
                sprint=item["sprint"],
                name=item["name"],
                version=item["version"],
                split=item["split"],
                path=PurePosixPath(item["path"]),
                bytes=item["bytes"],
                sha256=item["sha256"],
                status=item["status"],
                kind=item["kind"],
            )
        except (TypeError, ValueError) as error:
            raise AssetValidationError(
                f"{path} datasets[{index}] has invalid field types"
            ) from error
        entries.append(entry)
    return EvaluationManifest(
        manifest_version="1",
        frozen_at=value["frozen_at"],
        frozen_commit=value["frozen_commit"],
        datasets=tuple(entries),
    )


def validate_manifest(repo_root: Path, manifest_path: Path) -> EvaluationManifest:
    manifest = load_manifest(manifest_path)
    issues: list[ValidationIssue] = []
    if not is_ancestor(repo_root, manifest.frozen_commit):
        issues.append(_issue(manifest_path, "frozen_commit is not an ancestor of HEAD"))
    seen: set[str] = set()
    registered: set[str] = set()
    declared_paths = [entry.path.as_posix() for entry in manifest.datasets]
    if declared_paths != sorted(declared_paths):
        issues.append(_issue(manifest_path, "manifest datasets must be sorted by path"))
    for entry in manifest.datasets:
        path_text = entry.path.as_posix()
        if (
            entry.path.is_absolute()
            or ".." in entry.path.parts
            or path_text != str(entry.path)
            or not path_text.startswith("docs/evaluation/")
        ):
            issues.append(
                _issue(
                    manifest_path,
                    f"path must be normalized repository-relative: {path_text}",
                )
            )
            continue
        if path_text in seen:
            issues.append(_issue(manifest_path, f"duplicate manifest path: {path_text}"))
        seen.add(path_text)
        registered.add(path_text)
        if entry.split not in _SPLITS or entry.kind not in _KINDS or entry.status != "frozen":
            issues.append(_issue(manifest_path, f"invalid enum value for {path_text}"))
        if not isinstance(entry.name, str) or not _NAME_PATTERN.fullmatch(entry.name):
            issues.append(_issue(manifest_path, f"invalid name for {path_text}"))
        if not isinstance(entry.version, str) or not _VERSION_PATTERN.fullmatch(entry.version):
            issues.append(_issue(manifest_path, f"invalid version for {path_text}"))
        if not isinstance(entry.sprint, int) or entry.sprint < 0:
            issues.append(_issue(manifest_path, f"invalid sprint for {path_text}"))
        if not isinstance(entry.bytes, int) or entry.bytes <= 0:
            issues.append(_issue(manifest_path, f"byte length must be positive for {path_text}"))
        if not isinstance(entry.sha256, str) or not _SHA_PATTERN.fullmatch(entry.sha256):
            issues.append(_issue(manifest_path, f"SHA-256 must be lowercase hex for {path_text}"))
        current_path = repo_root / path_text
        if current_path.is_symlink() or not current_path.resolve().is_relative_to(
            repo_root.resolve()
        ):
            issues.append(_issue(manifest_path, f"symbolic link asset is forbidden: {path_text}"))
            continue
        try:
            current = current_path.read_bytes()
        except OSError:
            issues.append(_issue(manifest_path, f"registered asset is missing: {path_text}"))
            continue
        if len(current) != entry.bytes:
            issues.append(_issue(manifest_path, f"byte length mismatch for {path_text}"))
        if sha256_bytes(current) != entry.sha256:
            issues.append(_issue(manifest_path, f"SHA-256 mismatch for {path_text}"))
        try:
            frozen = read_file_at_commit(repo_root, manifest.frozen_commit, path_text)
        except EvaluationConfigurationError:
            issues.append(_issue(manifest_path, f"asset missing at frozen commit: {path_text}"))
        else:
            if frozen != current:
                issues.append(
                    _issue(manifest_path, f"asset differs from frozen commit: {path_text}")
                )
    discovered = {
        path.relative_to(repo_root).as_posix()
        for path in (repo_root / "docs/evaluation").glob("*.jsonl")
        if path.is_file()
    }
    fixture_root = repo_root / "docs/evaluation/fixtures"
    if fixture_root.exists():
        discovered.update(
            path.relative_to(repo_root).as_posix()
            for path in fixture_root.rglob("*")
            if path.is_file()
        )
    for path in sorted(discovered - registered):
        issues.append(_issue(manifest_path, f"unregistered evaluation asset: {path}"))
    for path in sorted(registered - discovered):
        issues.append(_issue(manifest_path, f"manifest path is outside discovered assets: {path}"))
    if issues:
        raise AssetValidationError(issues)
    return manifest


def _issue(path: Path, reason: str) -> ValidationIssue:
    return ValidationIssue(path, None, None, reason)
