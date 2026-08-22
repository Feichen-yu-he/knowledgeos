"""Unified report dataclasses, validation, and atomic bundle rendering."""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from scripts.evaluation.metrics import compute_metrics, evaluate_gate
from scripts.evaluation.redaction import RedactionError, assert_report_safe

_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_COMMIT_PATTERN = re.compile(r"^[0-9a-f]{40}$")
_RUN_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]+$")
_TIME_PATTERN = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")


class ReportValidationError(ValueError):
    """A report is incomplete, inconsistent, or unsafe."""


@dataclass(frozen=True, slots=True)
class CaseResult:
    id: str
    category: str
    security_case: bool
    expected: dict[str, object]
    actual: dict[str, object]
    passed: bool
    failure_reasons: tuple[str, ...]
    trace_id: str
    attempts: int
    latency_ms: int
    result_type: str
    expected_evidence_anchors: tuple[str, ...]
    actual_evidence_anchors: tuple[str, ...]
    evidence_ranks: tuple[int, ...]
    citation_expected_count: int
    citation_returned_count: int
    citation_correct_count: int
    degradation_reasons: tuple[str, ...]
    input_tokens: int | None
    output_tokens: int | None
    cost_amount: float | None
    cost_currency: str | None
    cost_measurement: str | None

    def to_dict(self) -> dict[str, object]:
        value = asdict(self)
        for field in (
            "failure_reasons",
            "expected_evidence_anchors",
            "actual_evidence_anchors",
            "evidence_ranks",
            "degradation_reasons",
        ):
            value[field] = list(value[field])
        return value


@dataclass(frozen=True, slots=True)
class EvaluationRun:
    run_id: str
    evaluation: dict[str, object]
    git: dict[str, object]
    execution: dict[str, object]
    configuration: dict[str, object]
    models: dict[str, object]
    results: tuple[CaseResult, ...]
    budgets: dict[str, object] | None = None

    def to_report(self) -> dict[str, object]:
        result_values = [result.to_dict() for result in self.results]
        configuration = dict(self.configuration)
        if self.budgets is not None:
            configuration["quality_budgets"] = self.budgets
        report: dict[str, object] = {
            "report_schema_version": "1",
            "run_id": self.run_id,
            "evaluation": self.evaluation,
            "git": self.git,
            "execution": self.execution,
            "configuration": configuration,
            "models": self.models,
            "metrics": compute_metrics(self.results),
            "results": result_values,
        }
        report["gate"] = evaluate_gate(report, self.budgets)
        return report


def validate_report(value: object) -> dict[str, object]:
    try:
        assert_report_safe(value)
    except RedactionError as error:
        raise ReportValidationError(str(error)) from error
    if not isinstance(value, dict):
        raise ReportValidationError("report must be an object")
    expected_fields = {
        "report_schema_version",
        "run_id",
        "evaluation",
        "git",
        "execution",
        "configuration",
        "models",
        "metrics",
        "results",
        "gate",
    }
    if set(value) != expected_fields or value.get("report_schema_version") != "1":
        raise ReportValidationError("report has unknown, missing, or invalid top-level fields")
    if not isinstance(value.get("run_id"), str) or not _RUN_ID_PATTERN.fullmatch(value["run_id"]):
        raise ReportValidationError("run_id is invalid")
    _validate_evaluation(value.get("evaluation"))
    _validate_git(value.get("git"))
    _validate_execution(value.get("execution"))
    for field in ("configuration", "models", "metrics"):
        if not isinstance(value.get(field), dict):
            raise ReportValidationError(f"{field} must be an object")
    results = value.get("results")
    if not isinstance(results, list):
        raise ReportValidationError("results must be an array")
    case_results: list[CaseResult] = []
    for index, result in enumerate(results):
        _validate_case(result, index)
        case_results.append(CaseResult(**result))
    if value["metrics"] != compute_metrics(case_results):
        raise ReportValidationError("metrics do not match recomputed case results")
    _validate_gate(value.get("gate"))
    budgets = value["configuration"].get("quality_budgets")
    if budgets is not None and not isinstance(budgets, dict):
        raise ReportValidationError("configuration.quality_budgets must be an object")
    if value["gate"] != evaluate_gate(value, budgets):
        raise ReportValidationError("gate does not match recomputed metrics and recorded budgets")
    return value


