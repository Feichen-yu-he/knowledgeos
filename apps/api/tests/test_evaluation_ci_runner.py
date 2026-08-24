from __future__ import annotations

from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = REPO_ROOT / ".github/workflows/quality.yml"
DETERMINISTIC_RUNNER = REPO_ROOT / "infra/scripts/run-evaluation-deterministic.sh"
TEST_COMPOSE = REPO_ROOT / "infra/compose/docker-compose.test.yml"


def test_quality_workflow_enforces_all_evaluation_layers() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    for validator in (
        "validate_sprint0_evaluation.py",
        "validate_sprint1_evaluation.py",
        "validate_sprint2_data_engineering.py",
        "validate_sprint3_query_evaluation.py",
        "validate_evaluation_manifest.py",
    ):
        assert validator in text
    assert "evaluation-deterministic:" in text
    assert "bash infra/scripts/run-evaluation-deterministic.sh" in text
    assert "api-integration:" in text
    assert text.count("if: always()") >= 3
    assert text.count("actions/upload-artifact@v4") >= 3


def test_deterministic_runner_executes_both_sprints_without_final() -> None:
    text = DETERMINISTIC_RUNNER.read_text(encoding="utf-8")
    assert "run_sprint2_deterministic_evaluation.py" in text
    assert "run_sprint3_deterministic_evaluation.py" in text
    assert "validate_evaluation_report.py" in text
    assert "for split in dev validation" in text
    assert "--split final" not in text
    assert "EVALUATION_FINAL_APPROVED" not in text


def test_api_integration_compose_declares_only_ephemeral_data_mounts() -> None:
    compose = yaml.safe_load(TEST_COMPOSE.read_text(encoding="utf-8"))
    assert "volumes" not in compose

    expected_targets = {
        "postgres": {"/var/lib/postgresql/data"},
        "redis": {"/data"},
        "minio": {"/data"},
        "qdrant": {"/qdrant/storage"},
    }
    for service_name, expected in expected_targets.items():
        service = compose["services"][service_name]
        volume_targets = {
            mount["target"] for mount in service.get("volumes", []) if mount.get("type") == "tmpfs"
        }
        short_targets = set(service.get("tmpfs", []))
        assert volume_targets | short_targets == expected
        assert len(service.get("volumes", [])) + len(short_targets) == 1
