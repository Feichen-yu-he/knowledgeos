#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
requested_commit="${EVALUATION_REQUESTED_COMMIT:-$(git -C "$repo_root" rev-parse HEAD)}"
overall_status=0

run_one() {
  local sprint="$1"
  local split="$2"
  local project="$3"
  local runner
  if [[ "$sprint" -eq 2 ]]; then
    runner="$repo_root/scripts/run_sprint2_deterministic_evaluation.py"
  else
    runner="$repo_root/scripts/run_sprint3_deterministic_evaluation.py"
  fi
  local output="$repo_root/artifacts/evaluation/sprint${sprint}-${split}"
  local status=0
  local report_status=0

  set +e
  PYTHONPATH="$repo_root/apps/$project/src:$repo_root/scripts" \
    uv run --project "$repo_root/apps/$project" python "$runner" \
      --manifest docs/evaluation/evaluation-manifest-v1.json \
      --split "$split" \
      --requested-commit "$requested_commit" \
      --output-dir "$output"
  status=$?
  set -e

  if [[ -f "$output/report.json" ]]; then
    set +e
    python3 "$repo_root/scripts/validate_evaluation_report.py" "$output/report.json"
    report_status=$?
    set -e
    if [[ "$report_status" -gt 1 ]]; then
      status=2
    fi
  elif [[ "$status" -le 1 ]]; then
    status=2
  fi

  if [[ "$status" -eq 3 ]]; then
    overall_status=3
  elif [[ "$status" -eq 2 && "$overall_status" -ne 3 ]]; then
    overall_status=2
  elif [[ "$status" -eq 1 && "$overall_status" -eq 0 ]]; then
    overall_status=1
  fi
}

for split in dev validation; do
  run_one 2 "$split" data-worker
  run_one 3 "$split" rag-service
done

exit "$overall_status"
