#!/usr/bin/env python3
"""Run frozen Sprint 3 cases through production v6 Query Understanding and graph logic."""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import os
import socket
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.evaluation.git_state import (
    EvaluationConfigurationError,
    capture_git_state,
)
from scripts.evaluation.jsonl import AssetValidationError, load_jsonl
from scripts.evaluation.manifest import sha256_bytes, validate_manifest
from scripts.evaluation.report import EvaluationRun, write_report_bundle


class ExternalNetworkForbidden(RuntimeError):
    """A deterministic evaluation attempted outbound network access."""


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


def _load_adapter() -> ModuleType:
    app_src = REPO_ROOT / "apps/rag-service/src"
    app_root = REPO_ROOT / "apps/rag-service"
    for import_root in (app_root, app_src):
        if str(import_root) not in sys.path:
            sys.path.insert(0, str(import_root))
    path = REPO_ROOT / "apps/rag-service/tests/evaluation/adapter.py"
    name = "knowledgeos_sprint3_evaluation_adapter"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise EvaluationConfigurationError("Sprint 3 adapter cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _timestamp() -> str:
    return datetime.now(UTC).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


async def _evaluate(
    adapter: ModuleType, cases: list[dict[str, object]]
) -> list[object]:
    catalog = adapter.load_fixture_catalog(
        REPO_ROOT / "docs/evaluation/fixtures/sprint3"
    )
    results: list[object] = []
    for case in cases:
        dependencies = adapter.Sprint3Dependencies.defaults()
        results.append(await adapter.evaluate_sprint3_case(case, catalog, dependencies))
    return results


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
        if (
            args.split == "final"
            and os.environ.get("EVALUATION_FINAL_APPROVED") != "true"
        ):
            raise EvaluationConfigurationError(
                "final split requires EVALUATION_FINAL_APPROVED=true"
            )
        state = capture_git_state(
            REPO_ROOT, requested_commit=args.requested_commit, require_clean=True
        )
        manifest_path = (REPO_ROOT / args.manifest).resolve()
        manifest = validate_manifest(REPO_ROOT, manifest_path)
        entry = next(
            (
                item
                for item in manifest.datasets
                if item.sprint == 3
                and item.kind == "dataset"
                and item.split == args.split
            ),
            None,
        )
        if entry is None:
            raise EvaluationConfigurationError(
                f"Sprint 3 {args.split} dataset is not frozen"
            )
        cases = [
            record.value for record in load_jsonl(REPO_ROOT / entry.path.as_posix())
        ]
        adapter = _load_adapter()
        started_at = _timestamp()
        with forbid_external_network():
            results = asyncio.run(_evaluate(adapter, cases))
        finished_at = _timestamp()
        classification = (
            "passed" if all(result.passed for result in results) else "quality_failed"
        )
        run = EvaluationRun(
            run_id=f"sprint3-{args.split}-{state.commit[:12]}",
            evaluation={
                "sprint": 3,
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
                "exit_classification": classification,
            },
            configuration={
                "network": "forbidden",
                "retrieval_config_version": "v6",
                "adapter": "rag-production-graph-v1",
            },
            models={
                "embedding": "deterministic-fixed-evidence-v1",
                "reranker": "deterministic-fixed-scores-v1",
                "generation": "deterministic-script-v1",
                "query_understanding": "production-v6-with-deterministic-provider-v1",
            },
            results=tuple(results),
        )
        report = write_report_bundle(run, Path(args.output_dir))
        return 0 if report["gate"]["recommendation"] == "release" else 1
    except (EvaluationConfigurationError, AssetValidationError, ValueError) as error:
        print(f"configuration error: {error}", file=sys.stderr)
        return 2
    except ExternalNetworkForbidden as error:
        print(f"infrastructure error: {error}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
