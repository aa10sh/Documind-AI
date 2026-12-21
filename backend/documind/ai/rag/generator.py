"""Grounded RAG answer generator enforcing hard 2,000-token input cap and real citations."""

from collections.abc import Sequence
from dataclasses import dataclass, field

from backend.documind.ai.memory.context_budget import (
    AssembledContext,
    HistoryMessage,
    assemble_rag_context,
)
from backend.documind.ai.providers.llm_provider import LLMProvider
from backend.documind.core.config import Settings
from backend.documind.db.repositories.vector_base import RetrievedChunk

INSUFFICIENT_EVIDENCE_MESSAGE = (
    "I could not find sufficient information in the uploaded documents "
    "to answer this question."
)

INSUFFICIENT_EVIDENCE_MESSAGE_HI = (
    "मुझे अपलोड किए गए दस्तावेज़ों में इस प्रश्न का उत्तर देने के लिए पर्याप्त जानकारी नहीं मिली।"
)

_REFUSAL_PHRASES = (
    "could not find sufficient information",
    "cannot find sufficient information",
    "not find sufficient information",
    "insufficient information in the uploaded documents",
    "not enough information in the uploaded documents",
    "no relevant information in the uploaded documents",
    "does not contain information about",
    "do not contain information about",
)


def is_insufficient_evidence_answer(answer: str) -> bool:
    """Return True when the LLM output is a standard grounded refusal."""
    low = (answer or "").lower()
    return any(phrase in low for phrase in _REFUSAL_PHRASES)


@dataclass(frozen=True)
class GenerationResult:
    """Output of RAG generation including verifiable source citations and token stats."""

    answer: str
    citations: list[dict]
    insufficient_evidence: bool
    total_input_tokens: int
    context_truncated: bool
    budget_breakdown: dict[str, int] = field(default_factory=dict)


def build_citations(chunks: Sequence[RetrievedChunk]) -> list[dict]:
    """Construct deduplicated citation records strictly from retrieved chunk metadata.

    Never invents document names or page numbers.
    """
    seen: set[tuple[str, int | None, int]] = set()
    citations: list[dict] = []
    for chunk in chunks:
        key = (str(chunk.document_id), chunk.page_number, chunk.chunk_index)
        if key in seen:
            continue
        seen.add(key)
        citations.append(
            {
                "document_id": str(chunk.document_id),
                "filename": chunk.filename,
                "page_number": chunk.page_number,
                "chunk_index": chunk.chunk_index,
                "score": round(float(chunk.score), 4),
                "document_deleted": False,
            }
        )
    return citations


class RAGGenerator:
    """Generates grounded answers strictly within the configured 2,000/600 token limits."""

    def __init__(self, *, llm: LLMProvider, settings: Settings) -> None:
        self.llm = llm
        self.settings = settings

    def assemble_context(
        self,
        *,
        question: str,
        chunks: Sequence[RetrievedChunk],
        history: Sequence[HistoryMessage] = (),
        rolling_summary: str = "",
    ) -> AssembledContext:
        return assemble_rag_context(
            question=question,
            chunks=chunks,
            history=history,
            rolling_summary=rolling_summary,
            max_input_tokens=self.settings.max_input_tokens,
            chunk_budget_cap=self.settings.retrieved_chunks_token_budget,
            max_chunk_reallocation_tokens=self.settings.max_chunk_reallocation_tokens,
            history_budget_cap=self.settings.recent_history_token_budget,
            summary_budget_cap=self.settings.rolling_summary_token_budget,
            model_name=self.settings.openai_chat_model,
        )

    def generate(
        self,
        *,
        question: str,
        chunks: Sequence[RetrievedChunk],
        history: Sequence[HistoryMessage] = (),
        rolling_summary: str = "",
    ) -> GenerationResult:
        # Never fabricate an answer or spend LLM tokens when retrieved evidence is empty.
        if not chunks:
            return GenerationResult(
                answer=INSUFFICIENT_EVIDENCE_MESSAGE,
                citations=[],
                insufficient_evidence=True,
                total_input_tokens=0,
                context_truncated=False,
            )

        assembled = self.assemble_context(
            question=question,
            chunks=chunks,
            history=history,
            rolling_summary=rolling_summary,
        )

        # Defense-in-depth assertion matching hard 2,000-token rule.
        if assembled.total_input_tokens > self.settings.max_input_tokens:
            raise ValueError(
                f"Assembled prompt ({assembled.total_input_tokens}) exceeded "
                f"hard limit ({self.settings.max_input_tokens})."
            )

        if not assembled.included_chunks:
            return GenerationResult(
                answer=INSUFFICIENT_EVIDENCE_MESSAGE,
                citations=[],
                insufficient_evidence=True,
                total_input_tokens=assembled.total_input_tokens,
                context_truncated=assembled.truncated,
                budget_breakdown=assembled.breakdown,
            )

        answer = self.llm.generate(
            assembled.messages,
            max_output_tokens=self.settings.max_output_tokens,
        ).strip()

        return GenerationResult(
            answer=answer or INSUFFICIENT_EVIDENCE_MESSAGE,
            citations=build_citations(assembled.included_chunks),
            insufficient_evidence=False,
            total_input_tokens=assembled.total_input_tokens,
            context_truncated=assembled.truncated,
            budget_breakdown=assembled.breakdown,
        )
