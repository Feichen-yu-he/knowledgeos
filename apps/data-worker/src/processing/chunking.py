"""Cleaning and structure-first character chunking."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from core.errors import ProcessingError
from parsers.models import ParsedDocument, ParsedSegment
from processing.tokenization import normalize_search_text

CHUNKER_VERSION = "sprint0-structure-v1"


@dataclass(frozen=True, slots=True)
class Chunk:
    ordinal: int
    content: str
    search_text: str
    content_hash: str
    title: str | None
    section_path: list[str]
    page_number: int | None
    char_start: int
    char_end: int


def clean_and_chunk(document: ParsedDocument, *, target_size: int, overlap: int) -> list[Chunk]:
    """Preserve segments when practical; split oversized ones on paragraph/sentence boundaries."""
    cleaned = [_clean_segment(segment) for segment in document.segments]
    cleaned = [segment for segment in cleaned if segment.text]
    if not cleaned:
        raise ProcessingError("unsupported_or_empty_content", "Document contains no usable text")
    chunks: list[Chunk] = []
    cursor = 0
    for segment in cleaned:
        for text in _split_segment(segment.text, target_size, overlap):
            chunks.append(
                Chunk(
                    ordinal=len(chunks),
                    content=text,
                    search_text=normalize_search_text(text),
                    content_hash=hashlib.sha256(text.encode()).hexdigest(),
                    title=segment.title,
                    section_path=segment.section_path,
                    page_number=segment.page_number,
                    char_start=cursor,
                    char_end=cursor + len(text),
                )
            )
            cursor += len(text)
    return chunks


def _clean_segment(segment: ParsedSegment) -> ParsedSegment:
    text = segment.text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n[ \t]+", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return ParsedSegment(text, segment.title, segment.section_path, segment.page_number)


def _split_segment(text: str, target_size: int, overlap: int) -> list[str]:
    if len(text) <= target_size:
        return [text]
    result: list[str] = []
    start = 0
    while start < len(text):
        end = min(start + target_size, len(text))
        if end < len(text):
            boundary = max(
                text.rfind("\n\n", start, end),
                text.rfind("。", start, end),
                text.rfind(". ", start, end),
            )
            if boundary > start + target_size // 2:
                end = boundary + (1 if text[boundary] == "。" else 0)
        piece = text[start:end].strip()
        if piece:
            result.append(piece)
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return result
