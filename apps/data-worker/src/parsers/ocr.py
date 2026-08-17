"""Optional OCR engine access for scanned PDFs (third stage, P0-2).

The MVP wires the engine and a clear failure path without validating OCR
quality (no scanned samples yet).  ``rapidocr_onnxruntime`` is an optional,
load-on-demand dependency; when it is absent the engine reports an explicit
``ocr_unavailable`` error rather than silently skipping scanned pages.
"""

from __future__ import annotations

from typing import Protocol

from core.errors import ProcessingError


class OcrEngine(Protocol):
    """Recognize text from a rasterized page image (PNG bytes)."""

    def recognize(self, page_image: bytes) -> str: ...


class RapidOcrEngine:
    """Lazy RapidOCR adapter; loads the onnx engine only on first use."""

    def __init__(self) -> None:
        self._engine: object | None = None

    def recognize(self, page_image: bytes) -> str:
        engine = self._get_engine()
        try:
            result, _ = engine(page_image)
        except Exception as error:
            raise ProcessingError(
                "ocr_failed", "OCR engine failed to recognize the page"
            ) from error
        if not result:
            raise ProcessingError("ocr_failed", "OCR engine produced no text for the page")
        return "\n".join(str(item[1]) for item in result if len(item) > 1 and item[1])

    def _get_engine(self) -> object:
        if self._engine is None:
            try:
                from rapidocr_onnxruntime import RapidOCR
            except ImportError as error:
                raise ProcessingError(
                    "ocr_unavailable", "RapidOCR is not installed for scanned PDFs"
                ) from error
            try:
                self._engine = RapidOCR()
            except Exception as error:
                raise ProcessingError(
                    "ocr_unavailable", "RapidOCR engine could not be initialized"
                ) from error
        return self._engine
