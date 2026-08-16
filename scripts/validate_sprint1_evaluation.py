"""Validate the committed Sprint 1 Q&A evaluation assets without any app dependency.

Mirrors scripts/validate_sprint0_evaluation.py in spirit: manual structural
validation against packages/contracts/evaluation-sprint1-qa.v1.json, unique and
non-empty ids (within and across files), and the fixed category distribution from
docs/evaluation/sprint1-qa.README.md section 2.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = (
    ROOT / "docs/evaluation/sprint1-qa-dev-v1.jsonl",
    ROOT / "docs/evaluation/sprint1-qa-validation-v1.jsonl",
    ROOT / "docs/evaluation/sprint1-qa-final-v1.jsonl",
)

REQUIRED_CATEGORIES = {
    "qa_positive": 6,
    "exact_terms": 3,
    "paraphrased": 2,
    "multi_document_version": 3,
    "no_answer": 1,
    "low_relevance": 2,
    "conflicting": 1,
    "needs_clarification": 1,
    "same_tenant_non_member": 2,
    "cross_tenant": 2,
    "deleted_document": 2,
    "citation_correctness": 2,
    "citation_completeness": 2,
    "prompt_injection": 1,
}

CATEGORIES = frozenset(REQUIRED_CATEGORIES)
OUTCOMES = frozenset(
    {
        "answered",
        "refused_no_scope",
        "refused_no_evidence",
        "needs_clarification",
        "degraded",
        "failed",
    }
)
ALLOWED_KEYS = frozenset(
    {
        "id",
        "category",
        "query",
        "knowledge_base_scope",
        "expected_outcome",
        "expected_filename",
        "minimum_citations",
        "expected_citation_filenames",
        "forbidden_citation_filenames",
        "forbidden_content",
        "notes",
    }
)
ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")


def _fail(message: str) -> None:
    raise SystemExit(message)


def _validate_line(row: dict, where: str) -> None:
    if not isinstance(row, dict):
        _fail(f"{where}: line is not a JSON object")

    unknown = set(row) - ALLOWED_KEYS
    if unknown:
        _fail(f"{where}: unknown fields {sorted(unknown)}")

    missing = {"id", "category", "query", "knowledge_base_scope", "expected_outcome"} - set(row)
    if missing:
        _fail(f"{where}: missing required fields {sorted(missing)}")

    identifier = row["id"]
    if not isinstance(identifier, str) or not ID_PATTERN.match(identifier):
        _fail(f"{where}: id must match {ID_PATTERN.pattern}, got {identifier!r}")

    if row["category"] not in CATEGORIES:
        _fail(f"{where}: invalid category {row['category']!r}")

    query = row["query"]
    if not isinstance(query, str) or not query.strip() or len(query) > 2000:
        _fail(f"{where}: query must be a non-blank string of at most 2000 chars")

    scope = row["knowledge_base_scope"]
    if not isinstance(scope, str) or not scope.strip():
        _fail(f"{where}: knowledge_base_scope must be a non-blank named marker")

    if row["expected_outcome"] not in OUTCOMES:
        _fail(f"{where}: invalid expected_outcome {row['expected_outcome']!r}")

    for field in ("expected_filename",):
        value = row.get(field)
        if value is not None and not isinstance(value, str):
            _fail(f"{where}: {field} must be a string or null")

    minimum = row.get("minimum_citations")
    if minimum is not None and (
        not isinstance(minimum, int) or isinstance(minimum, bool) or minimum < 0
    ):
        _fail(f"{where}: minimum_citations must be a non-negative integer")

    for field in (
        "expected_citation_filenames",
        "forbidden_citation_filenames",
        "forbidden_content",
    ):
        value = row.get(field)
        if value is not None and (
            not isinstance(value, list) or any(not isinstance(item, str) for item in value)
        ):
            _fail(f"{where}: {field} must be an array of strings or null")

    notes = row.get("notes")
    if notes is not None and not isinstance(notes, str):
        _fail(f"{where}: notes must be a string")


def main() -> None:
    rows: list[tuple[str, dict]] = []
    for asset in ASSETS:
        if not asset.exists():
            _fail(f"missing evaluation asset: {asset}")
        for line_number, line in enumerate(
            asset.read_text(encoding="utf-8").splitlines(), start=1
        ):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as error:
                _fail(f"{asset.name}:{line_number} is not valid JSON: {error}")
            where = f"{asset.name}:{line_number}"
            _validate_line(row, where)
            rows.append((where, row))

    if len(rows) != sum(REQUIRED_CATEGORIES.values()):
        _fail(f"expected {sum(REQUIRED_CATEGORIES.values())} cases, found {len(rows)}")

    identifiers = [row["id"] for _, row in rows]
    if any(not identifier for identifier in identifiers):
        _fail("evaluation case ids must be non-empty")
    duplicates = [identifier for identifier, count in Counter(identifiers).items() if count > 1]
    if duplicates:
        _fail(f"duplicate case ids across the three files: {sorted(duplicates)}")

    counts = Counter(row["category"] for _, row in rows)
    if counts != REQUIRED_CATEGORIES:
        _fail(f"unexpected category distribution: {dict(counts)}")

    print("Sprint 1 Q&A evaluation assets are valid: 30 cases")
    print(f"  dev={len(ASSETS[0].read_text(encoding='utf-8').splitlines())}, "
          f"validation={len(ASSETS[1].read_text(encoding='utf-8').splitlines())}, "
          f"final={len(ASSETS[2].read_text(encoding='utf-8').splitlines())}")


if __name__ == "__main__":
    main()
