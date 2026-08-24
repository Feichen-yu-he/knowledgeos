#!/usr/bin/env python3
"""Validate Sprint 3 v6 Query Understanding and safety assets."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.evaluation.jsonl import AssetValidationError, JsonlRecord, load_jsonl  # noqa: E402
from scripts.evaluation.validation import (  # noqa: E402
    duplicate_id_issues,
    validate_sprint3_records,
)

ASSETS = {
    split: ROOT / f"docs/evaluation/sprint3-query-{split}-v1.jsonl"
    for split in ("dev", "validation", "final")
}


def main() -> int:
    all_records: list[JsonlRecord] = []
    issues = []
    try:
        for split, path in ASSETS.items():
            records = load_jsonl(path)
            all_records.extend(records)
            issues.extend(validate_sprint3_records(records, split))
    except AssetValidationError as error:
        print(error, file=sys.stderr)
        return 2
    issues.extend(duplicate_id_issues(all_records))
    if issues:
        print(AssetValidationError(issues), file=sys.stderr)
        return 2
    print("Sprint 3 query assets are valid: 48 cases")
    print("  dev=24, validation=12, final=12")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
