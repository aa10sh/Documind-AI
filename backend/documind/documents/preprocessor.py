"""Text preprocessing and normalization prior to token-aware chunking."""

import re

from backend.documind.documents.extractors.base import ExtractedPage

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SOFT_HYPHEN_WRAP_RE = re.compile(r"([A-Za-z])-\n([A-Za-z])")
_INLINE_WHITESPACE_RE = re.compile(r"[ \t]+")
_MULTI_NEWLINES_RE = re.compile(r"\n{3,}")


def preprocess_text(raw_text: str) -> str:
    """Clean extracted text without distorting technical terms, code, or Devanagari."""
    if not raw_text:
        return ""
    text = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL_CHARS_RE.sub("", text)
    text = _SOFT_HYPHEN_WRAP_RE.sub(r"\1\2", text)
    lines = [_INLINE_WHITESPACE_RE.sub(" ", line).strip() for line in text.split("\n")]
    text = "\n".join(lines)
    text = _MULTI_NEWLINES_RE.sub("\n\n", text)
    return text.strip()


def preprocess_pages(pages: list[ExtractedPage]) -> list[ExtractedPage]:
    """Normalize text in place across all extracted pages."""
    for page in pages:
        page.text = preprocess_text(page.text)
    return pages
