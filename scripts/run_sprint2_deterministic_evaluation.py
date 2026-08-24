#!/usr/bin/env python3
"""Run frozen Sprint 2 cases through production data-engineering logic."""

from __future__ import annotations

import argparse
import importlib.util
import os
import socket
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.evaluation.git_state import (
    EvaluationConfigurationError,
    GitState,
    capture_git_state,
)
from scripts.evaluation.jsonl import AssetValidationError, load_jsonl
from scripts.evaluation.manifest import (
    EvaluationManifest,
    sha256_bytes,
    validate_manifest,
)
from scripts.evaluation.report import EvaluationRun, write_report_bundle


class ExternalNetworkForbidden(RuntimeError):
    """A deterministic evaluation attempted outbound network access."""


class InfrastructureFailure(RuntimeError):
    """Configured deterministic-test infrastructure is unavailable."""


@contextmanager
def forbid_external_network() -> Iterator[None]:
    original_socket = socket.socket

    class GuardedSocket(original_socket):
        def connect(self, address):  # type: ignore[no-untyped-def]
            if self.family != socket.AF_UNIX:
                raise ExternalNetworkForbidden("external network is forbidden")
            return super().connect(address)

        def connect_ex(self, address):  # type: ignore[no-untyped-def]
            if self.family != socket.AF_UNIX:
                raise ExternalNetworkForbidden("external network is forbidden")
            return super().connect_ex(address)

    socket.socket = GuardedSocket
    try:
        yield
    finally:
        socket.socket = original_socket


def prepare_execution(
    *, repo_root: Path, manifest_path: Path, split: str, requested_commit: str | None
) -> tuple[GitState, EvaluationManifest]:
    if split == "final" and os.environ.get("EVALUATION_FINAL_APPROVED") != "true":
        raise EvaluationConfigurationError(
            "final split requires EVALUATION_FINAL_APPROVED=true"
        )
    state = capture_git_state(
        repo_root, requested_commit=requested_commit, require_clean=True
    )
    try:
        manifest = validate_manifest(repo_root, manifest_path)
    except AssetValidationError as error:
        raise EvaluationConfigurationError(str(error)) from error
    if not any(
        entry.sprint == 2 and entry.kind == "dataset" and entry.split == split
        for entry in manifest.datasets
    ):
        raise EvaluationConfigurationError(f"Sprint 2 {split} dataset is not frozen")
    return state, manifest


def _load_adapter(repo_root: Path) -> ModuleType:
    app_src = repo_root / "apps/data-worker/src"
    if str(app_src) not in sys.path:
        sys.path.insert(0, str(app_src))
    path = repo_root / "apps/data-worker/tests/evaluation/adapter.py"
    name = "knowledgeos_sprint2_evaluation_adapter"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise EvaluationConfigurationError("Sprint 2 adapter cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _load_cases(repo_root: Path, path: Path) -> list[dict[str, object]]:
    return [record.value for record in load_jsonl(path)]


def _all_sprint2_cases(
    repo_root: Path, manifest: EvaluationManifest
) -> dict[str, dict[str, object]]:
    cases: dict[str, dict[str, object]] = {}
    for entry in manifest.datasets:
        if entry.sprint == 2 and entry.kind == "dataset":
            for case in _load_cases(repo_root, repo_root / entry.path.as_posix()):
                cases[str(case["id"])] = case
    return cases


def _enforce_monotonic_pairs(
    results: list[object],
    current_cases: list[dict[str, object]],
    all_cases: dict[str, dict[str, object]],
    adapter: ModuleType,
    repo_root: Path,
) -> list[object]:
    current_results = {result.id: result for result in results}
    dependencies = adapter.Sprint2Dependencies.defaults()
    updated: list[object] = []
    for case, result in zip(current_cases, results, strict=True):
        if case["category"] != "quality_score":
            updated.append(result)
            continue
        expected = case["expected"]
        pair_id = str(expected["monotonic_pair_id"])
        pair = current_results.get(pair_id)
        if pair is None:
            pair = adapter.evaluate_sprint2_case(
                all_cases[pair_id], repo_root, dependencies
            )
        score = float(result.actual["quality_score"])
        pair_score = float(pair.actual["quality_score"])
        relation = expected["monotonic_relation"]
        holds = score >= pair_score if relation == "gte" else score <= pair_score
        if holds:
            updated.append(result)
        else:
            updated.append(
                replace(
                    result,
                    passed=False,
                    failure_reasons=(
                        *result.failure_reasons,
                        "quality_monotonic_relation_failed",
                    ),
                )
            )
    return updated


def _timestamp() -> str:
    return datetime.now(UTC).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", required=True)
    parser.add_argument(
        "--split", choices=("dev", "validation", "final"), required=True
    )
    parser.add_argument("--requested-commit", required=True)
    parser.add_argument("--output-dir", required=True)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    try:
        args = _parse_args(argv)
        manifest_path = (REPO_ROOT / args.manifest).resolve()
        state, manifest = prepare_execution(
            repo_root=REPO_ROOT,
            manifest_path=manifest_path,
            split=args.split,
            requested_commit=args.requested_commit,
        )
        entry = next(
            item
            for item in manifest.datasets
            if item.sprint == 2 and item.kind == "dataset" and item.split == args.split
        )
        cases = _load_cases(REPO_ROOT, REPO_ROOT / entry.path.as_posix())
        adapter = _load_adapter(REPO_ROOT)
        started_at = _timestamp()
        with forbid_external_network():
            dependencies = adapter.Sprint2Dependencies.defaults()
            results = [
                adapter.evaluate_sprint2_case(case, REPO_ROOT, dependencies)
                for case in cases
            ]
            results = _enforce_monotonic_pairs(
                results,
                cases,
                _all_sprint2_cases(REPO_ROOT, manifest),
                adapter,
                REPO_ROOT,
            )
        finished_at = _timestamp()
        execution_classification = (
            "passed" if all(result.passed for result in results) else "quality_failed"
        )
        run = EvaluationRun(
            run_id=f"sprint2-{args.split}-{state.commit[:12]}",
            evaluation={
                "sprint": 2,
                "dataset": entry.name,
                "version": entry.version,
                "split": args.split,
                "dataset_sha256": entry.sha256,
                "manifest_sha256": sha256_bytes(manifest_path.read_bytes()),
            },
            git={"commit": state.commit, "dirty": state.dirty},
            execution={
                "started_at": started_at,
                "finished_at": finished_at,
                "duration_ms": sum(result.latency_ms for result in results),
                "mode": "deterministic",
                "exit_classification": execution_classification,
            },
            configuration={
                "network": "forbidden",
                "adapter": "data-worker-production-logic-v1",
            },
            models={
                "embedding": "not_applicable",
                "reranker": "not_applicable",
                "generation": "not_applicable",
                "query_understanding": "not_applicable",
            },
            results=tuple(results),
        )
        report = write_report_bundle(run, Path(args.output_dir))
        return 0 if report["gate"]["recommendation"] == "release" else 1
    except (EvaluationConfigurationError, AssetValidationError, ValueError) as error:
        print(f"configuration error: {error}", file=sys.stderr)
        return 2
    except InfrastructureFailure as error:
        print(f"infrastructure error: {error}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
