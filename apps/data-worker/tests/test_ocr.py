import base64

import fitz
import pytest

from core.errors import ProcessingError
from parsers.document_parser import parse_document
from parsers.ocr import RapidOcrEngine

_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)


class FakeOcrEngine:
    def __init__(self, text: str = "识别出的文本", *, error: bool = False) -> None:
        self.text = text
        self.error = error
        self.called = 0

    def recognize(self, page_image: bytes) -> str:
        self.called += 1
        if self.error:
            raise ProcessingError("ocr_failed", "boom")
        return self.text


def _scanned_pdf() -> bytes:
    pdf = fitz.open()
    page = pdf.new_page()
    page.insert_image(page.rect, stream=_TINY_PNG)  # 图片页，无文本层
    return pdf.tobytes()


def _text_pdf() -> bytes:
    pdf = fitz.open()
    page = pdf.new_page()
    page.insert_text((72, 72), "hello pdf")
    return pdf.tobytes()


def test_text_pdf_does_not_trigger_ocr() -> None:
    engine = FakeOcrEngine()
    parsed = parse_document(
        content=_text_pdf(), mime_type="application/pdf", filename="a.pdf", ocr_engine=engine
    )
    assert engine.called == 0
    assert parsed.segments[0].text.strip() == "hello pdf"


def test_scanned_pdf_triggers_ocr() -> None:
    engine = FakeOcrEngine("识别出的扫描文本")
    parsed = parse_document(
        content=_scanned_pdf(), mime_type="application/pdf", filename="a.pdf", ocr_engine=engine
    )
    assert engine.called >= 1
    assert any("识别出的扫描文本" in segment.text for segment in parsed.segments)


def test_scanned_pdf_without_engine_fails_clearly() -> None:
    with pytest.raises(ProcessingError, match="no engine"):
        parse_document(content=_scanned_pdf(), mime_type="application/pdf", filename="a.pdf")


def test_ocr_failure_marks_clearly() -> None:
    engine = FakeOcrEngine(error=True)
    with pytest.raises(ProcessingError, match="boom"):
        parse_document(
            content=_scanned_pdf(), mime_type="application/pdf", filename="a.pdf", ocr_engine=engine
        )


def test_rapid_ocr_engine_fails_clearly_when_uninstalled() -> None:
    engine = RapidOcrEngine()
    with pytest.raises(ProcessingError, match="RapidOCR is not installed"):
        engine.recognize(b"fake png bytes")
