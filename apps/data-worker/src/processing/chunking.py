"""Cleaning and structure-first character chunking with parent-child hierarchy.

Parent-Child chunking (third stage) keeps two granularities: a **parent** chunk
holds a complete structural unit (one cleaned segment), while **child** chunks
are the precise retrieval units produced by splitting that segment.  A segment
that already fits the target size is emitted once as a self-contained chunk.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from core.errors import ProcessingError
from parsers.models import ParsedDocument, ParsedSegment
from processing.tokenization import normalize_search_text

CHUNKER_VERSION = "sprint2-parent-child-v1"


@dataclass(frozen=True, slots=True)
class Chunk:
    ordinal: int
    content: str
    search_text: str | None
    content_hash: str
    title: str | None
    section_path: list[str]
    page_number: int | None
    char_start: int
    char_end: int
    parent_ordinal: int | None
    is_parent: bool


def clean_and_chunk(document: ParsedDocument, *, target_size: int, overlap: int) -> list[Chunk]:
    """Produce parent (full structural unit) and child (precise retrieval unit) chunks.

    A segment that fits in ``target_size`` is emitted once as a self-contained chunk
    (``is_parent=False``, ``parent_ordinal=None``).  A larger segment becomes one parent
    chunk holding the full cleaned text, followed by child chunks split from it, each
    pointing at the parent via ``parent_ordinal``.
    """
    cleaned = [_clean_segment(segment) for segment in document.segments]
    cleaned = [segment for segment in cleaned if segment.text]
    if not cleaned:
        raise ProcessingError("unsupported_or_empty_content", "Document contains no usable text")
    chunks: list[Chunk] = []
    cursor = 0
    for segment in cleaned:
        pieces = _split_segment(segment.text, target_size, overlap)
        if len(pieces) == 1:
            chunks.append(
                _build_chunk(
                    segment,
                    pieces[0],
                    len(chunks),
                    None,
                    False,
                    cursor,
                    cursor + len(pieces[0]),
                )
            )
            cursor += len(pieces[0])
        else:
            parent_ordinal = len(chunks)
            chunks.append(
                _build_chunk(
                    segment,
                    segment.text,
                    parent_ordinal,
                    None,
                    True,
                    cursor,
                    cursor + len(segment.text),
                )
            )
            for piece in pieces:
                chunks.append(
                    _build_chunk(
                        segment,
                        piece,
                        len(chunks),
                        parent_ordinal,
                        False,
                        cursor,
                        cursor + len(piece),
                    )
                )
                cursor += len(piece)
    return chunks


def _build_chunk(
    segment: ParsedSegment,
    text: str,
    ordinal: int,
    parent_ordinal: int | None,
    is_parent: bool,
    char_start: int,
    char_end: int,
) -> Chunk:
    return Chunk(
        ordinal=ordinal,
        content=text,
        # Parent chunks are context-expansion units only; they carry no search_text
        # so their tsvector stays NULL and the keyword channel never matches them.
        search_text=None if is_parent else normalize_search_text(text),
        content_hash=hashlib.sha256(text.encode()).hexdigest(),
        title=segment.title,
        section_path=segment.section_path,
        page_number=segment.page_number,
        char_start=char_start,
        char_end=char_end,
        parent_ordinal=parent_ordinal,
        is_parent=is_parent,
    )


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
