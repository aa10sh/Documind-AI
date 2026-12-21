"""Cached map-reduce document summarization service powered by LangGraph."""

import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session

from backend.documind.ai.graphs.summary_graph import build_summary_graph
from backend.documind.ai.providers.llm_provider import LLMProvider
from backend.documind.core.config import Settings
from backend.documind.core.exceptions import BadRequestError, NotFoundError
from backend.documind.db.repositories.document_repo import DocumentRepository


@dataclass(frozen=True)
class SummaryResult:
    document_id: uuid.UUID
    filename: str
    summary: str
    cached: bool
    used_map_reduce: bool


def _group_chunks_into_sections(texts: list[str], *, max_chars: int = 4500) -> list[str]:
    sections: list[str] = []
    current: list[str] = []
    size = 0
    for text in texts:
        if current and size + len(text) > max_chars:
            sections.append("\n\n".join(current))
            current = [text]
            size = len(text)
        else:
            current.append(text)
            size += len(text)
    if current:
        sections.append("\n\n".join(current))
    return sections


class SummaryService:
    """Summarizes processed chunks without re-parsing files from storage."""

    def __init__(self, db: Session, settings: Settings, llm: LLMProvider) -> None:
        self.db = db
        self.settings = settings
        self.llm = llm
        self.doc_repo = DocumentRepository(db)

    def summarize_document(
        self,
        *,
        document_id: uuid.UUID,
        user_id: uuid.UUID,
        force_refresh: bool = False,
    ) -> SummaryResult:
        doc = self.doc_repo.get_document(document_id, user_id)
        if doc is None:
            raise NotFoundError("Document was not found.")

        if doc.summary_cache and not force_refresh:
            return SummaryResult(
                document_id=doc.id,
                filename=doc.original_filename,
                summary=doc.summary_cache,
                cached=True,
                used_map_reduce=False,
            )

        chunks = self.doc_repo.list_chunks(doc.id, user_id)
        if not chunks:
            raise BadRequestError(
                "Document has no processed text yet. Process the document first."
            )

        sections = _group_chunks_into_sections([c.content for c in chunks])
        graph = build_summary_graph(
            self.llm,
            max_output_tokens=self.settings.max_output_tokens,
        )
        result = graph.invoke({"sections": sections})
        summary_text = result.get("final_summary", "").strip()

        try:
            self.doc_repo.set_summary_cache(doc, summary_text)
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

        return SummaryResult(
            document_id=doc.id,
            filename=doc.original_filename,
            summary=summary_text,
            cached=False,
            used_map_reduce=bool(result.get("used_map_reduce")),
        )
