"""Expected, safe-to-report processing failures."""

from __future__ import annotations


class ProcessingError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.safe_message = message[:2000]


class FinalizationError(RuntimeError):
    """The PostgreSQL terminal transaction failed after external indexing completed."""
