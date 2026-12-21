"""Input query normalization prior to language detection and retrieval."""

import re

from backend.documind.core.exceptions import BadRequestError

_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SPACE_RE = re.compile(r"\s+")


def normalize_query(raw_query: str) -> str:
    """Clean whitespace/control characters while preserving punctuation and Devanagari."""
    cleaned = _CONTROL_RE.sub("", raw_query or "")
    cleaned = _SPACE_RE.sub(" ", cleaned).strip()
    if not cleaned:
        raise BadRequestError("Query cannot be empty.")
    return cleaned
