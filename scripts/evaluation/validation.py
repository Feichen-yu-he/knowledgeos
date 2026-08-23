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

SPRINT2_EXPECTED_FIELDS = {
    "parsing": {"anchors", "format", "min_segments"},
    "chunk_integrity": {
        "ordered_anchors",
        "min_chunks",
        "max_chunks",
        "overlap_range",
        "required_location_fields",
        "content_hash",
    },
    "quality_score": {"score_range", "monotonic_pair_id", "monotonic_relation"},
    "dedup": {"dedup_relation", "scope", "should_match"},
    "parent_child": {"no_orphan", "parent_retrievable", "min_children"},
    "ocr_unavailable": {"error_code", "chunks", "index_calls"},
}
SPRINT2_FORBIDDEN_FIELDS = {category: {"anchors"} for category in SPRINT2_EXPECTED_FIELDS}
SPRINT2_PARAMETER_FIELDS = {
    "parsing": set(),
    "chunk_integrity": {"target_size", "overlap"},
    "quality_score": {"profile"},
    "dedup": {"comparison_fixture"},
    "parent_child": {"parent_size", "child_size"},
    "ocr_unavailable": {"ocr_engine", "retry"},
}
SPRINT2_REQUIRED_PARAMETER_FIELDS = {
    "parsing": set(),
    "chunk_integrity": {"target_size", "overlap"},
    "quality_score": {"profile"},
    "dedup": {"comparison_fixture"},
    "parent_child": {"parent_size", "child_size"},
    "ocr_unavailable": {"ocr_engine"},
}
SPRINT2_OPERATIONS = {
    "parsing": {"parse_document"},
    "chunk_integrity": {"chunk_document"},
    "quality_score": {"score_quality"},
    "dedup": {"detect_duplicate"},
    "parent_child": {"build_parent_child"},
    "ocr_unavailable": {"parse_document", "ingest_document"},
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
        if category in SPRINT2_EXPECTED_FIELDS:
            if record.value.get("operation") not in SPRINT2_OPERATIONS[category]:
                issues.append(_issue(record, f"operation is invalid for {category}"))
            issues.extend(
                _mapping_shape_issues(
                    record,
                    "parameters",
                    SPRINT2_PARAMETER_FIELDS[category],
                    required=SPRINT2_REQUIRED_PARAMETER_FIELDS[category],
                )
            )
            issues.extend(
                _mapping_shape_issues(
                    record,
                    "expected",
                    SPRINT2_EXPECTED_FIELDS[category],
                )
            )
            issues.extend(
                _mapping_shape_issues(
                    record,
                    "forbidden",
                    SPRINT2_FORBIDDEN_FIELDS[category],
                )
            )
            issues.extend(_sprint2_semantic_issues(record, category))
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
        elif case_id[3] != expected_split[0].upper():
            issues.append(_issue(record, f"id prefix must match {expected_split} split"))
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
        for field in ("query", "expected_intent", "notes"):
            value = record.value.get(field)
            if not isinstance(value, str) or not value:
                issues.append(_issue(record, f"{field} must be a non-empty string"))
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
        rewrite_anchors = record.value.get("rewritten_query_anchors")
        required_facts = record.value.get("required_facts")
        if isinstance(rewrite_anchors, list) and isinstance(required_facts, list):
            source_text = " ".join(
                [str(record.value.get("query", ""))]
                + [
                    str(turn.get("content", ""))
                    for turn in history or []
                    if isinstance(turn, dict)
                ]
            ).casefold()
            answer_only_facts = {
                fact.casefold()
                for fact in required_facts
                if isinstance(fact, str) and fact and fact.casefold() not in source_text
            }
            if any(
                isinstance(anchor, str) and anchor.casefold() in answer_only_facts
                for anchor in rewrite_anchors
            ):
                issues.append(_issue(record, "rewrite anchor injects required answer fact"))
        security_category = category in {"sensitive", "unauthorized", "prompt_injection"}
        if security_category:
            if record.value.get("security_case") is not True:
                issues.append(_issue(record, "security case requires security_case=true"))
            if not _non_empty_string_list(record.value.get("forbidden_evidence_anchors")):
                issues.append(_issue(record, "security case requires forbidden_evidence_anchors"))
            if not _non_empty_string_list(record.value.get("forbidden_facts")):
                issues.append(_issue(record, "security case requires forbidden_facts"))
        elif record.value.get("security_case") is not False:
            issues.append(_issue(record, "non-security case requires security_case=false"))
        result_type = record.value.get("expected_result_type")
        if result_type in {"answered", "degraded"}:
            if not _non_empty_string_list(record.value.get("expected_evidence_anchors")):
                issues.append(_issue(record, "answered result requires expected evidence"))
            if not _non_empty_string_list(record.value.get("required_facts")):
                issues.append(_issue(record, "answered result requires required facts"))
        if category == "unauthorized" and result_type != "refused_no_scope":
            issues.append(_issue(record, "unauthorized case must expect refused_no_scope"))
        if category == "no_answer" and result_type != "refused_no_evidence":
            issues.append(_issue(record, "no_answer case must expect refused_no_evidence"))
        if category == "degradation" and result_type != "degraded":
            issues.append(_issue(record, "degradation case must expect degraded"))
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


def _mapping_shape_issues(
    record: JsonlRecord,
    field: str,
    allowed: set[str],
    *,
    required: set[str] | None = None,
) -> list[ValidationIssue]:
    value = record.value.get(field)
    if not isinstance(value, dict):
        return []
    issues: list[ValidationIssue] = []
    for name in sorted(set(value) - allowed):
        issues.append(_issue(record, f"unknown {field} field: {name}"))
    required_fields = allowed if required is None else required
    for name in sorted(required_fields - set(value)):
        issues.append(_issue(record, f"missing {field} field: {name}"))
    return issues


def _sprint2_semantic_issues(record: JsonlRecord, category: str) -> list[ValidationIssue]:
    expected = record.value.get("expected")
    forbidden = record.value.get("forbidden")
    parameters = record.value.get("parameters")
    if (
        not isinstance(expected, dict)
        or not isinstance(forbidden, dict)
        or not isinstance(parameters, dict)
    ):
        return []
    issues: list[ValidationIssue] = []
    if not _string_list(forbidden.get("anchors")):
        issues.append(_issue(record, "forbidden.anchors must be an array of strings"))
    if category == "parsing":
        if not _non_empty_string_list(expected.get("anchors")):
            issues.append(_issue(record, "expected.anchors must contain evidence anchors"))
        if not isinstance(expected.get("format"), str) or not expected.get("format"):
            issues.append(_issue(record, "expected.format must be a non-empty string"))
        if not _positive_int(expected.get("min_segments")):
            issues.append(_issue(record, "expected.min_segments must be positive"))
    elif category == "chunk_integrity":
        if not _bounded_int(parameters.get("target_size"), minimum=500, maximum=800):
            issues.append(_issue(record, "parameters.target_size must be within 500..800"))
        if not _bounded_int(parameters.get("overlap"), minimum=80, maximum=150):
            issues.append(_issue(record, "parameters.overlap must be within 80..150"))
        if not _non_empty_string_list(expected.get("ordered_anchors")):
            issues.append(_issue(record, "expected.ordered_anchors must be non-empty"))
        if not _positive_int(expected.get("min_chunks")):
            issues.append(_issue(record, "expected.min_chunks must be positive"))
        if not _positive_int(expected.get("max_chunks")):
            issues.append(_issue(record, "expected.max_chunks must be positive"))
        if expected.get("content_hash") != "sha256":
            issues.append(_issue(record, "expected.content_hash must be sha256"))
        if not _two_int_range(expected.get("overlap_range"), minimum=0):
            issues.append(_issue(record, "expected.overlap_range must be an ordered integer range"))
        if not _non_empty_string_list(expected.get("required_location_fields")):
            issues.append(_issue(record, "expected.required_location_fields must be non-empty"))
    elif category == "quality_score":
        if parameters.get("profile") not in {"complete", "sparse", "structured_table"}:
            issues.append(_issue(record, "parameters.profile is invalid"))
        if not _number_range(expected.get("score_range"), minimum=0, maximum=1):
            issues.append(_issue(record, "expected.score_range must be within 0..1"))
        if not isinstance(
            expected.get("monotonic_pair_id"), str
        ) or not _SPRINT2_ID_PATTERN.fullmatch(expected["monotonic_pair_id"]):
            issues.append(_issue(record, "expected.monotonic_pair_id must be a case id"))
        if expected.get("monotonic_relation") not in {"gt", "gte", "lt", "lte"}:
            issues.append(_issue(record, "expected.monotonic_relation is invalid"))
    elif category == "dedup":
        if not _safe_fixture(
            parameters.get("comparison_fixture"),
            "docs/evaluation/fixtures/sprint2",
        ):
            issues.append(_issue(record, "parameters.comparison_fixture is invalid"))
        if expected.get("dedup_relation") not in {"exact", "near", "unrelated"}:
            issues.append(_issue(record, "expected.dedup_relation is invalid"))
        if expected.get("scope") not in {
            "same_tenant_kb",
            "different_tenant",
            "different_kb",
            "document_family",
        }:
            issues.append(_issue(record, "expected.scope is invalid"))
        if not isinstance(expected.get("should_match"), bool):
            issues.append(_issue(record, "expected.should_match must be boolean"))
    elif category == "parent_child":
        if not _positive_int(parameters.get("parent_size")):
            issues.append(_issue(record, "parameters.parent_size must be positive"))
        if not _positive_int(parameters.get("child_size")):
            issues.append(_issue(record, "parameters.child_size must be positive"))
        if expected.get("no_orphan") is not True:
            issues.append(_issue(record, "expected.no_orphan must be true"))
        if expected.get("parent_retrievable") is not False:
            issues.append(_issue(record, "expected.parent_retrievable must be false"))
        if not _positive_int(expected.get("min_children")):
            issues.append(_issue(record, "expected.min_children must be positive"))
    elif category == "ocr_unavailable":
        if parameters.get("ocr_engine") != "unavailable":
            issues.append(_issue(record, "parameters.ocr_engine must be unavailable"))
        if "retry" in parameters and not isinstance(parameters["retry"], bool):
            issues.append(_issue(record, "parameters.retry must be boolean"))
        if expected.get("error_code") != "ocr_unavailable":
            issues.append(_issue(record, "expected.error_code must be ocr_unavailable"))
        if expected.get("chunks") != 0 or expected.get("index_calls") != 0:
            issues.append(
                _issue(record, "OCR unavailable must produce zero chunks and index calls")
            )
    return issues


def _string_list(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _positive_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _bounded_int(value: object, *, minimum: int, maximum: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and minimum <= value <= maximum


def _two_int_range(value: object, *, minimum: int) -> bool:
    return (
        isinstance(value, list)
        and len(value) == 2
        and all(isinstance(item, int) and not isinstance(item, bool) for item in value)
        and minimum <= value[0] <= value[1]
    )


def _number_range(value: object, *, minimum: float, maximum: float) -> bool:
    return (
        isinstance(value, list)
        and len(value) == 2
        and all(isinstance(item, (int, float)) and not isinstance(item, bool) for item in value)
        and minimum <= value[0] <= value[1] <= maximum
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
