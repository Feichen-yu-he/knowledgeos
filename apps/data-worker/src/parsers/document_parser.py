"""Parsers for structured documents: PDF, DOCX, Markdown, plain text, XLSX, CSV."""

from __future__ import annotations

import csv
import io
from pathlib import Path

import fitz
from docx import Document as DocxDocument

from core.errors import ProcessingError
from parsers.models import ParsedDocument, ParsedSegment
from parsers.ocr import OcrEngine

PARSER_VERSION = "sprint2-data-v1"

_XLSX_MIME_TYPES = {
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.ms-excel",
}
_CSV_MIME_TYPES = {"text/csv", "application/csv"}
_PPTX_MIME_TYPES = {
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/vnd.ms-powerpoint",
}


def parse_document(
    *, content: bytes, mime_type: str, filename: str, ocr_engine: OcrEngine | None = None
) -> ParsedDocument:
    suffix = Path(filename).suffix.lower()
    if mime_type == "application/pdf" or suffix == ".pdf":
        return _parse_pdf(content, ocr_engine)
    if (
        mime_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        or suffix == ".docx"
    ):
        return _parse_docx(content)
    if suffix == ".xlsx" or mime_type in _XLSX_MIME_TYPES:
        return _parse_xlsx(content)
    if suffix == ".csv" or mime_type in _CSV_MIME_TYPES:
        return _parse_csv(content)
    if suffix == ".pptx" or mime_type in _PPTX_MIME_TYPES:
        return _parse_pptx(content)
    if mime_type == "text/markdown" or suffix in {".md", ".markdown"}:
        return _parse_markdown(content)
    if mime_type == "text/plain" or suffix == ".txt":
        return _parse_txt(content)
    raise ProcessingError("unsupported_format", "Document format is not supported")


def _parse_pdf(content: bytes, ocr_engine: OcrEngine | None = None) -> ParsedDocument:
    try:
        pdf = fitz.open(stream=content, filetype="pdf")
    except (fitz.FileDataError, RuntimeError, ValueError) as error:
        raise ProcessingError("parse_failed", "PDF could not be parsed") from error
    try:
        last_table_header: list[str] | None = None
        segments: list[ParsedSegment] = []
        for index, page in enumerate(pdf, start=1):
            table = _detect_table(page)
            if table is not None:
                header = table[0]
                if last_table_header is not None and _headers_equal(header, last_table_header):
                    # Cross-page continuation: repeated header row, drop it.
                    rows = [last_table_header] + table[1:]
                else:
                    rows = table
                    last_table_header = header
                text = _tabular_segment_text(rows)
            else:
                last_table_header = None  # a non-table page breaks cross-page continuation
                text = page.get_text("text").strip()
                if not text and page.get_images():
                    text = _ocr_page(page, ocr_engine)
            segments.append(
                ParsedSegment(text=text, title=None, section_path=[], page_number=index)
            )
    finally:
        pdf.close()
    return ParsedDocument(segments=segments)


def _detect_table(page: fitz.Page) -> list[list[str]] | None:
    """Detect a regular text-aligned table and return its rows, or None to fall back.

    Uses word coordinates only: rows are grouped by baseline, and a table is only
    reported when every row carries the same number of words on aligned columns.
    Unreliable layouts (merged cells, multi-word cells) return None so the caller
    falls back to plain text extraction.
    """
    words = page.get_text("words")
    if len(words) < 4:
        return None
    lines = _group_words_by_y(words)
    if len(lines) < 2:
        return None
    rows = [[word[4] for word in sorted(line, key=lambda word: word[0])] for line in lines]
    if len({len(row) for row in rows}) != 1:
        return None
    if len(rows[0]) < 2:
        return None
    return rows


def _group_words_by_y(words: list[tuple], tolerance: float = 3.0) -> list[list[tuple]]:
    ordered = sorted(words, key=lambda word: word[1])
    lines: list[list[tuple]] = []
    current: list[tuple] = []
    current_y: float | None = None
    for word in ordered:
        y = word[1]
        if current_y is None or abs(y - current_y) <= tolerance:
            current.append(word)
            current_y = y if current_y is None else current_y
        else:
            lines.append(current)
            current = [word]
            current_y = y
    if current:
        lines.append(current)
    return lines


def _headers_equal(left: list[str], right: list[str]) -> bool:
    return [cell.strip() for cell in left] == [cell.strip() for cell in right]


