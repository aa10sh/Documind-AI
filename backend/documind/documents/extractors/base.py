"""Base extractor interface and page dataclass."""

from abc import ABC, abstractmethod
from dataclasses import dataclass

from backend.documind.core.exceptions import BadRequestError


@dataclass
class ExtractedPage:
    """Extracted text for a single document page/section."""

    page_number: int
    text: str
    needs_ocr: bool = False
    ocr_applied: bool = False


class DocumentExtractor(ABC):
    """Contract for extracting structured page-level text from raw bytes."""

    @abstractmethod
    def extract(self, data: bytes) -> list[ExtractedPage]:
        """Extract ordered pages from file bytes."""


def extract_document_pages(
    *,
    extension: str,
    data: bytes,
    min_text_chars_per_page: int = 30,
) -> list[ExtractedPage]:
    """Dispatch extraction by validated lowercase extension."""
    ext = extension.lower()
    if ext == ".pdf":
        from backend.documind.documents.extractors.pdf_extractor import PdfExtractor

        return PdfExtractor(min_text_chars_per_page=min_text_chars_per_page).extract(data)
    if ext == ".docx":
        from backend.documind.documents.extractors.docx_extractor import DocxExtractor

        return DocxExtractor().extract(data)
    if ext == ".txt":
        from backend.documind.documents.extractors.txt_extractor import TxtExtractor

        return TxtExtractor().extract(data)

    raise BadRequestError(f"Unsupported file extension for extraction: {ext}")
