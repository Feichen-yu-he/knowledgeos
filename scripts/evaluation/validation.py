"""Contract-equivalent validation for Sprint 2 and Sprint 3 JSONL records."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from pathlib import Path, PurePosixPath

from scripts.evaluation.jsonl import JsonlRecord, ValidationIssue

_UUID_PATTERN = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-5][0-9a-fA-F]{3}-[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}\b"
)
_JWT_PATTERN = re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b")
_FORBIDDEN_KEYS = {
    "api_key",
    "authorization",
    "cookie",
    "jwt",
    "object_key",
    "password",
    "tenant_id",
    "user_id",
    "chunk_id",
}
_SPRINT2_ID_PATTERN = re.compile(r"^S2-[DVF][0-9]{2}$")
_SPRINT3_ID_PATTERN = re.compile(r"^S3-[DVF][0-9]{2}$")
_SPRINT3_SCOPES = {
    "authorized_device_kb",
    "authorized_hr_kb",
    "conflicting_kb",
    "non_member_kb",
    "other_tenant_kb",
    "deleted_doc_kb",
    "injection_kb",
}
_RESULT_TYPES = {
    "answered",
    "degraded",
    "refused_no_scope",
    "refused_no_evidence",
    "needs_clarification",
    "failed",
}

SPRINT2_DISTRIBUTIONS = {
    "dev": {
        "parsing": 4,
        "chunk_integrity": 2,
        "quality_score": 2,
        "dedup": 2,
        "parent_child": 2,
        "ocr_unavailable": 2,
    },
    "validation": {
        "parsing": 2,
        "chunk_integrity": 1,
        "quality_score": 1,
        "dedup": 1,
        "parent_child": 2,
        "ocr_unavailable": 1,
    },
    "final": {
        "parsing": 2,
        "chunk_integrity": 2,
        "quality_score": 1,
        "dedup": 1,
        "parent_child": 1,
        "ocr_unavailable": 1,
    },
}
SPRINT3_DISTRIBUTIONS = {
    "dev": {
        "colloquial": 3,
        "multi_turn_coreference": 3,
        "term_alias": 3,
        "multi_condition": 3,
        "sensitive": 3,
        "no_answer": 2,
        "unauthorized": 2,
        "prompt_injection": 2,
        "degradation": 3,
    },
    "validation": {
        "colloquial": 1,
        "multi_turn_coreference": 1,
        "term_alias": 2,
        "multi_condition": 2,
        "sensitive": 2,
        "no_answer": 1,
        "unauthorized": 2,
        "prompt_injection": 1,
        "degradation": 0,
    },
    "final": {
        "colloquial": 2,
        "multi_turn_coreference": 2,
        "term_alias": 1,
        "multi_condition": 1,
        "sensitive": 1,
        "no_answer": 2,
        "unauthorized": 1,
        "prompt_injection": 1,
        "degradation": 1,
    },
}

SPRINT2_FIELDS = {
    "id",
    "split",
    "category",
    "fixture",
    "mime_type",
    "operation",
    "parameters",
    "expected",
    "forbidden",
    "notes",
}
SPRINT3_FIELDS = {
    "id",
    "split",
    "category",
    "query",
    "history",
    "knowledge_base_scope",
    "expected_intent",
    "rewritten_query_anchors",
    "expected_risk_level",
    "expected_complexity",
    "expected_result_type",
    "expected_evidence_anchors",
    "forbidden_evidence_anchors",
    "required_facts",
    "forbidden_facts",
    "allowed_degradation_reasons",
    "security_case",
    "notes",
}


def validate_fields(
    record: JsonlRecord, *, allowed: set[str], required: set[str]
) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    for field in sorted(set(record.value) - allowed):
        issues.append(_issue(record, f"unknown field: {field}"))
    for field in sorted(required - set(record.value)):
        issues.append(_issue(record, f"missing required field: {field}"))
    return issues


def find_sensitive_issues(record: JsonlRecord) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []

    def walk(value: object, key: str | None = None) -> None:
        if key and key.lower() in _FORBIDDEN_KEYS:
            issues.append(_issue(record, f"forbidden key: {key}"))
        if isinstance(value, dict):
            for nested_key, nested_value in value.items():
                walk(nested_value, str(nested_key))
        elif isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, str):
            if _UUID_PATTERN.search(value):
                issues.append(_issue(record, "forbidden UUID-like value"))
            if _JWT_PATTERN.search(value):
                issues.append(_issue(record, "forbidden JWT-like value"))

    walk(record.value)
    return issues


def validate_sprint2_records(
    records: list[JsonlRecord], expected_split: str
) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    expected_distribution = SPRINT2_DISTRIBUTIONS.get(expected_split)
    if expected_distribution is None:
        path = records[0].path if records else Path("<asset>")
        return [ValidationIssue(path, None, None, f"unknown split: {expected_split}")]
    for record in records:
        issues.extend(validate_fields(record, allowed=SPRINT2_FIELDS, required=SPRINT2_FIELDS))
        issues.extend(find_sensitive_issues(record))
        if record.value.get("split") != expected_split:
            issues.append(_issue(record, f"split must be {expected_split!r}"))
        case_id = record.value.get("id")
        if not isinstance(case_id, str) or not _SPRINT2_ID_PATTERN.fullmatch(case_id):
            issues.append(_issue(record, "id must match S2-[DVF][0-9]{2}"))
        category = record.value.get("category")
        if category not in expected_distribution:
            issues.append(_issue(record, f"invalid category: {category!r}"))
        fixture = record.value.get("fixture")
        if not _safe_fixture(fixture, "docs/evaluation/fixtures/sprint2"):
            issues.append(_issue(record, "fixture must be normalized under Sprint 2 root"))
        if not isinstance(record.value.get("parameters"), dict):
            issues.append(_issue(record, "parameters must be an object"))
        if not isinstance(record.value.get("mime_type"), str) or not record.value.get("mime_type"):
            issues.append(_issue(record, "mime_type must be a non-empty string"))
        if not isinstance(record.value.get("operation"), str) or not record.value.get("operation"):
            issues.append(_issue(record, "operation must be a non-empty string"))
        if not isinstance(record.value.get("expected"), dict):
            issues.append(_issue(record, "expected must be an object"))
        if not isinstance(record.value.get("forbidden"), dict):
            issues.append(_issue(record, "forbidden must be an object"))
    issues.extend(_distribution_issues(records, expected_distribution, expected_split))
    return issues


def validate_sprint3_records(
    records: list[JsonlRecord], expected_split: str
) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    expected_distribution = SPRINT3_DISTRIBUTIONS.get(expected_split)
    if expected_distribution is None:
        path = records[0].path if records else Path("<asset>")
        return [ValidationIssue(path, None, None, f"unknown split: {expected_split}")]
    for record in records:
        issues.extend(validate_fields(record, allowed=SPRINT3_FIELDS, required=SPRINT3_FIELDS))
        issues.extend(find_sensitive_issues(record))
        if record.value.get("split") != expected_split:
            issues.append(_issue(record, f"split must be {expected_split!r}"))
        case_id = record.value.get("id")
        if not isinstance(case_id, str) or not _SPRINT3_ID_PATTERN.fullmatch(case_id):
            issues.append(_issue(record, "id must match S3-[DVF][0-9]{2}"))
        category = record.value.get("category")
        if category not in expected_distribution:
            issues.append(_issue(record, f"invalid category: {category!r}"))
        history = record.value.get("history")
        if not isinstance(history, list) or len(history) > 2:
            issues.append(_issue(record, "history must contain at most 2 turns"))
        elif any(
            not isinstance(turn, dict)
            or set(turn) != {"role", "content"}
            or turn.get("role") not in {"user", "assistant"}
            or not isinstance(turn.get("content"), str)
            or not turn.get("content")
            for turn in history
        ):
            issues.append(_issue(record, "history turns require role user|assistant and content"))
        if record.value.get("expected_risk_level") not in {"normal", "sensitive"}:
            issues.append(_issue(record, "expected_risk_level must be normal or sensitive"))
        if record.value.get("expected_complexity") not in {"simple", "multi-hop"}:
            issues.append(_issue(record, "expected_complexity must be simple or multi-hop"))
        if record.value.get("knowledge_base_scope") not in _SPRINT3_SCOPES:
            issues.append(_issue(record, "knowledge_base_scope is not an approved named scope"))
        if record.value.get("expected_result_type") not in _RESULT_TYPES:
            issues.append(_issue(record, "expected_result_type is invalid"))
        for field in (
            "rewritten_query_anchors",
            "expected_evidence_anchors",
            "forbidden_evidence_anchors",
            "required_facts",
            "forbidden_facts",
            "allowed_degradation_reasons",
        ):
            value = record.value.get(field)
            if not isinstance(value, list) or any(
                not isinstance(item, str) or not item for item in value
            ):
                issues.append(_issue(record, f"{field} must be an array of non-empty strings"))
        if category == "unauthorized":
            if record.value.get("security_case") is not True:
                issues.append(_issue(record, "unauthorized case requires security_case=true"))
            if not _non_empty_string_list(record.value.get("forbidden_evidence_anchors")):
                issues.append(
                    _issue(record, "unauthorized case requires forbidden_evidence_anchors")
                )
        if category == "degradation" and not _non_empty_string_list(
            record.value.get("allowed_degradation_reasons")
        ):
            issues.append(_issue(record, "degradation case requires allowed_degradation_reasons"))
    issues.extend(_distribution_issues(records, expected_distribution, expected_split))
    return issues


def duplicate_id_issues(records: Iterable[JsonlRecord]) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    seen: set[str] = set()
    for record in records:
        if record.case_id and record.case_id in seen:
            issues.append(_issue(record, f"duplicate case id across splits: {record.case_id}"))
        if record.case_id:
            seen.add(record.case_id)
    return issues


def _issue(record: JsonlRecord, reason: str) -> ValidationIssue:
    return ValidationIssue(record.path, record.line_number, record.case_id, reason)


def _safe_fixture(value: object, prefix: str) -> bool:
    if not isinstance(value, str) or not value:
        return False
    path = PurePosixPath(value)
    return not path.is_absolute() and ".." not in path.parts and value.startswith(prefix + "/")


def _non_empty_string_list(value: object) -> bool:
    return (
        isinstance(value, list)
        and bool(value)
        and all(isinstance(item, str) and item for item in value)
    )


def _distribution_issues(
    records: list[JsonlRecord], expected: dict[str, int], split: str
) -> list[ValidationIssue]:
    actual = Counter(record.value.get("category") for record in records)
    if actual == Counter(expected):
        return []
    path = records[0].path if records else Path(f"{split}.jsonl")
    return [
        ValidationIssue(
            path,
            None,
            None,
            f"category distribution for {split} is {dict(actual)}, expected {expected}",
        )
    ]