def _ocr_page(page: fitz.Page, ocr_engine: OcrEngine | None) -> str:
    if ocr_engine is None:
        raise ProcessingError(
            "ocr_unavailable", "Scanned PDF page requires OCR but no engine is configured"
        )
    try:
        pixmap = page.get_pixmap(dpi=200)
        image_bytes = pixmap.tobytes("png")
    except Exception as error:
        raise ProcessingError("ocr_failed", "Could not rasterize PDF page for OCR") from error
    return ocr_engine.recognize(image_bytes)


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


def _parse_xlsx(content: bytes) -> ParsedDocument:
    try:
        from openpyxl import load_workbook
    except ImportError as error:
        raise ProcessingError("parse_failed", "openpyxl is unavailable for XLSX parsing") from error
    try:
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as error:
        raise ProcessingError("parse_failed", "XLSX could not be parsed") from error
    try:
        segments: list[ParsedSegment] = []
        for sheet_name in workbook.sheetnames:
            rows = [_normalize_row(row) for row in workbook[sheet_name].iter_rows(values_only=True)]
            text = _tabular_segment_text(rows)
            if text:
                segments.append(ParsedSegment(text, None, [sheet_name]))
        if not segments:
            raise ProcessingError("unsupported_or_empty_content", "XLSX contains no usable text")
        return ParsedDocument(segments=segments)
    finally:
        workbook.close()


def _parse_csv(content: bytes) -> ParsedDocument:
    text = _decode_text(content)
    try:
        rows = [_normalize_row(row) for row in csv.reader(io.StringIO(text))]
    except csv.Error as error:
        raise ProcessingError("parse_failed", "CSV could not be parsed") from error
    segment_text = _tabular_segment_text(rows)
    if not segment_text:
        raise ProcessingError("unsupported_or_empty_content", "CSV contains no usable text")
    return ParsedDocument(segments=[ParsedSegment(segment_text, None, [])])


def _parse_pptx(content: bytes) -> ParsedDocument:
    try:
        from pptx import Presentation
    except ImportError as error:
        raise ProcessingError(
            "parse_failed", "python-pptx is unavailable for PPTX parsing"
        ) from error
    try:
        presentation = Presentation(io.BytesIO(content))
    except Exception as error:
        raise ProcessingError("parse_failed", "PPTX could not be parsed") from error
    segments: list[ParsedSegment] = []
    for index, slide in enumerate(presentation.slides, start=1):
        title = _slide_title(slide)
        body = _slide_body(slide, title)
        notes = _slide_notes(slide)
        parts = [part for part in (title, body, f"备注: {notes}" if notes else "") if part]
        text = "\n".join(parts).strip()
        if not text:
            continue  # skip empty slides
        segments.append(
            ParsedSegment(
                text=text,
                title=title or None,
                section_path=[title] if title else [],
                page_number=index,
            )
        )
    if not segments:
        raise ProcessingError("unsupported_or_empty_content", "PPTX contains no usable text")
    return ParsedDocument(segments=segments)


def _slide_title(slide: object) -> str:
    title = slide.shapes.title  # type: ignore[attr-defined]
    if title is not None and title.has_text_frame:
        return title.text_frame.text.strip()
    return ""


def _slide_body(slide: object, title: str) -> str:
    parts: list[str] = []
    for shape in slide.shapes:  # type: ignore[attr-defined]
        if not shape.has_text_frame:
            continue
        text = shape.text_frame.text.strip()
        if not text or text == title:
            continue
        parts.append(text)
    return "\n".join(parts)


def _slide_notes(slide: object) -> str:
    if not slide.has_notes_slide:  # type: ignore[attr-defined]
        return ""
    return slide.notes_slide.notes_text_frame.text.strip()  # type: ignore[attr-defined]


def _normalize_row(row: tuple[object, ...] | list[object]) -> list[str]:
    return [_cell_text(cell) for cell in row]


def _cell_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _tabular_segment_text(rows: list[list[str]]) -> str:
    """Turn header + data rows into searchable ``header: value`` units.

    The header row names each column; every data row becomes one line of
    ``header: value`` pairs so the column correspondence is never lost.
    """
    if not rows:
        return ""
    header = rows[0]
    lines: list[str] = []
    for row in rows[1:]:
        cells: list[str] = []
        for index, value in enumerate(row):
            if not value:
                continue
            name = header[index] if index < len(header) and header[index] else f"列{index + 1}"
            cells.append(f"{name}: {value}")
        if cells:
            lines.append("；".join(cells))
    return "\n".join(lines)


def _decode_text(content: bytes) -> str:
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return content.decode("utf-8", errors="replace")
