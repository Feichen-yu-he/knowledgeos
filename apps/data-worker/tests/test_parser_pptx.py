from io import BytesIO

import pytest
from pptx import Presentation

from core.errors import ProcessingError
from parsers.document_parser import parse_document


def _make_pptx(slides: list[tuple[str, str, str]]) -> bytes:
    prs = Presentation()
    for title, body, notes in slides:
        slide = prs.slides.add_slide(prs.slide_layouts[1])
        if title:
            slide.shapes.title.text = title
        if body:
            slide.placeholders[1].text = body
        if notes:
            slide.notes_slide.notes_text_frame.text = notes
    buffer = BytesIO()
    prs.save(buffer)
    return buffer.getvalue()


def test_pptx_extracts_title_body_and_notes() -> None:
    content = _make_pptx([("产品介绍", "这是正文内容。", "这是备注。")])
    parsed = parse_document(
        content=content, mime_type="application/octet-stream", filename="a.pptx"
    )
    assert len(parsed.segments) == 1
    segment = parsed.segments[0]
    assert segment.section_path == ["产品介绍"]
    assert segment.page_number == 1
    assert "产品介绍" in segment.text
    assert "这是正文内容。" in segment.text
    assert "备注: 这是备注。" in segment.text


def test_pptx_multiple_slides() -> None:
    content = _make_pptx([("第一页", "A", ""), ("第二页", "B", "")])
    parsed = parse_document(
        content=content, mime_type="application/octet-stream", filename="a.pptx"
    )
    assert [segment.section_path for segment in parsed.segments] == [["第一页"], ["第二页"]]
    assert [segment.page_number for segment in parsed.segments] == [1, 2]


def test_pptx_empty_slide_is_skipped() -> None:
    content = _make_pptx([("", "", ""), ("有内容", "正文", "")])
    parsed = parse_document(
        content=content, mime_type="application/octet-stream", filename="a.pptx"
    )
    assert len(parsed.segments) == 1
    assert parsed.segments[0].section_path == ["有内容"]


def test_pptx_all_empty_fails() -> None:
    content = _make_pptx([("", "", "")])
    with pytest.raises(ProcessingError, match="no usable text"):
        parse_document(content=content, mime_type="application/octet-stream", filename="a.pptx")


def test_pptx_broken_fails_clearly() -> None:
    with pytest.raises(ProcessingError, match="PPTX could not"):
        parse_document(
            content=b"not a real pptx", mime_type="application/octet-stream", filename="a.pptx"
        )
