from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.evaluation.report import (
    CaseResult,
    EvaluationRun,
    ReportValidationError,
    validate_report,
    write_report_bundle,
)


def result(case_id: str, *, passed: bool = True) -> CaseResult:
    return CaseResult(
        id=case_id,
        category="fact_lookup",
        security_case=False,
        expected={"result_type": "answered"},
        actual={"result_type": "answered"},
        passed=passed,
        failure_reasons=() if passed else ("result_type_mismatch",),
        trace_id=f"eval-{case_id}",
        attempts=1,
        latency_ms=25,
        result_type="answered",
        expected_evidence_anchors=("S3-DEV-A01",),
        actual_evidence_anchors=("S3-DEV-A01",),
        evidence_ranks=(1,),
        citation_expected_count=1,
        citation_returned_count=1,
        citation_correct_count=1,
        degradation_reasons=(),
        input_tokens=None,
        output_tokens=None,
        cost_amount=None,
        cost_currency=None,
        cost_measurement=None,
    )


def run(run_id: str, *, passed: bool = True) -> EvaluationRun:
    return EvaluationRun(
        run_id=run_id,
        evaluation={
            "sprint": 3,
            "dataset": "sprint3-query",
            "version": "v1",
            "split": "validation",
            "dataset_sha256": "a" * 64,
            "manifest_sha256": "b" * 64,
        },
        git={"commit": "c" * 40, "dirty": False},
        execution={
            "started_at": "2026-08-22T00:00:00Z",
            "finished_at": "2026-08-22T00:00:01Z",
            "duration_ms": 1000,
            "mode": "deterministic",
            "exit_classification": "passed" if passed else "quality_failed",
        },
        configuration={"retrieval_config_version": "v6"},
        models={"embedding": "not_applicable", "reranker": "not_applicable"},
        results=(result("S3-V01", passed=passed),),
    )


class EvaluationReportTests(unittest.TestCase):
    def test_bundle_contains_report_summary_and_failed_results_only(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            report = write_report_bundle(run("run-failed", passed=False), output)

            self.assertEqual(
                {path.name for path in output.iterdir()},
                {"report.json", "summary.md", "failures.jsonl"},
            )
            stored = json.loads((output / "report.json").read_text())
            self.assertEqual(validate_report(stored), report)
            failures = [
                json.loads(line) for line in (output / "failures.jsonl").read_text().splitlines()
            ]
            self.assertEqual([item["id"] for item in failures], ["S3-V01"])
            self.assertEqual(failures[0]["failure_reasons"], ["result_type_mismatch"])
            self.assertIn("S3-V01", (output / "summary.md").read_text())

    def test_pass_failure_reason_invariant_is_enforced(self) -> None:
        value = write_report_bundle
        bad = result("bad")
        object.__setattr__(bad, "failure_reasons", ("must_be_empty",))
        invalid_run = run("invalid")
        object.__setattr__(invalid_run, "results", (bad,))

        with tempfile.TemporaryDirectory() as directory, self.assertRaises(ReportValidationError):
            value(invalid_run, Path(directory))

    def test_metrics_must_equal_recomputed_case_results(self) -> None:
        value = run("tampered").to_report()
        value["metrics"]["case_accuracy"]["value"] = 0.0

        with self.assertRaisesRegex(ReportValidationError, "metrics do not match"):
            validate_report(value)

    def test_gate_must_equal_recomputed_metrics_and_recorded_budgets(self) -> None:
        value = run("tampered-gate").to_report()
        value["gate"] = {"recommendation": "block", "reason_codes": ["invented_reason"]}

        with self.assertRaisesRegex(ReportValidationError, "gate does not match"):
            validate_report(value)

    def test_replace_failure_preserves_previous_readable_report(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            write_report_bundle(run("old-run"), output)
            old_summary = (output / "summary.md").read_bytes()
            old_failures = (output / "failures.jsonl").read_bytes()
            real_replace = os.replace

            def fail_report(source: str | Path, target: str | Path) -> None:
                if Path(target).name == "report.json":
                    raise OSError("simulated replace failure")
                real_replace(source, target)

            with patch("scripts.evaluation.report.os.replace", side_effect=fail_report):
                with self.assertRaises(OSError):
                    write_report_bundle(run("new-run"), output)

            stored = json.loads((output / "report.json").read_text())
            self.assertEqual(stored["run_id"], "old-run")
            self.assertEqual((output / "summary.md").read_bytes(), old_summary)
            self.assertEqual((output / "failures.jsonl").read_bytes(), old_failures)
            validate_report(stored)

    def test_checked_in_real_report_fixture_is_valid_and_blocked(self) -> None:
        fixture = Path(__file__).parent / "fixtures/valid-real-report.json"
        report = validate_report(json.loads(fixture.read_text(encoding="utf-8")))

        self.assertEqual(report["execution"]["mode"], "real")
        self.assertEqual(report["gate"]["recommendation"], "block")
        self.assertIn("latency_cost_budget_not_frozen", report["gate"]["reason_codes"])


if __name__ == "__main__":
    unittest.main()
