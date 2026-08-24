#!/usr/bin/env bash
set -euo pipefail

# This runner only starts tmpfs-backed services in docker-compose.test.yml. It never calls
# `down -v`, and it never names or joins the development Compose project.
repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
compose_dir="$repo_root/infra/compose"
test_env="$compose_dir/.env.test"

if [[ ! -f "$test_env" ]]; then
  echo "Create $test_env from .env.test.example before running isolated integration tests." >&2
  exit 2
fi

volumes_before="$(docker volume ls --quiet | LC_ALL=C sort)"

cleanup() {
  original_status=$?
  trap - EXIT
  set +e
  docker compose --project-name knowledgeos-api-test --env-file "$test_env" \
    -f "$compose_dir/docker-compose.test.yml" down --remove-orphans
  cleanup_status=$?

  volumes_after="$(docker volume ls --quiet | LC_ALL=C sort)"
  volume_snapshot_status=$?
  if (( volume_snapshot_status != 0 )); then
    echo "Unable to verify Docker volumes after isolated integration cleanup." >&2
    cleanup_status=1
  else
    new_volumes="$(
      comm -13 \
        <(printf '%s\n' "$volumes_before") \
        <(printf '%s\n' "$volumes_after")
    )"
    if [[ -n "$new_volumes" ]]; then
      echo "Isolated integration run created Docker volume(s):" >&2
      printf '%s\n' "$new_volumes" >&2
      cleanup_status=1
    fi
  fi

  if (( original_status != 0 )); then
    exit "$original_status"
  fi
  exit "$cleanup_status"
}
trap cleanup EXIT

docker compose --project-name knowledgeos-api-test --env-file "$test_env" \
  -f "$compose_dir/docker-compose.test.yml" up -d --wait

export TEST_DATABASE_URL="postgresql+asyncpg://knowledgeos_test:knowledgeos_test@127.0.0.1:5543/knowledgeos_test"
export TEST_REDIS_URL="redis://127.0.0.1:6480/15"
export TEST_OBJECT_STORAGE_BUCKET="knowledgeos-api-integration-test"
export TEST_QDRANT_COLLECTION_NAME="knowledgeos-api-integration-test-v1"
export OBJECT_STORAGE_ENDPOINT_URL="http://127.0.0.1:9100"
export OBJECT_STORAGE_ACCESS_KEY="knowledgeos-test"
export OBJECT_STORAGE_SECRET_KEY="knowledgeos-test-password"
export OBJECT_STORAGE_REGION="us-east-1"
export OBJECT_STORAGE_USE_SSL="false"
export OBJECT_STORAGE_TLS_VERIFY="false"
export QDRANT_URL="http://127.0.0.1:6433"

# The guard in tests/conftest.py rejects development-resource reuse.  Leave these values distinct
# until pytest replaces them with the TEST_* values at import time.
export DATABASE_URL="postgresql+asyncpg://knowledgeos_test:knowledgeos_test@127.0.0.1:5543/knowledgeos_dev"
export REDIS_URL="redis://127.0.0.1:6480/0"
export OBJECT_STORAGE_BUCKET="knowledgeos-documents"
export QDRANT_COLLECTION_NAME="knowledgeos-bge-m3-v1"

cd "$repo_root/apps/api"
DATABASE_URL="$TEST_DATABASE_URL" uv run alembic upgrade head
uv run python scripts/prepare_isolated_test_infrastructure.py
junit_path="$repo_root/artifacts/evaluation/api-integration/api-integration-junit.xml"
mkdir -p "$(dirname "$junit_path")"
set +e
uv run pytest tests -q --fail-on-skipped --junitxml="$junit_path"
pytest_status=$?
set -e

set +e
python3 "$repo_root/scripts/assert_pytest_junit.py" "$junit_path" \
  --require-tests --max-failures 0 --max-errors 0 --max-skips 0
junit_status=$?
set -e

if [[ "$pytest_status" -ne 0 ]]; then
  exit "$pytest_status"
fi
exit "$junit_status"