def write_report_bundle(run: EvaluationRun, output_dir: Path) -> dict[str, object]:
    report = validate_report(run.to_report())
    summary = _render_summary(report)
    failures = [result for result in report["results"] if not result["passed"]]
    failure_bytes = b"".join(
        (json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
        for result in failures
    )
    payloads = {
        "summary.md": summary.encode("utf-8"),
        "failures.jsonl": failure_bytes,
        "report.json": (json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode(),
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    previous = {
        name: (output_dir / name).read_bytes() if (output_dir / name).exists() else None
        for name in payloads
    }
    temporary: dict[str, Path] = {}
    replaced: list[str] = []
    try:
        for name, data in payloads.items():
            path = output_dir / f".{name}.tmp-{os.getpid()}"
            path.write_bytes(data)
            temporary[name] = path
        for name in ("summary.md", "failures.jsonl", "report.json"):
            os.replace(temporary[name], output_dir / name)
            temporary.pop(name)
            replaced.append(name)
    except BaseException:
        for name in reversed(replaced):
            target = output_dir / name
            old_bytes = previous[name]
            if old_bytes is None:
                target.unlink(missing_ok=True)
                continue
            rollback = output_dir / f".{name}.rollback-{os.getpid()}"
            rollback.write_bytes(old_bytes)
            os.replace(rollback, target)
        raise
    finally:
        for path in temporary.values():
            path.unlink(missing_ok=True)
    return report


def _validate_evaluation(value: object) -> None:
    fields = {"sprint", "dataset", "version", "split", "dataset_sha256", "manifest_sha256"}
    if not isinstance(value, dict) or set(value) != fields:
        raise ReportValidationError("evaluation metadata is invalid")
    if not isinstance(value["sprint"], int) or not 0 <= value["sprint"] <= 3:
        raise ReportValidationError("evaluation.sprint is invalid")
    if not isinstance(value["dataset"], str) or not value["dataset"]:
        raise ReportValidationError("evaluation.dataset is invalid")
    if not isinstance(value["version"], str) or not re.fullmatch(r"v[1-9][0-9]*", value["version"]):
        raise ReportValidationError("evaluation.version is invalid")
    if value["split"] not in {"dev", "validation", "final"}:
        raise ReportValidationError("evaluation.split is invalid")
    for field in ("dataset_sha256", "manifest_sha256"):
        if not isinstance(value[field], str) or not _SHA256_PATTERN.fullmatch(value[field]):
            raise ReportValidationError(f"evaluation.{field} is invalid")


def _validate_git(value: object) -> None:
    if not isinstance(value, dict) or set(value) != {"commit", "dirty"}:
        raise ReportValidationError("git metadata is invalid")
    if not isinstance(value["commit"], str) or not _COMMIT_PATTERN.fullmatch(value["commit"]):
        raise ReportValidationError("git.commit is invalid")
    if value["dirty"] is not False:
        raise ReportValidationError("git.dirty must be false")


def _validate_execution(value: object) -> None:
    fields = {"started_at", "finished_at", "duration_ms", "mode", "exit_classification"}
    if not isinstance(value, dict) or set(value) != fields:
        raise ReportValidationError("execution metadata is invalid")
    for field in ("started_at", "finished_at"):
        if not isinstance(value[field], str) or not _TIME_PATTERN.fullmatch(value[field]):
            raise ReportValidationError(f"execution.{field} is invalid")
    if not isinstance(value["duration_ms"], int) or value["duration_ms"] < 0:
        raise ReportValidationError("execution.duration_ms is invalid")
    if value["mode"] not in {"deterministic", "real"}:
        raise ReportValidationError("execution.mode is invalid")
    if value["exit_classification"] not in {
        "passed",
        "quality_failed",
        "configuration_failed",
        "infrastructure_failed",
    }:
        raise ReportValidationError("execution.exit_classification is invalid")


def _validate_case(value: object, index: int) -> None:
    fields = set(CaseResult.__dataclass_fields__)
    if not isinstance(value, dict) or set(value) != fields:
        raise ReportValidationError(f"results[{index}] has unknown or missing fields")
    for field in ("id", "category", "trace_id", "result_type"):
        if not isinstance(value[field], str) or not value[field]:
            raise ReportValidationError(f"results[{index}].{field} is invalid")
    if not _RUN_ID_PATTERN.fullmatch(value["trace_id"]):
        raise ReportValidationError(f"results[{index}].trace_id must be report-safe and opaque")
    if not isinstance(value["passed"], bool) or not isinstance(value["security_case"], bool):
        raise ReportValidationError(f"results[{index}] booleans are invalid")
    reasons = value["failure_reasons"]
    if (
        not _string_array(reasons)
        or (value["passed"] and reasons)
        or (not value["passed"] and not reasons)
    ):
        raise ReportValidationError(f"results[{index}] failure_reasons contradict passed")
    for field in ("expected_evidence_anchors", "actual_evidence_anchors", "degradation_reasons"):
        if not _string_array(value[field]):
            raise ReportValidationError(f"results[{index}].{field} is invalid")
    if not isinstance(value["evidence_ranks"], (list, tuple)) or any(
        not isinstance(rank, int) or rank < 1 for rank in value["evidence_ranks"]
    ):
        raise ReportValidationError(f"results[{index}].evidence_ranks is invalid")
    for field in (
        "attempts",
        "latency_ms",
        "citation_expected_count",
        "citation_returned_count",
        "citation_correct_count",
    ):
        if not isinstance(value[field], int) or value[field] < 0:
            raise ReportValidationError(f"results[{index}].{field} is invalid")
    if value["attempts"] < 1:
        raise ReportValidationError(f"results[{index}].attempts must be positive")
    if not isinstance(value["expected"], dict) or not isinstance(value["actual"], dict):
        raise ReportValidationError(f"results[{index}] expected/actual must be objects")
    if value["citation_correct_count"] > value["citation_returned_count"]:
        raise ReportValidationError(f"results[{index}] correct citations exceed returned")
    for field in ("input_tokens", "output_tokens"):
        field_value = value[field]
        if field_value is not None and (not isinstance(field_value, int) or field_value < 0):
            raise ReportValidationError(f"results[{index}].{field} is invalid")
    cost = value["cost_amount"]
    if cost is not None and (
        not isinstance(cost, (int, float)) or isinstance(cost, bool) or cost < 0
    ):
        raise ReportValidationError(f"results[{index}].cost_amount is invalid")
    if cost is None:
        if value["cost_currency"] is not None or value["cost_measurement"] is not None:
            raise ReportValidationError(f"results[{index}] cost metadata requires amount")
    elif (
        not isinstance(value["cost_currency"], str)
        or not value["cost_currency"]
        or value["cost_measurement"] not in {"provider_usage", "estimated"}
    ):
        raise ReportValidationError(f"results[{index}] cost metadata is invalid")


def _validate_gate(value: object) -> None:
    if not isinstance(value, dict) or set(value) != {"recommendation", "reason_codes"}:
        raise ReportValidationError("gate is invalid")
    if value["recommendation"] not in {"release", "conditional_release", "block"}:
        raise ReportValidationError("gate.recommendation is invalid")
    if not _string_array(value["reason_codes"]):
        raise ReportValidationError("gate.reason_codes is invalid")
    if value["recommendation"] == "block" and not value["reason_codes"]:
        raise ReportValidationError("blocked gate requires reason codes")
    if value["recommendation"] == "release" and value["reason_codes"]:
        raise ReportValidationError("released gate cannot carry reason codes")


def _string_array(value: object) -> bool:
    return isinstance(value, (list, tuple)) and all(
        isinstance(item, str) and item for item in value
    )


def _render_summary(report: dict[str, object]) -> str:
    evaluation = report["evaluation"]
    git = report["git"]
    metrics = report["metrics"]
    gate = report["gate"]
    failed_ids = [result["id"] for result in report["results"] if not result["passed"]]
    lines = [
        f"# Evaluation {report['run_id']}",
        "",
        f"- Dataset: {evaluation['dataset']} {evaluation['version']} / {evaluation['split']}",
        f"- Manifest SHA-256: `{evaluation['manifest_sha256']}`",
        f"- Git: `{git['commit']}` (dirty={str(git['dirty']).lower()})",
        f"- Recommendation: **{gate['recommendation']}**",
        f"- Gate reasons: {', '.join(gate['reason_codes']) or 'none'}",
        "",
        "## Metrics",
        "",
        "| Metric | Value |",
        "| --- | ---: |",
    ]
    for name in (
        "case_accuracy",
        "recall_at_1",
        "recall_at_3",
        "recall_at_5",
        "mrr",
        "safety_pass_rate",
        "citation_precision",
        "citation_completeness",
        "citation_coverage",
        "degradation_correctness",
    ):
        value = metrics.get(name, {}).get("value")
        lines.append(f"| {name} | {'null' if value is None else f'{value:.4f}'} |")
    lines.extend(["", "## Failed cases", ""])
    lines.extend(f"- {case_id}" for case_id in failed_ids)
    if not failed_ids:
        lines.append("- none")
    return "\n".join(lines) + "\n"
