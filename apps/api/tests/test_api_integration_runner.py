from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest

API_ROOT = Path(__file__).resolve().parents[1]
REPOSITORY_ROOT = API_ROOT.parents[1]
REAL_POSTGRES_TEST = API_ROOT / "tests/test_ingestion_job_active_unique_migration_postgres.py"
INTEGRATION_RUNNER = REPOSITORY_ROOT / "infra/scripts/run-api-integration-tests.sh"


def _unused_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def test_configured_but_unreachable_postgres_fails_instead_of_skipping() -> None:
    port = _unused_tcp_port()
    environment = os.environ.copy()
    environment["TEST_DATABASE_URL"] = (
        f"postgresql+asyncpg://knowledgeos_test@127.0.0.1:{port}/knowledgeos_test"
    )

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            f"{REAL_POSTGRES_TEST}::"
            "test_real_alembic_exact_valid_retry_advances_revision_outside_current_schema",
            "-q",
            "-rs",
        ],
        cwd=API_ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )

    output = result.stdout + result.stderr
    assert result.returncode != 0, output
    assert "TEST_DATABASE_URL is configured but PostgreSQL is unavailable" in output
    assert "1 skipped" not in output


def _write_fake_command(path: Path, command_name: str) -> None:
    path.write_text(
        f'#!/usr/bin/env bash\nprintf \'{command_name} %s\\n\' "$*" >> "$COMMAND_LOG"\n',
        encoding="utf-8",
    )
    path.chmod(0o755)


def test_integration_runner_executes_the_complete_api_suite_with_zero_skip_gate(
    tmp_path: Path,
) -> None:
    fake_repository = tmp_path / "repository"
    copied_runner = fake_repository / "infra/scripts/run-api-integration-tests.sh"
    copied_runner.parent.mkdir(parents=True)
    shutil.copy2(INTEGRATION_RUNNER, copied_runner)
    compose_directory = fake_repository / "infra/compose"
    compose_directory.mkdir(parents=True)
    (compose_directory / ".env.test").write_text("TEST_ENV=1\n", encoding="utf-8")
    (fake_repository / "apps/api").mkdir(parents=True)

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    _write_fake_command(fake_bin / "docker", "docker")
    _write_fake_command(fake_bin / "uv", "uv")
    command_log = tmp_path / "commands.log"
    environment = os.environ.copy()
    environment["PATH"] = f"{fake_bin}:{environment['PATH']}"
    environment["COMMAND_LOG"] = str(command_log)

    result = subprocess.run(
        ["/bin/bash", str(copied_runner)],
        cwd=fake_repository,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    commands = command_log.read_text(encoding="utf-8").splitlines()
    pytest_commands = [command for command in commands if command.startswith("uv run pytest")]
    assert pytest_commands == ["uv run pytest tests -q --fail-on-skipped"]


def test_zero_skip_gate_probe() -> None:
    if os.environ.get("KNOWLEDGEOS_FORCE_SKIP_PROBE") == "1":
        pytest.skip("intentional zero-skip gate probe")


def test_fail_on_skipped_option_returns_nonzero_for_a_skipped_test() -> None:
    environment = os.environ.copy()
    environment["KNOWLEDGEOS_FORCE_SKIP_PROBE"] = "1"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            f"{Path(__file__).resolve()}::test_zero_skip_gate_probe",
            "-q",
            "-rs",
            "--fail-on-skipped",
        ],
        cwd=API_ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )

    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    assert "integration test run rejected 1 skipped test" in output
    assert "1 skipped" in output
