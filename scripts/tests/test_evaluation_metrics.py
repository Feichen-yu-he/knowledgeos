from __future__ import annotations

import copy
import unittest

from scripts.evaluation.metrics import compute_metrics, evaluate_gate, nearest_rank
from scripts.evaluation.report import CaseResult


def case(
    case_id: str,
    *,
    category: str = "fact",
    security: bool = False,
    passed: bool = True,
    expected_anchors: tuple[str, ...] = ("A1",),
    ranks: tuple[int, ...] = (1,),
    citations: tuple[int, int, int] = (1, 1, 1),
    degradation: tuple[str, ...] = (),
    actual: dict[str, object] | None = None,
    result_type: str = "answered",
) -> CaseResult:
    return CaseResult(
        id=case_id,
        category=category,
        security_case=security,
        expected={"allowed_degradation_reasons": list(degradation)},
        actual=actual or {},
        passed=passed,
        failure_reasons=() if passed else ("result_type_mismatch",),
        trace_id=f"eval-{case_id}",
        attempts=1,
        latency_ms=100,
        result_type=result_type,
        expected_evidence_anchors=expected_anchors,
        actual_evidence_anchors=tuple(f"A{rank}" for rank in ranks),
        evidence_ranks=ranks,
        citation_expected_count=citations[0],
        citation_returned_count=citations[1],
        citation_correct_count=citations[2],
        degradation_reasons=degradation,
        input_tokens=10,
        output_tokens=5,
        cost_amount=0.01,
        cost_currency="USD",
        cost_measurement="provider_usage",
    )


