"""Strict JSONL loading with stable, actionable diagnostics."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    path: Path
    line_number: int | None
    case_id: str | None
    reason: str

    def render(self) -> str:
        location = str(self.path)
        if self.line_number is not None:
            location += f":{self.line_number}"
        if self.case_id:
            location += f" case={self.case_id}"
        return f"{location} {self.reason}"


class AssetValidationError(ValueError):
    def __init__(self, issues: list[ValidationIssue] | tuple[ValidationIssue, ...] | str) -> None:
        if isinstance(issues, str):
            self.issues = ()
            message = issues
        else:
            self.issues = tuple(issues)
            message = "\n".join(issue.render() for issue in self.issues)
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class JsonlRecord:
    path: Path
    line_number: int
    case_id: str | None
    value: dict[str, object]


def load_jsonl(path: Path) -> list[JsonlRecord]:
    issues: list[ValidationIssue] = []
    records: list[JsonlRecord] = []
    seen_ids: set[str] = set()
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise AssetValidationError(f"{path} could not be read: {error}") from error
    if raw.startswith(b"\xef\xbb\xbf"):
        issues.append(ValidationIssue(path, 1, None, "UTF-8 BOM is not allowed"))
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise AssetValidationError(f"{path}:{error.start + 1} invalid UTF-8") from error
    for line_number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            issues.append(ValidationIssue(path, line_number, None, "blank line is not allowed"))
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as error:
            issues.append(
                ValidationIssue(path, line_number, None, f"invalid JSON at column {error.colno}")
            )
            continue
        if not isinstance(value, dict):
            issues.append(ValidationIssue(path, line_number, None, "JSON value must be an object"))
            continue
        case_id = value.get("id") if isinstance(value.get("id"), str) else None
        if case_id:
            if case_id in seen_ids:
                issues.append(
                    ValidationIssue(path, line_number, case_id, f"duplicate case id: {case_id}")
                )
            seen_ids.add(case_id)
        records.append(JsonlRecord(path, line_number, case_id, value))
    if issues:
        raise AssetValidationError(issues)
    return records
