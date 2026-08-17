"""Normalized parser output consumed by cleaning and chunking."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ParsedSegment:
    text: str
    title: str | None
    section_path: list[str]
    page_number: int | None = None


@dataclass(frozen=True, slots=True)
class ParsedDocument:
    segments: list[ParsedSegment]
    title: str | None = None
    source_type: str | None = None
    source_object_id: str | None = None
