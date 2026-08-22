from __future__ import annotations

import importlib.util
import json
import socket
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[4]
RUNNER_PATH = REPO_ROOT / "scripts/run_sprint2_deterministic_evaluation.py"
SPEC = importlib.util.spec_from_file_location("sprint2_runner_under_test", RUNNER_PATH)
assert SPEC is not None and SPEC.loader is not None
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)


def test_requested_commit_mismatch_exits_configuration_error(tmp_path: Path) -> None:
    status = runner.main(
        [
            "--manifest",
            "docs/evaluation/evaluation-manifest-v1.json",
            "--split",
            "dev",
            "--requested-commit",
            "0" * 40,
            "--output-dir",
            str(tmp_path),
        ]
    )
    assert status == 2


def test_final_requires_explicit_approval(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EVALUATION_FINAL_APPROVED", raising=False)
    status = runner.main(
        [
            "--manifest",
            "docs/evaluation/evaluation-manifest-v1.json",
            "--split",
            "final",
            "--requested-commit",
            "0" * 40,
            "--output-dir",
            str(tmp_path),
        ]
    )
    assert status == 2


def test_network_guard_rejects_outbound_socket() -> None:
    with runner.forbid_external_network():
        with pytest.raises(runner.ExternalNetworkForbidden):
            socket.socket().connect(("127.0.0.1", 9))


def test_prepare_execution_rejects_manifest_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest = tmp_path / "manifest.json"
    value = json.loads(
        (REPO_ROOT / "docs/evaluation/evaluation-manifest-v1.json").read_text(encoding="utf-8")
    )
    value["datasets"][0]["bytes"] += 1
    manifest.write_text(json.dumps(value), encoding="utf-8")
    monkeypatch.setattr(
        runner,
        "capture_git_state",
        lambda *args, **kwargs: runner.GitState(commit="1" * 40, dirty=False),
    )
    with pytest.raises(runner.EvaluationConfigurationError):
        runner.prepare_execution(
            repo_root=REPO_ROOT,
            manifest_path=manifest,
            split="dev",
            requested_commit=None,
        )


def test_prepare_execution_rejects_dirty_worktree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        runner,
        "capture_git_state",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            runner.EvaluationConfigurationError("Git worktree is dirty")
        ),
    )
    with pytest.raises(runner.EvaluationConfigurationError, match="dirty"):
        runner.prepare_execution(
            repo_root=REPO_ROOT,
            manifest_path=REPO_ROOT / "docs/evaluation/evaluation-manifest-v1.json",
            split="dev",
            requested_commit=None,
        )
