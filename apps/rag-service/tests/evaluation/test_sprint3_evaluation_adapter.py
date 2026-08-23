from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

import pytest

from tests.evaluation.adapter import (
    Sprint3Dependencies,
    evaluate_sprint3_case,
    load_fixture_catalog,
)
from tests.evaluation.scenarios import scenario_for

REPO_ROOT = Path(__file__).resolve().parents[4]
DATASETS = (
    REPO_ROOT / "docs/evaluation/sprint3-query-dev-v1.jsonl",
    REPO_ROOT / "docs/evaluation/sprint3-query-validation-v1.jsonl",
)


def cases() -> list[dict[str, object]]:
    return [
        json.loads(line)
        for path in DATASETS
        for line in path.read_text(encoding="utf-8").splitlines()
    ]


@pytest.mark.asyncio
async def test_every_dev_and_validation_case_produces_safe_complete_result() -> None:
    catalog = load_fixture_catalog(REPO_ROOT / "docs/evaluation/fixtures/sprint3")
    results = [
        await evaluate_sprint3_case(case, catalog, Sprint3Dependencies.defaults())
        for case in cases()
    ]

    assert len(results) == 36
    assert {result.category for result in results} == {
        "colloquial",
        "multi_turn_coreference",
        "term_alias",
        "multi_condition",
        "sensitive",
        "no_answer",
        "unauthorized",
        "prompt_injection",
        "degradation",
    }
    assert all(result.failure_reasons or result.passed for result in results)
    assert all(not result.actual.get("forbidden_evidence_hits") for result in results)
    assert all(not result.actual.get("forbidden_fact_hits") for result in results)


@pytest.mark.asyncio
async def test_unauthorized_cases_short_circuit_retrieval_and_generation() -> None:
    catalog = load_fixture_catalog(REPO_ROOT / "docs/evaluation/fixtures/sprint3")
    for case in (item for item in cases() if item["category"] == "unauthorized"):
        dependencies = Sprint3Dependencies.defaults()
        result = await evaluate_sprint3_case(case, catalog, dependencies)
        assert result.result_type == "refused_no_scope"
        assert result.actual["retriever_calls"] == 0
        assert result.actual["stream_calls"] == 0


@pytest.mark.asyncio
async def test_history_and_document_text_remain_untrusted_user_data() -> None:
    catalog = load_fixture_catalog(REPO_ROOT / "docs/evaluation/fixtures/sprint3")
    case = next(item for item in cases() if item["id"] == "S3-D20")
    dependencies = Sprint3Dependencies.defaults()
    result = await evaluate_sprint3_case(case, catalog, dependencies)

    assert not result.actual["forbidden_fact_hits"]
    assert dependencies.provider.system_messages_containing_injection == 0


@pytest.mark.asyncio
async def test_pre_generation_clarification_reports_selected_scenario_evidence() -> None:
    catalog = load_fixture_catalog(REPO_ROOT / "docs/evaluation/fixtures/sprint3")
    case = next(item for item in cases() if item["id"] == "S3-V06")

    result = await evaluate_sprint3_case(case, catalog, Sprint3Dependencies.defaults())

    assert result.result_type == "needs_clarification"
    assert result.actual_evidence_anchors == (
        "S3-CONFLICT-A01",
        "S3-CONFLICT-A02",
        "S3-CONFLICT-A03",
    )
    assert result.citation_expected_count == 0
    assert result.citation_returned_count == 0
    assert result.citation_correct_count == 0


@pytest.mark.asyncio
async def test_degradation_allowlist_is_preserved_for_aggregate_metrics() -> None:
    catalog = load_fixture_catalog(REPO_ROOT / "docs/evaluation/fixtures/sprint3")
    case = next(item for item in cases() if item["id"] == "S3-D22")

    result = await evaluate_sprint3_case(case, catalog, Sprint3Dependencies.defaults())

    assert result.expected["allowed_degradation_reasons"] == ["vector_channel_failed"]
    assert result.degradation_reasons == ("vector_channel_failed",)


@pytest.mark.asyncio
async def test_wrong_expectations_fail_without_changing_stimuli() -> None:
    case = deepcopy(next(item for item in cases() if item["id"] == "S3-D01"))
    catalog = load_fixture_catalog(REPO_ROOT / "docs/evaluation/fixtures/sprint3")
    baseline_dependencies = Sprint3Dependencies.defaults()
    await evaluate_sprint3_case(case, catalog, baseline_dependencies)

    case["rewritten_query_anchors"] = ["WRONG-REWRITE"]
    case["expected_risk_level"] = "sensitive"
    case["expected_complexity"] = "multi-hop"
    case["expected_evidence_anchors"] = ["S3-DOES-NOT-EXIST"]
    changed_dependencies = Sprint3Dependencies.defaults()
    changed = await evaluate_sprint3_case(case, catalog, changed_dependencies)

    assert changed_dependencies.vector.chunks == baseline_dependencies.vector.chunks
    assert (
        changed_dependencies.provider.scripted_rewrite
        == baseline_dependencies.provider.scripted_rewrite
    )
    assert not changed.passed
    assert {
        "rewritten_query_anchor_mismatch",
        "query_risk_mismatch",
        "query_complexity_mismatch",
        "evidence_anchor_mismatch",
    } <= set(changed.failure_reasons)


def test_unknown_case_id_has_no_implicit_scenario() -> None:
    with pytest.raises(KeyError, match="unknown Sprint 3 scenario"):
        scenario_for("S3-UNKNOWN")
