"""OCR provider ABC and execution summary dataclass."""

from abc import ABC, abstractmethod
from dataclasses import dataclass

from backend.documind.documents.extractors.base import ExtractedPage


@dataclass(frozen=True)
class OCRRunSummary:
    """Tracks eligible, processed, and skipped OCR pages explicitly."""

    ocr_pages_eligible: int
    ocr_pages_processed: int
    ocr_pages_skipped: int
    ocr_truncated: bool
    unavailable_reason: str | None = None


class OCRProvider(ABC):
    """Contract for applying OCR only to pages flagged ``needs_ocr=True``."""

    @abstractmethod
    def apply_ocr(
        self,
        *,
        pdf_bytes: bytes,
        pages: list[ExtractedPage],
        max_ocr_pages: int,
        truncate_on_limit: bool = True,
    ) -> OCRRunSummary:
        """Mutate eligible pages in place with OCR text and return accounting stats."""
