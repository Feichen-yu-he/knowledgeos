#!/usr/bin/env python3
"""Validate Sprint 2 data-engineering assets without application imports."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.evaluation.jsonl import AssetValidationError, JsonlRecord, load_jsonl  # noqa: E402
from scripts.evaluation.validation import (  # noqa: E402
    duplicate_id_issues,
    validate_sprint2_records,
)

ASSETS = {
    split: ROOT / f"docs/evaluation/sprint2-data-engineering-{split}-v1.jsonl"
    for split in ("dev", "validation", "final")
}


def main() -> int:
    all_records: list[JsonlRecord] = []
    issues = []
    try:
        for split, path in ASSETS.items():
            records = load_jsonl(path)
            all_records.extend(records)
            issues.extend(validate_sprint2_records(records, split))
    except AssetValidationError as error:
        print(error, file=sys.stderr)
        return 2
    issues.extend(duplicate_id_issues(all_records))
    if issues:
        print(AssetValidationError(issues), file=sys.stderr)
        return 2
    print("Sprint 2 data-engineering assets are valid: 30 cases")
    print("  dev=14, validation=8, final=8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
