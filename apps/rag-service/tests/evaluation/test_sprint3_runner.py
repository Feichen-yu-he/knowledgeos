from __future__ import annotations

import importlib.util
import socket
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[4]
RUNNER_PATH = REPO_ROOT / "scripts/run_sprint3_deterministic_evaluation.py"
SPEC = importlib.util.spec_from_file_location("sprint3_runner_under_test", RUNNER_PATH)
assert SPEC is not None and SPEC.loader is not None
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)


def test_final_requires_explicit_approval(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EVALUATION_FINAL_APPROVED", raising=False)
    assert (
        runner.main(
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
        == 2
    )


def test_network_guard_rejects_outbound_socket() -> None:
    with runner.forbid_external_network():
        with pytest.raises(runner.ExternalNetworkForbidden):
            socket.socket().connect(("127.0.0.1", 9))
