"""Disabled-by-default vision OCR adapter placeholder (no paid API required)."""

from backend.documind.core.exceptions import BadRequestError
from backend.documind.documents.extractors.base import ExtractedPage
from backend.documind.documents.ocr.base import OCRProvider, OCRRunSummary


class DisabledVisionOCRProvider(OCRProvider):
    """Explicit placeholder ensuring paid vision OCR is never invoked implicitly."""

    def apply_ocr(
        self,
        *,
        pdf_bytes: bytes,
        pages: list[ExtractedPage],
        max_ocr_pages: int,
        truncate_on_limit: bool = True,
    ) -> OCRRunSummary:
        raise BadRequestError(
            "Vision-based OCR is disabled by default. Enable local Tesseract OCR instead."
        )
