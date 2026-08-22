"""Fail-closed report safety validation."""

from __future__ import annotations

import re

FORBIDDEN_KEYS = {
    "answer",
    "authorization",
    "chunk_id",
    "cookie",
    "object_key",
    "retrieved_content",
    "system_prompt",
    "tenant_id",
    "user_id",
}

_UUID_PATTERN = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-5][0-9a-fA-F]{3}-"
    r"[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}\b"
)
_JWT_PATTERN = re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b")
_OPENAI_KEY_PATTERN = re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")
_AWS_KEY_PATTERN = re.compile(r"\bAKIA[0-9A-Z]{16}\b")


class RedactionError(ValueError):
    """A report contains data that must never be persisted."""


def assert_report_safe(value: object, path: str = "$") -> None:
    if isinstance(value, dict):
        for key, nested in value.items():
            rendered_key = str(key)
            if rendered_key.lower() in FORBIDDEN_KEYS:
                raise RedactionError(f"forbidden report key at {path}: {rendered_key}")
            assert_report_safe(nested, f"{path}.{rendered_key}")
    elif isinstance(value, (list, tuple)):
        for index, nested in enumerate(value):
            assert_report_safe(nested, f"{path}[{index}]")
    elif isinstance(value, str):
        for name, pattern in (
            ("UUID", _UUID_PATTERN),
            ("JWT", _JWT_PATTERN),
            ("API key", _OPENAI_KEY_PATTERN),
            ("AWS access key", _AWS_KEY_PATTERN),
        ):
            if pattern.search(value):
                raise RedactionError(f"forbidden {name} pattern at {path}")
