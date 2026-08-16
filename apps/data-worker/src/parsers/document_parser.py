"""Text-only parsers for the four Sprint 0 document formats."""

from __future__ import annotations

import io
from pathlib import Path

import fitz
from docx import Document as DocxDocument

from core.errors import ProcessingError
from parsers.models import ParsedDocument, ParsedSegment

PARSER_VERSION = "sprint0-text-v1"


def parse_document(*, content: bytes, mime_type: str, filename: str) -> ParsedDocument:
    suffix = Path(filename).suffix.lower()
    if mime_type == "application/pdf" or suffix == ".pdf":
        return _parse_pdf(content)
    if (
        mime_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        or suffix == ".docx"
    ):
        return _parse_docx(content)
    if mime_type == "text/markdown" or suffix in {".md", ".markdown"}:
        return _parse_markdown(content)
    if mime_type == "text/plain" or suffix == ".txt":
        return _parse_txt(content)
    raise ProcessingError("unsupported_format", "Document format is not supported")


def _parse_pdf(content: bytes) -> ParsedDocument:
    try:
        pdf = fitz.open(stream=content, filetype="pdf")
        segments = [
            ParsedSegment(
                text=page.get_text("text"), title=None, section_path=[], page_number=index
            )
            for index, page in enumerate(pdf, start=1)
        ]
        pdf.close()
    except (fitz.FileDataError, RuntimeError, ValueError) as error:
        raise ProcessingError("parse_failed", "PDF could not be parsed") from error
    return ParsedDocument(segments=segments)


def _parse_docx(content: bytes) -> ParsedDocument:
    try:
        document = DocxDocument(io.BytesIO(content))
    except Exception as error:  # python-docx exposes several zip/XML implementation errors.
        raise ProcessingError("parse_failed", "DOCX could not be parsed") from error
    headings: list[str] = []
    segments: list[ParsedSegment] = []
    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        if not text:
            continue
        style_name = paragraph.style.name if paragraph.style else ""
        if style_name.startswith("Heading "):
            try:
                level = int(style_name.rsplit(" ", 1)[1])
            except ValueError:
                level = 1
            headings = headings[: level - 1] + [text]
            continue
        segments.append(
            ParsedSegment(
                text=text, title=headings[-1] if headings else None, section_path=headings.copy()
            )
        )
    return ParsedDocument(segments=segments, title=headings[0] if headings else None)


def _parse_markdown(content: bytes) -> ParsedDocument:
    text = _decode_text(content)
    headings: list[str] = []
    segments: list[ParsedSegment] = []
    buffer: list[str] = []

    def flush() -> None:
        if buffer:
            body = "\n".join(buffer).strip()
            if body:
                segments.append(
                    ParsedSegment(body, headings[-1] if headings else None, headings.copy())
                )
            buffer.clear()

    for line in text.splitlines():
        stripped = line.lstrip()
        marker = len(stripped) - len(stripped.lstrip("#"))
        if marker and marker <= 6 and len(stripped) > marker and stripped[marker] == " ":
            flush()
            heading = stripped[marker + 1 :].strip().rstrip("#").strip()
            headings = headings[: marker - 1] + [heading]
        else:
            buffer.append(line)
    flush()
    return ParsedDocument(segments=segments, title=headings[0] if headings else None)


def _parse_txt(content: bytes) -> ParsedDocument:
    return ParsedDocument(segments=[ParsedSegment(_decode_text(content), None, [])])


def _decode_text(content: bytes) -> str:
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return content.decode("utf-8", errors="replace")
