"""Sanitized domain errors used by the HTTP boundary."""

from __future__ import annotations


class RetrievalError(Exception):
    """A safe, categorized operational retrieval failure."""

    def __init__(self, category: str, message: str) -> None:
        super().__init__(message)
        self.category = category
        self.message = message
