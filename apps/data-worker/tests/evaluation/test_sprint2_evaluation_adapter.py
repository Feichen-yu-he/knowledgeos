from __future__ import annotations

import json
from pathlib import Path

import pytest

from evaluation.adapter import Sprint2Dependencies, evaluate_sprint2_case

REPO_ROOT = Path(__file__).resolve().parents[4]
DATASETS = (
    REPO_ROOT / "docs/evaluation/sprint2-data-engineering-dev-v1.jsonl",
    REPO_ROOT / "docs/evaluation/sprint2-data-engineering-validation-v1.jsonl",
)


def _cases() -> list[dict[str, object]]:
    return [
        json.loads(line)
        for path in DATASETS
        for line in path.read_text(encoding="utf-8").splitlines()
    ]


@pytest.mark.parametrize("case", _cases(), ids=lambda case: str(case["id"]))
def test_all_dev_and_validation_cases_use_production_logic(case: dict[str, object]) -> None:
    result = evaluate_sprint2_case(case, REPO_ROOT, Sprint2Dependencies.defaults())

    assert result.passed, result.failure_reasons
    assert result.id == case["id"]
    assert result.attempts == 1
    assert result.trace_id == f"eval-{case['id']}"


def test_quality_monotonic_pairs_hold() -> None:
    results = {
        case["id"]: evaluate_sprint2_case(case, REPO_ROOT, Sprint2Dependencies.defaults())
        for case in _cases()
        if case["category"] == "quality_score"
    }

    assert results["S2-D07"].actual["quality_score"] >= results["S2-D08"].actual["quality_score"]
    assert results["S2-V04"].actual["quality_score"] >= results["S2-D08"].actual["quality_score"]


def test_ocr_unavailable_has_zero_side_effects() -> None:
    calls = {"repository": 0, "index": 0}

    def repository_factory() -> object:
        calls["repository"] += 1
        return object()

    case = next(case for case in _cases() if case["id"] == "S2-D13")
    dependencies = Sprint2Dependencies.defaults(repository_factory=repository_factory)
    result = evaluate_sprint2_case(case, REPO_ROOT, dependencies)

    assert result.passed
    assert result.actual == {
        "error_code": "ocr_unavailable",
        "chunks": 0,
        "index_calls": 0,
    }
    assert calls == {"repository": 0, "index": 0}
