"""Low-RAM, single-page streaming Tesseract OCR provider (primary local engine)."""

import io
import shutil

import pymupdf
import pytesseract
from PIL import Image

from backend.documind.core.exceptions import BadRequestError
from backend.documind.core.logging import logger
from backend.documind.documents.extractors.base import ExtractedPage
from backend.documind.documents.ocr.base import OCRProvider, OCRRunSummary


class TesseractOCRProvider(OCRProvider):
    """Applies Tesseract OCR (e.g. ``eng+hin``) serially one page at a time.

    Designed for Render Free 512 MB RAM:
    - Rasterizes only pages flagged ``needs_ocr=True``.
    - Enforces ``max_ocr_pages`` strictly on eligible pages (not digital pages).
    - Releases PyMuPDF pixmap & PIL image after every page.
    """

    def __init__(
        self,
        *,
        languages: str = "eng+hin",
        dpi: int = 180,
    ) -> None:
        self.languages = languages
        self.dpi = dpi

    @staticmethod
    def is_available() -> bool:
        return shutil.which("tesseract") is not None

    def _ocr_single_page(self, doc: pymupdf.Document, page_number: int) -> str:
        page = doc.load_page(page_number - 1)
        scale = self.dpi / 72.0
        matrix = pymupdf.Matrix(scale, scale)
        pix = page.get_pixmap(matrix=matrix, colorspace=pymupdf.csGRAY, alpha=False)
        try:
            png_bytes = pix.tobytes("png")
        finally:
            pix = None  # release native MuPDF memory immediately

        with Image.open(io.BytesIO(png_bytes)) as img:
            return pytesseract.image_to_string(img, lang=self.languages) or ""

    def apply_ocr(
        self,
        *,
        pdf_bytes: bytes,
        pages: list[ExtractedPage],
        max_ocr_pages: int,
        truncate_on_limit: bool = True,
    ) -> OCRRunSummary:
        eligible = [p for p in pages if p.needs_ocr]
        if not eligible:
            return OCRRunSummary(
                ocr_pages_eligible=0,
                ocr_pages_processed=0,
                ocr_pages_skipped=0,
                ocr_truncated=False,
            )

        if not truncate_on_limit and len(eligible) > max_ocr_pages:
            raise BadRequestError(
                f"Document has {len(eligible)} pages requiring OCR, exceeding limit "
                f"of {max_ocr_pages}."
            )

        to_process = eligible[:max_ocr_pages]
        skipped_count = max(0, len(eligible) - len(to_process))
        truncated = skipped_count > 0

        if not to_process:
            return OCRRunSummary(
                ocr_pages_eligible=len(eligible),
                ocr_pages_processed=0,
                ocr_pages_skipped=skipped_count,
                ocr_truncated=truncated,
            )

        if not self.is_available():
            logger.warning(
                "Tesseract binary not found; skipping OCR for "
                f"{len(eligible)} eligible page(s)."
            )
            return OCRRunSummary(
                ocr_pages_eligible=len(eligible),
                ocr_pages_processed=0,
                ocr_pages_skipped=len(eligible),
                ocr_truncated=True,
                unavailable_reason="tesseract_not_installed",
            )

        processed = 0
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        try:
            for page in to_process:
                try:
                    ocr_text = self._ocr_single_page(doc, page.page_number).strip()
                    if ocr_text:
                        page.text = ocr_text
                        page.ocr_applied = True
                    processed += 1
                except pytesseract.TesseractError as exc:
                    logger.warning(
                        f"Tesseract failed on page {page.page_number}: {type(exc).__name__}"
                    )
                    skipped_count += 1
                    truncated = True
        finally:
            doc.close()

        return OCRRunSummary(
            ocr_pages_eligible=len(eligible),
            ocr_pages_processed=processed,
            ocr_pages_skipped=skipped_count,
            ocr_truncated=truncated,
        )
