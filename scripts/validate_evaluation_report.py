#!/usr/bin/env python3
"""Validate one unified evaluation report and return the common gate exit code."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.evaluation.report import ReportValidationError, validate_report  # noqa: E402


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: validate_evaluation_report.py REPORT", file=sys.stderr)
        return 2
    path = Path(sys.argv[1])
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        report = validate_report(value)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ReportValidationError) as error:
        print(f"invalid evaluation report: {error}", file=sys.stderr)
        return 2
    recommendation = report["gate"]["recommendation"]
    print(f"Evaluation report is valid: recommendation={recommendation}")
    return 1 if recommendation == "block" else 0


if __name__ == "__main__":
    raise SystemExit(main())
