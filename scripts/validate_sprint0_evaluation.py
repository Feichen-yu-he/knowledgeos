"""Validate the committed Sprint 0 evaluation asset without any application dependency."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path


ASSET = Path(__file__).resolve().parents[1] / "docs/evaluation/sprint0-retrieval-v1.jsonl"
REQUIRED_CATEGORIES = {
    "authorized_positive": 12,
    "authorized_empty": 3,
    "same_tenant_non_member": 3,
    "cross_tenant": 2,
}


def main() -> None:
    rows = [json.loads(line) for line in ASSET.read_text(encoding="utf-8").splitlines() if line]
    if len(rows) != 20:
        raise SystemExit(f"expected 20 evaluation cases, found {len(rows)}")
    identifiers = [row.get("id") for row in rows]
    if len(set(identifiers)) != len(identifiers) or any(not identifier for identifier in identifiers):
        raise SystemExit("evaluation case ids must be unique and non-empty")
    counts = Counter(row.get("category") for row in rows)
    if counts != REQUIRED_CATEGORIES:
        raise SystemExit(f"unexpected category counts: {dict(counts)}")
    for row in rows:
        if not isinstance(row.get("query"), str) or not row["query"].strip():
            raise SystemExit(f"{row['id']} has no query")
        if row.get("expected_outcome") not in {"evidence", "empty"}:
            raise SystemExit(f"{row['id']} has an invalid expected outcome")
        if row.get("minimum_results") not in {0, 1}:
            raise SystemExit(f"{row['id']} has an invalid minimum_results value")
    print("Sprint 0 evaluation asset is valid: 20 cases")


if __name__ == "__main__":
    main()
