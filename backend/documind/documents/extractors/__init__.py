"""Document text extractors preserving per-page metadata."""

from backend.documind.documents.extractors.base import (
    DocumentExtractor,
    ExtractedPage,
    extract_document_pages,
)
from backend.documind.documents.extractors.docx_extractor import DocxExtractor
from backend.documind.documents.extractors.pdf_extractor import PdfExtractor
from backend.documind.documents.extractors.txt_extractor import TxtExtractor

__all__ = [
    "DocumentExtractor",
    "DocxExtractor",
    "ExtractedPage",
    "PdfExtractor",
    "TxtExtractor",
    "extract_document_pages",
]
