"""Document-level quality scoring (0..1) for the third-stage data engineering.

A five-dimension heuristic score: completeness, readability, structure,
authority, and freshness.  Authority and freshness depend on metadata that the
MVP does not yet collect, so they fall back to a neutral default.  The score is
a weighted sum clamped to ``[0, 1]`` and persisted to ``documents.quality_score``.

Weights and defaults are the D-window proposal for decision E2.
"""

from __future__ import annotations

from parsers.models import ParsedDocument

WEIGHT_COMPLETENESS = 0.30
WEIGHT_READABILITY = 0.30
WEIGHT_STRUCTURE = 0.20
WEIGHT_AUTHORITY = 0.10
WEIGHT_FRESHNESS = 0.10

# Metadata-backed dimensions; neutral until document metadata is collected.
DEFAULT_AUTHORITY = 0.5
DEFAULT_FRESHNESS = 0.5

# A document at or above this length is considered complete.
_TARGET_CHARS = 2000

_CONTROL_CHARS = frozenset({"\x00", "\x01", "\x02", "\x03", "\x04", "\x05", "\x06", "\x07"})


def score_quality(parsed: ParsedDocument) -> float:
    """Score a parsed document from 0 (empty/garbage) to ~0.9 (MVP maximum)."""
    text = "\n".join(segment.text for segment in parsed.segments).strip()
    if not text:
        return 0.0
    completeness = _completeness(text)
    readability = _readability(text)
    structure = _structure(parsed)
    score = (
        completeness * WEIGHT_COMPLETENESS
        + readability * WEIGHT_READABILITY
        + structure * WEIGHT_STRUCTURE
        + DEFAULT_AUTHORITY * WEIGHT_AUTHORITY
        + DEFAULT_FRESHNESS * WEIGHT_FRESHNESS
    )
    return min(max(score, 0.0), 1.0)


def _completeness(text: str) -> float:
    return min(len(text) / _TARGET_CHARS, 1.0)


def _readability(text: str) -> float:
    if not text:
        return 0.0
    bad = sum(1 for char in text if char == "�" or (char in _CONTROL_CHARS))
    return max(1.0 - bad / len(text), 0.0)


def _structure(parsed: ParsedDocument) -> float:
    sections = {tuple(segment.section_path) for segment in parsed.segments if segment.section_path}
    title_bonus = 1 if parsed.title else 0
    return min((len(sections) + title_bonus) / 4, 1.0)
