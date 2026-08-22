from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

import pytest

API_ROOT = Path(__file__).resolve().parents[1]
REPOSITORY_ROOT = API_ROOT.parents[1]
REAL_POSTGRES_TEST = API_ROOT / "tests/test_ingestion_job_active_unique_migration_postgres.py"
INTEGRATION_RUNNER = REPOSITORY_ROOT / "infra/scripts/run-api-integration-tests.sh"
TEST_INFRASTRUCTURE_ENVIRONMENT_VARIABLES = (
    "TEST_DATABASE_URL",
    "TEST_REDIS_URL",
    "TEST_OBJECT_STORAGE_BUCKET",
    "TEST_QDRANT_COLLECTION_NAME",
)
DEVELOPMENT_INFRASTRUCTURE_ENVIRONMENT_VARIABLES = (
    "DATABASE_URL",
    "REDIS_URL",
    "OBJECT_STORAGE_BUCKET",
    "QDRANT_COLLECTION_NAME",
)


def _clean_subprocess_environment(**overrides: str) -> dict[str, str]:
    environment = os.environ.copy()
    for name in (
        *TEST_INFRASTRUCTURE_ENVIRONMENT_VARIABLES,
        *DEVELOPMENT_INFRASTRUCTURE_ENVIRONMENT_VARIABLES,
    ):
        environment.pop(name, None)
    environment.update(overrides)
    return environment


def test_configured_but_unreachable_postgres_fails_instead_of_skipping(
    tmp_path: Path,
) -> None:
    missing_socket_directory = tmp_path / "missing-postgres-socket"
    environment = _clean_subprocess_environment(
        TEST_DATABASE_URL=(
            "postgresql+asyncpg://knowledgeos_test@/knowledgeos_test"
            f"?host={quote(str(missing_socket_directory), safe='')}"
        )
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
    body = f'#!/usr/bin/env bash\nprintf \'{command_name} %s\\n\' "$*" >> "$COMMAND_LOG"\n'
    if command_name == "uv":
        body += (
            'for argument in "$@"; do\n'
            '  case "$argument" in\n'
            '    --junitxml=*) junit_path="${argument#--junitxml=}"; '
            'mkdir -p "$(dirname "$junit_path")"; '
            'printf \'<testsuite tests="4" failures="0" errors="0" skipped="0"/>\\n\' '
            '> "$junit_path" ;;\n'
            "  esac\n"
            "done\n"
        )
    path.write_text(body, encoding="utf-8")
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
    _write_fake_command(fake_bin / "python3", "python3")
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
    assert len(pytest_commands) == 1
    assert pytest_commands[0].startswith("uv run pytest tests -q --fail-on-skipped --junitxml=")
    assert pytest_commands[0].endswith(
        "/artifacts/evaluation/api-integration/api-integration-junit.xml"
    )
    junit_commands = [command for command in commands if command.startswith("python3 ")]
    assert len(junit_commands) == 1
    assert "scripts/assert_pytest_junit.py" in junit_commands[0]
    assert "--require-tests --max-failures 0 --max-errors 0 --max-skips 0" in junit_commands[0]


def test_zero_skip_gate_probe() -> None:
    if os.environ.get("KNOWLEDGEOS_FORCE_SKIP_PROBE") == "1":
        pytest.skip("intentional zero-skip gate probe")


def test_fail_on_skipped_option_returns_nonzero_for_a_skipped_test() -> None:
    environment = _clean_subprocess_environment(KNOWLEDGEOS_FORCE_SKIP_PROBE="1")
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