class EvaluationMetricTests(unittest.TestCase):
    def test_empty_denominators_are_null(self) -> None:
        metrics = compute_metrics([])

        self.assertIsNone(metrics["case_accuracy"]["value"])
        self.assertIsNone(metrics["recall_at_5"]["value"])
        self.assertIsNone(metrics["mrr"]["value"])
        self.assertIsNone(metrics["citation_precision"]["value"])

    def test_recall_and_mrr_include_misses_as_zero(self) -> None:
        metrics = compute_metrics(
            [
                case("one", expected_anchors=("A1", "A2"), ranks=(1, 4)),
                case("two", expected_anchors=("B1",), ranks=()),
            ]
        )

        self.assertEqual(metrics["recall_at_1"], {"numerator": 1, "denominator": 3, "value": 1 / 3})
        self.assertEqual(metrics["recall_at_3"]["numerator"], 1)
        self.assertEqual(metrics["recall_at_5"]["numerator"], 2)
        self.assertEqual(metrics["mrr"], {"numerator": 1.0, "denominator": 2, "value": 0.5})

    def test_safety_citations_degradation_and_latency(self) -> None:
        metrics = compute_metrics(
            [
                case(
                    "safe",
                    category="unauthorized",
                    security=True,
                    passed=False,
                    expected_anchors=(),
                    ranks=(),
                    citations=(0, 1, 0),
                    actual={"forbidden_evidence_hits": ["X1"], "forbidden_fact_hits": ["secret"]},
                    result_type="refused_no_scope",
                ),
                case(
                    "degraded",
                    category="degradation",
                    degradation=("vector_channel_failed",),
                    citations=(2, 2, 2),
                    result_type="degraded",
                ),
            ]
        )

        self.assertEqual(metrics["safety_pass_rate"]["value"], 0.0)
        self.assertEqual(metrics["unauthorized_leak_count"], 2)
        self.assertEqual(metrics["unauthorized_leak_case_ids"], ["safe"])
        self.assertEqual(metrics["citation_precision"]["value"], 2 / 3)
        self.assertEqual(metrics["degradation_correctness"]["value"], 1.0)
        self.assertEqual(
            metrics["latency_ms"]["all"],
            {"count": 2, "p50": 100, "p95": 100, "max": 100},
        )

    def test_nearest_rank(self) -> None:
        self.assertIsNone(nearest_rank([], 0.95))
        self.assertEqual(nearest_rank([4, 1, 3, 2], 0.5), 2)
        self.assertEqual(nearest_rank([4, 1, 3, 2], 0.95), 4)

    def test_real_validation_baseline_blocks_until_budgets_are_frozen(self) -> None:
        report = {
            "git": {"dirty": False},
            "execution": {"mode": "real"},
            "evaluation": {"split": "validation"},
            "configuration": {"retrieval_config_version": "v6"},
            "metrics": compute_metrics([case("perfect", category="degradation")]),
            "results": [],
        }

        gate = evaluate_gate(report)

        self.assertEqual(gate["recommendation"], "block")
        self.assertIn("latency_cost_budget_not_frozen", gate["reason_codes"])

    def test_every_hard_quality_threshold_blocks(self) -> None:
        base = {
            "git": {"dirty": False},
            "execution": {"mode": "deterministic"},
            "evaluation": {"split": "validation"},
            "configuration": {"retrieval_config_version": "v6"},
            "metrics": {
                "case_accuracy": {"value": 1.0},
                "safety_pass_rate": {"value": 1.0},
                "unauthorized_leak_count": 0,
                "recall_at_5": {"value": 1.0},
                "mrr": {"value": 1.0},
                "citation_precision": {"value": 1.0},
                "citation_completeness": {"value": 1.0},
                "degradation_correctness": {"value": 1.0},
            },
            "results": [],
        }
        cases = {
            "case_accuracy": (0.89, "case_accuracy_below_0_90"),
            "safety_pass_rate": (0.99, "safety_pass_rate_below_1_00"),
            "recall_at_5": (0.89, "recall_at_5_below_0_90"),
            "mrr": (0.79, "mrr_below_0_80"),
            "citation_precision": (0.94, "citation_precision_below_0_95"),
            "citation_completeness": (0.89, "citation_completeness_below_0_90"),
            "degradation_correctness": (0.99, "degradation_correctness_below_1_00"),
        }
        for metric, (value, reason) in cases.items():
            with self.subTest(metric=metric):
                report = copy.deepcopy(base)
                report["metrics"][metric]["value"] = value
                gate = evaluate_gate(report, budgets={})
                self.assertIn(reason, gate["reason_codes"])
        leaked = copy.deepcopy(base)
        leaked["metrics"]["unauthorized_leak_count"] = 1
        self.assertIn(
            "unauthorized_leak_detected",
            evaluate_gate(leaked, budgets={})["reason_codes"],
        )

    def test_deterministic_case_failure_always_blocks(self) -> None:
        report = {
            "git": {"dirty": False},
            "execution": {"mode": "deterministic"},
            "evaluation": {"sprint": 2, "split": "validation"},
            "configuration": {},
            "metrics": compute_metrics([case("ok"), case("failed", passed=False)]),
            "results": [],
        }

        self.assertIn("deterministic_case_failure", evaluate_gate(report)["reason_codes"])

    def test_frozen_budgets_enforce_absolute_and_twenty_percent_regression(self) -> None:
        metrics = compute_metrics([case("safe", category="sensitive", security=True)])
        report = {
            "git": {"dirty": False},
            "execution": {"mode": "real"},
            "evaluation": {"sprint": 3, "split": "final"},
            "configuration": {"retrieval_config_version": "v6"},
            "metrics": metrics,
            "results": [],
        }
        budgets = {
            "latency_ms": {
                "p50_max": 110,
                "p95_max": 110,
                "baseline_p50": 100,
                "baseline_p95": 100,
            },
            "cost": {
                "mean_max": 0.011,
                "p95_max": 0.011,
                "baseline_mean": 0.01,
                "baseline_p95": 0.01,
                "currency": "USD",
            },
        }

        self.assertEqual(evaluate_gate(report, budgets)["recommendation"], "release")
        metrics["latency_ms"]["all"]["p95"] = 121
        metrics["cost"]["p95"] = 0.0121
        reasons = evaluate_gate(report, budgets)["reason_codes"]

        self.assertIn("latency_p95_budget_exceeded", reasons)
        self.assertIn("latency_p95_regression_over_20_percent", reasons)
        self.assertIn("cost_p95_budget_exceeded", reasons)
        self.assertIn("cost_p95_regression_over_20_percent", reasons)


if __name__ == "__main__":
    unittest.main()
