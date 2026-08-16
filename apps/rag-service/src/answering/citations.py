"""Run-local citation id assignment, streaming validation, and final extraction."""

from __future__ import annotations

import re

from core.errors import CitationValidationError

CITATION_PATTERN = re.compile(r"\[E(\d+)\]")
# A trailing "[...(" never longer than 8 chars) that may still become a marker.
_TAIL_PATTERN = re.compile(r"\[[^\]\[]{0,8}$")

_MAX_CARRY_CHARS = 8


class CitationStreamValidator:
    """Incrementally validates citation ids as model text streams in.

    The model may only cite ids assigned to this run's evidence. The first
    unknown or out-of-run id aborts generation immediately. A short carry
    buffer handles markers split across stream chunks (``[E`` + ``1]``).
    """

    def __init__(self, valid_ids: frozenset[str]) -> None:
        self._valid_ids = valid_ids
        self._buffer = ""
        self.cited_ids: list[str] = []

    def validate(self, text: str) -> str:
        """Return the incoming text; raise on the first invalid citation."""
        self._buffer += text
        matched_end = 0
        for match in CITATION_PATTERN.finditer(self._buffer):
            evidence_id = f"E{match.group(1)}"
            if evidence_id not in self._valid_ids:
                raise CitationValidationError(
                    f"Model cited evidence id {evidence_id} which is not part of this run"
                )
            if evidence_id not in self.cited_ids:
                self.cited_ids.append(evidence_id)
            matched_end = match.end()
        if matched_end:
            self._buffer = self._buffer[matched_end:]
        tail = _TAIL_PATTERN.search(self._buffer)
        self._buffer = (tail.group(0) if tail else "")[-_MAX_CARRY_CHARS:]
        return text


def extract_cited_evidence_ids(answer: str) -> list[str]:
    """Return the ordered, deduplicated evidence ids actually cited in the answer."""
    seen: list[str] = []
    for match in CITATION_PATTERN.finditer(answer):
        evidence_id = f"E{match.group(1)}"
        if evidence_id not in seen:
            seen.append(evidence_id)
    return seen


def looks_like_model_refusal(answer: str) -> bool:
    """Detect the prompt-mandated refusal reply so it can map to a safe refusal."""
    stripped = answer.strip()
    if not stripped:
        return True
    return stripped.startswith("无法回答") or stripped.startswith("无法依据")
