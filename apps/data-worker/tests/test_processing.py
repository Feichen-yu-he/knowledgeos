import hashlib

import fitz
import pytest
from docx import Document as DocxDocument

from core.errors import ProcessingError
from parsers.document_parser import parse_document
from parsers.models import ParsedDocument, ParsedSegment
from processing.chunking import clean_and_chunk
from processing.tokenization import normalize_search_text


def test_pdf_parser_keeps_page_numbers() -> None:
    pdf = fitz.open()
    page = pdf.new_page()
    page.insert_text((72, 72), "hello pdf")
    parsed = parse_document(content=pdf.tobytes(), mime_type="application/pdf", filename="a.pdf")
    assert parsed.segments[0].text.strip() == "hello pdf"
    assert parsed.segments[0].page_number == 1


def test_empty_pdf_fails_after_cleaning() -> None:
    pdf = fitz.open()
    pdf.new_page()
    parsed = parse_document(
        content=pdf.tobytes(), mime_type="application/pdf", filename="empty.pdf"
    )
    with pytest.raises(ProcessingError, match="no usable text"):
        clean_and_chunk(parsed, target_size=700, overlap=120)


def test_docx_parser_tracks_headings() -> None:
    doc = DocxDocument()
    doc.add_heading("Top", level=1)
    doc.add_paragraph("Body text")
    from io import BytesIO

    buffer = BytesIO()
    doc.save(buffer)
    parsed = parse_document(
        content=buffer.getvalue(),
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        filename="a.docx",
    )
    assert parsed.segments[0].section_path == ["Top"]


def test_markdown_and_txt_parse() -> None:
    markdown = parse_document(content=b"# H\n\nText", mime_type="text/markdown", filename="a.md")
    markdown_long_ext = parse_document(
        content=b"# H\n\nText", mime_type="application/octet-stream", filename="a.markdown"
    )
    plain = parse_document(content=b"Text", mime_type="text/plain", filename="a.txt")
    assert markdown.segments[0].section_path == ["H"]
    assert markdown_long_ext.segments[0].section_path == ["H"]
    assert plain.segments[0].text == "Text"


@pytest.mark.parametrize(
    "content,mime,filename",
    [
        (b"", "text/plain", "a.txt"),
        (
            b"not docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "a.docx",
        ),
    ],
)
def test_empty_and_broken_content_fail(content: bytes, mime: str, filename: str) -> None:
    if filename.endswith(".docx"):
        with pytest.raises(ProcessingError):
            parse_document(content=content, mime_type=mime, filename=filename)
    else:
        parsed = parse_document(content=content, mime_type=mime, filename=filename)
        with pytest.raises(ProcessingError, match="no usable text"):
            clean_and_chunk(parsed, target_size=700, overlap=120)


def test_chunk_metadata_primitives_are_stable_and_overlapped() -> None:
    text = "甲" * 1500
    chunks = clean_and_chunk(
        ParsedDocument([ParsedSegment(text=text, title="T", section_path=["T"])]),
        target_size=700,
        overlap=120,
    )
    assert [chunk.ordinal for chunk in chunks] == list(range(len(chunks)))
    assert all(len(chunk.content_hash) == 64 for chunk in chunks)
    assert chunks[0].content_hash == hashlib.sha256(chunks[0].content.encode()).hexdigest()
    assert chunks[0].content[-120:] == chunks[1].content[:120]


def test_chunk_search_text_is_normalized_from_content() -> None:
    segment = ParsedSegment(
        text="错误码 ERR-1001 表示数据库连接失败。", title=None, section_path=[]
    )
    chunks = clean_and_chunk(ParsedDocument([segment]), target_size=700, overlap=120)
    assert len(chunks) == 1
    assert chunks[0].search_text == normalize_search_text(chunks[0].content)
