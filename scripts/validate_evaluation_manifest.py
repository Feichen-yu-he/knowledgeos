#!/usr/bin/env python3
"""Validate the frozen evaluation manifest from the repository root."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.evaluation.jsonl import AssetValidationError  # noqa: E402
from scripts.evaluation.manifest import validate_manifest  # noqa: E402


def main() -> int:
    path = (
        Path(sys.argv[1])
        if len(sys.argv) > 1
        else ROOT / "docs/evaluation/evaluation-manifest-v1.json"
    )
    try:
        manifest = validate_manifest(ROOT, path.resolve())
    except AssetValidationError as error:
        print(error, file=sys.stderr)
        return 2
    print(f"Evaluation manifest is valid: {len(manifest.datasets)} frozen assets")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
