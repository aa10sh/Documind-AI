"""Encoding-safe plain-text extractor."""

from backend.documind.documents.extractors.base import DocumentExtractor, ExtractedPage

_FALLBACK_ENCODINGS = ("utf-8-sig", "utf-8", "cp1252", "latin-1")


class TxtExtractor(DocumentExtractor):
    """Decodes TXT bytes safely across UTF-8 and common legacy encodings."""

    def extract(self, data: bytes) -> list[ExtractedPage]:
        decoded: str | None = None
        for encoding in _FALLBACK_ENCODINGS:
            try:
                decoded = data.decode(encoding)
                break
            except UnicodeDecodeError:
                continue

        if decoded is None:
            decoded = data.decode("utf-8", errors="replace")

        return [
            ExtractedPage(
                page_number=1,
                text=decoded.strip(),
                needs_ocr=False,
                ocr_applied=False,
            )
        ]
