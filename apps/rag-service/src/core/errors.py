"""Sanitized domain errors used by the HTTP boundary."""

from __future__ import annotations

from enum import StrEnum


class RetrievalError(Exception):
    """A safe, categorized operational retrieval failure."""

    def __init__(self, category: str, message: str) -> None:
        super().__init__(message)
        self.category = category
        self.message = message


class ProviderErrorCategory(StrEnum):
    """LLM provider failure classes the pipeline can react to and log safely."""

    AUTH = "auth"
    RATE_LIMIT = "rate_limit"
    TIMEOUT = "timeout"
    UPSTREAM_5XX = "upstream_5xx"
    CONTRACT = "contract"


class ProviderError(Exception):
    """A categorized upstream LLM provider failure."""

    def __init__(self, category: ProviderErrorCategory, message: str) -> None:
        super().__init__(message)
        self.category = category
        self.message = message


class CitationValidationError(Exception):
    """The model emitted a citation id that is not part of this run's evidence."""
