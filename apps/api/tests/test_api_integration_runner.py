from __future__ import annotations

import os
import shutil
import socket
import struct
import subprocess
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote

import pytest

API_ROOT = Path(__file__).resolve().parents[1]
REPOSITORY_ROOT = API_ROOT.parents[1]
REAL_POSTGRES_TEST = API_ROOT / "tests/test_ingestion_job_active_unique_migration_postgres.py"
REAL_OBJECT_WRITE_TEST = API_ROOT / "tests/test_object_write_integration.py"
REAL_ROUTE_TEST = API_ROOT / "tests/test_lineage_routes.py"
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


@contextmanager
def _postgres_reports_unavailable() -> Iterator[int]:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    listener.settimeout(0.1)
    stop = threading.Event()

    def read_exact(connection: socket.socket, length: int) -> bytes:
        result = b""
        while len(result) < length:
            chunk = connection.recv(length - len(result))
            if not chunk:
                raise ConnectionError("PostgreSQL probe disconnected")
            result += chunk
        return result

    def reject_connection(connection: socket.socket) -> None:
        connection.settimeout(1)
        while True:
            message_length = struct.unpack("!I", read_exact(connection, 4))[0]
            payload = read_exact(connection, message_length - 4)
            if message_length == 8 and struct.unpack("!I", payload)[0] in {
                80877103,
                80877104,
            }:
                connection.sendall(b"N")
                continue
            error_fields = b"SFATAL\x00C57P03\x00MPostgreSQL is unavailable\x00\x00"
            connection.sendall(b"E" + struct.pack("!I", len(error_fields) + 4) + error_fields)
            return

    def serve() -> None:
        while not stop.is_set():
            try:
                connection, _ = listener.accept()
            except TimeoutError:
                continue
            with connection:
                try:
                    reject_connection(connection)
                except (ConnectionError, OSError, TimeoutError):
                    pass

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield listener.getsockname()[1]
    finally:
        stop.set()
        listener.close()
        thread.join(timeout=1)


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


def test_complete_configuration_with_unreachable_postgres_fails_a_route_fixture() -> None:
    with _postgres_reports_unavailable() as postgres_port:
        environment = _clean_subprocess_environment(
            TEST_DATABASE_URL=(
                "postgresql+asyncpg://knowledgeos_test:knowledgeos_test@"
                f"127.0.0.1:{postgres_port}/knowledgeos_test"
            ),
            TEST_REDIS_URL="redis://127.0.0.1:1/15",
            TEST_OBJECT_STORAGE_BUCKET="knowledgeos-unreachable-route-test",
            TEST_QDRANT_COLLECTION_NAME="knowledgeos-unreachable-route-test-v1",
        )

        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                f"{REAL_ROUTE_TEST}::test_lineage_requires_admin",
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
    assert "\nPostgreSQL is unavailable\n" in output
    assert "skipped" not in output.lower()
    assert "usageerror" not in output.lower()


def test_partially_configured_infrastructure_fails_instead_of_skipping() -> None:
    environment = _clean_subprocess_environment(
        TEST_OBJECT_STORAGE_BUCKET="knowledgeos-partial-integration-test",
        OBJECT_STORAGE_ENDPOINT_URL="http://127.0.0.1:1",
        OBJECT_STORAGE_ACCESS_KEY="test-access-key",
        OBJECT_STORAGE_SECRET_KEY="test-secret-key",
    )

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            f"{REAL_OBJECT_WRITE_TEST}::test_real_minio_conditional_put_preserves_first_body",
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
    assert "isolated test infrastructure is incomplete" in output
    assert "TEST_DATABASE_URL" in output
    assert "TEST_REDIS_URL" in output
    assert "TEST_QDRANT_COLLECTION_NAME" in output
    assert "skipped" not in output.lower()


def test_configured_but_unreachable_minio_fails_instead_of_skipping_or_usage_error() -> None:
    environment = _clean_subprocess_environment(
        TEST_DATABASE_URL=(
            "postgresql+asyncpg://knowledgeos_test:knowledgeos_test@127.0.0.1:1/knowledgeos_test"
        ),
        TEST_REDIS_URL="redis://127.0.0.1:1/15",
        TEST_OBJECT_STORAGE_BUCKET="knowledgeos-unreachable-integration-test",
        TEST_QDRANT_COLLECTION_NAME="knowledgeos-unreachable-integration-test-v1",
        OBJECT_STORAGE_ENDPOINT_URL="http://127.0.0.1:1",
        OBJECT_STORAGE_ACCESS_KEY="test-access-key",
        OBJECT_STORAGE_SECRET_KEY="test-secret-key",
        OBJECT_STORAGE_OPERATION_TIMEOUT_SECONDS="0.1",
    )

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            f"{REAL_OBJECT_WRITE_TEST}::test_real_minio_conditional_put_preserves_first_body",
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
    assert result.returncode == int(pytest.ExitCode.TESTS_FAILED), output
    assert result.returncode != int(pytest.ExitCode.USAGE_ERROR), output
    assert "\nObject storage is unavailable\n" in output
    assert "skipped" not in output.lower()
    assert "usageerror" not in output.lower()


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


def _write_volume_leak_fake_docker(path: Path) -> None:
    path.write_text(
        """#!/usr/bin/env bash
printf 'docker %s\\n' "$*" >> "$COMMAND_LOG"
if [[ "$*" == "volume ls --quiet" ]]; then
  printf 'existing-volume\\n'
  if [[ -e "$VOLUME_SNAPSHOT_STATE" ]]; then
    printf 'leaked-test-volume\\n'
  else
    : > "$VOLUME_SNAPSHOT_STATE"
  fi
fi
""",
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


def test_integration_runner_fails_when_a_new_docker_volume_remains(tmp_path: Path) -> None:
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
    _write_volume_leak_fake_docker(fake_bin / "docker")
    _write_fake_command(fake_bin / "uv", "uv")
    environment = os.environ.copy()
    environment["PATH"] = f"{fake_bin}:{environment['PATH']}"
    environment["COMMAND_LOG"] = str(tmp_path / "commands.log")
    environment["VOLUME_SNAPSHOT_STATE"] = str(tmp_path / "volume-snapshot-state")

    result = subprocess.run(
        ["/bin/bash", str(copied_runner)],
        cwd=fake_repository,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )

    output = result.stdout + result.stderr
    assert result.returncode != 0, output
    assert "isolated integration run created docker volume(s)" in output.lower()
    assert "leaked-test-volume" in output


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
