"""PyMuPDF-based PDF extractor with per-page metadata and OCR-eligibility detection."""

import pymupdf

from backend.documind.core.exceptions import BadRequestError
from backend.documind.documents.extractors.base import DocumentExtractor, ExtractedPage


class PdfExtractor(DocumentExtractor):
    """Extracts text page-by-page using PyMuPDF (fast, low memory, None-safe)."""

    def __init__(self, *, min_text_chars_per_page: int = 30) -> None:
        self.min_text_chars_per_page = min_text_chars_per_page

    def extract(self, data: bytes) -> list[ExtractedPage]:
        pages: list[ExtractedPage] = []
        try:
            doc = pymupdf.open(stream=data, filetype="pdf")
        except (RuntimeError, ValueError) as exc:
            raise BadRequestError("PDF file could not be opened or is corrupted.") from exc

        try:
            for index in range(doc.page_count):
                page = doc.load_page(index)
                raw_text = page.get_text("text") or ""
                cleaned = raw_text.strip()
                needs_ocr = len(cleaned) < self.min_text_chars_per_page
                pages.append(
                    ExtractedPage(
                        page_number=index + 1,
                        text=cleaned,
                        needs_ocr=needs_ocr,
                        ocr_applied=False,
                    )
                )
        finally:
            doc.close()

        return pages
