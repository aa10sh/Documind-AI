"""Token-aware chunking preserving page numbers and exact token counts."""

from dataclasses import dataclass

import tiktoken
from langchain_text_splitters import RecursiveCharacterTextSplitter

from backend.documind.documents.extractors.base import ExtractedPage


@dataclass(frozen=True)
class ChunkRecord:
    """Chunk output ready for persistence and embedding generation."""

    chunk_index: int
    page_number: int | None
    content: str
    token_count: int


def get_token_encoding(model_name: str = "gpt-4o-mini") -> tiktoken.Encoding:
    """Return tiktoken encoding for the configured model (falls back to cl100k_base)."""
    try:
        return tiktoken.encoding_for_model(model_name)
    except KeyError:
        return tiktoken.get_encoding("cl100k_base")


def count_tokens(text: str, *, encoding: tiktoken.Encoding | None = None) -> int:
    """Count exact tokens using tiktoken."""
    if not text:
        return 0
    enc = encoding or get_token_encoding()
    return len(enc.encode(text, disallowed_special=()))


def chunk_pages(
    pages: list[ExtractedPage],
    *,
    chunk_size_tokens: int = 400,
    chunk_overlap_tokens: int = 80,
    model_name: str = "gpt-4o-mini",
) -> list[ChunkRecord]:
    """Split preprocessed pages into token-bounded chunks preserving page numbers."""
    encoding = get_token_encoding(model_name)

    def _length_fn(segment: str) -> int:
        return len(encoding.encode(segment, disallowed_special=()))

    splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_size_tokens,
        chunk_overlap=chunk_overlap_tokens,
        length_function=_length_fn,
        separators=["\n\n", "\n", ". ", " ", ""],
    )

    records: list[ChunkRecord] = []
    next_index = 0
    for page in pages:
        if not page.text:
            continue
        for piece in splitter.split_text(page.text):
            cleaned = piece.strip()
            if not cleaned:
                continue
            records.append(
                ChunkRecord(
                    chunk_index=next_index,
                    page_number=page.page_number,
                    content=cleaned,
                    token_count=_length_fn(cleaned),
                )
            )
            next_index += 1

    return records
