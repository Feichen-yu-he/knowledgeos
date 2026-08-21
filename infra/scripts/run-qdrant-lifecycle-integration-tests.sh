#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
compose_dir="$repo_root/infra/compose"
test_env="$compose_dir/.env.test"
project_name="knowledgeos-qdrant-lifecycle-test"

if [[ ! -f "$test_env" ]]; then
  echo "Create $test_env from .env.test.example before running Qdrant lifecycle tests." >&2
  exit 2
fi

cleanup() {
  docker compose --project-name "$project_name" --env-file "$test_env" \
    -f "$compose_dir/docker-compose.test.yml" down --remove-orphans
}
trap cleanup EXIT

docker compose --project-name "$project_name" --env-file "$test_env" \
  -f "$compose_dir/docker-compose.test.yml" up -d --wait qdrant

cd "$repo_root/apps/data-worker"
TEST_QDRANT_URL="http://127.0.0.1:6433" \
  uv run pytest integration_tests/test_qdrant_lifecycle.py -q
