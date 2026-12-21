"""Modular LangGraph node functions wrapping Module 5 AI components.

Nodes emit structured progress/token events through LangGraph's supported
``get_stream_writer()`` mechanism and NEVER emit skipped conditional stages.
No node calls ``db.commit()`` — transaction ownership stays in ``ChatService``.
"""

import uuid
from dataclasses import dataclass
from typing import Any

from langgraph.config import get_stream_writer

from backend.documind.ai.graphs.state import ChatGraphState
from backend.documind.ai.memory.context_budget import (
    HistoryMessage,
    assemble_rag_context,
)
from backend.documind.ai.providers.llm_provider import LLMProvider
from backend.documind.ai.rag.generator import (
    INSUFFICIENT_EVIDENCE_MESSAGE,
    INSUFFICIENT_EVIDENCE_MESSAGE_HI,
    build_citations,
    is_insufficient_evidence_answer,
)
from backend.documind.ai.rag.language_detector import detect_language
from backend.documind.ai.rag.query_processor import normalize_query
from backend.documind.ai.rag.query_rewriter import QueryRewriter, needs_query_rewrite
from backend.documind.ai.rag.retriever import RAGRetriever
from backend.documind.ai.rag.translator import Translator
from backend.documind.core.config import Settings
from backend.documind.core.constants import LanguageCode
from backend.documind.db.repositories.vector_base import RetrievedChunk


@dataclass
class ChatGraphDeps:
    settings: Settings
    llm: LLMProvider
    retriever: RAGRetriever
    translator: Translator
    rewriter: QueryRewriter
    load_context_fn: Any  # callable(user_id, thread_id) -> (history, summary, doc_ids)


def _emit(event_type: str, payload: dict[str, Any]) -> None:
    try:
        writer = get_stream_writer()
        writer({"event": event_type, "data": payload})
    except RuntimeError:
        # Outside streaming execution (e.g., graph.invoke fallback) — safely ignore.
        return


def _serialize_chunk(chunk: RetrievedChunk) -> dict[str, Any]:
    return {
        "chunk_id": str(chunk.chunk_id),
        "document_id": str(chunk.document_id),
        "filename": chunk.filename,
        "chunk_index": chunk.chunk_index,
        "page_number": chunk.page_number,
        "content": chunk.content,
        "token_count": chunk.token_count,
        "score": float(chunk.score),
    }


def _deserialize_chunk(raw: dict[str, Any]) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=uuid.UUID(raw["chunk_id"]),
        document_id=uuid.UUID(raw["document_id"]),
        filename=raw["filename"],
        chunk_index=int(raw["chunk_index"]),
        page_number=raw.get("page_number"),
        content=raw["content"],
        token_count=int(raw.get("token_count", 0)),
        score=float(raw.get("score", 0.0)),
    )


def _to_history_messages(raw_history: list[dict[str, str]]) -> list[HistoryMessage]:
    return [
        HistoryMessage(role=item["role"], content=item["content"])
        for item in raw_history
    ]


def build_chat_nodes(deps: ChatGraphDeps) -> dict[str, Any]:
    """Create thin, testable node callables bound to injected dependencies."""

    def load_context_node(state: ChatGraphState) -> dict[str, Any]:
        normalized = normalize_query(state["raw_query"])
        history, rolling_summary, doc_ids = deps.load_context_fn(
            uuid.UUID(state["user_id"]),
            uuid.UUID(state["thread_id"]),
        )
        return {
            "normalized_query": normalized,
            "history": history,
            "rolling_summary": rolling_summary,
            "document_ids": [str(d) for d in doc_ids] if doc_ids is not None else None,
            "status": "running",
        }

    def detect_language_node(state: ChatGraphState) -> dict[str, Any]:
        _emit(
            "progress",
            {
                "stage": "detecting_language",
                "message": "Detecting query language...",
                "request_id": state["request_id"],
                "thread_id": state["thread_id"],
            },
        )
        lang = detect_language(
            state["normalized_query"],
            requested_mode=state.get("requested_language", "auto"),
        )
        return {
            "detected_language": lang.value,
            "english_query": state["normalized_query"],
            "retrieval_query": state["normalized_query"],
            "query_rewritten": False,
        }

    def translate_query_node(state: ChatGraphState) -> dict[str, Any]:
        _emit(
            "progress",
            {
                "stage": "translating_query",
                "message": "Translating Hindi query to English...",
                "request_id": state["request_id"],
                "thread_id": state["thread_id"],
            },
        )
        english_query = deps.translator.to_english(
            state["normalized_query"],
            source_language=LanguageCode.HINDI,
        )
        return {
            "english_query": english_query,
            "retrieval_query": english_query,
        }

    def rewrite_query_node(state: ChatGraphState) -> dict[str, Any]:
        _emit(
            "progress",
            {
                "stage": "rewriting_query",
                "message": "Refining follow-up query with context...",
                "request_id": state["request_id"],
                "thread_id": state["thread_id"],
            },
        )
        history_msgs = _to_history_messages(state.get("history", []))
        rewritten, changed = deps.rewriter.rewrite_if_needed(
            question=state["english_query"],
            history=history_msgs,
        )
        return {
            "retrieval_query": rewritten,
            "query_rewritten": changed,
        }

    def retrieve_documents_node(state: ChatGraphState) -> dict[str, Any]:
        _emit(
            "progress",
            {
                "stage": "retrieving_documents",
                "message": "Searching your documents...",
                "request_id": state["request_id"],
                "thread_id": state["thread_id"],
            },
        )
        raw_doc_ids = state.get("document_ids")
        doc_filter = [uuid.UUID(d) for d in raw_doc_ids] if raw_doc_ids is not None else None
        chunks = deps.retriever.retrieve(
            user_id=uuid.UUID(state["user_id"]),
            query=state["retrieval_query"],
            document_ids=doc_filter,
        )
        return {"retrieved_chunks": [_serialize_chunk(c) for c in chunks]}

    def build_context_node(state: ChatGraphState) -> dict[str, Any]:
        _emit(
            "progress",
            {
                "stage": "building_context",
                "message": "Allocating context within the 2,000-token budget...",
                "request_id": state["request_id"],
                "thread_id": state["thread_id"],
            },
        )
        chunks = [_deserialize_chunk(c) for c in state.get("retrieved_chunks", [])]
        if not chunks:
            return {
                "included_chunks": [],
                "citations": [],
                "insufficient_evidence": True,
                "total_input_tokens": 0,
                "context_truncated": False,
                "budget_breakdown": {},
            }

        assembled = assemble_rag_context(
            question=state["english_query"],
            chunks=chunks,
            history=_to_history_messages(state.get("history", [])),
            rolling_summary=state.get("rolling_summary", ""),
            max_input_tokens=deps.settings.max_input_tokens,
            chunk_budget_cap=deps.settings.retrieved_chunks_token_budget,
            max_chunk_reallocation_tokens=deps.settings.max_chunk_reallocation_tokens,
            history_budget_cap=deps.settings.recent_history_token_budget,
            summary_budget_cap=deps.settings.rolling_summary_token_budget,
            model_name=deps.settings.openai_chat_model,
        )
        return {
            "included_chunks": [_serialize_chunk(c) for c in assembled.included_chunks],
            "citations": build_citations(assembled.included_chunks),
            "insufficient_evidence": len(assembled.included_chunks) == 0,
            "total_input_tokens": assembled.total_input_tokens,
            "context_truncated": assembled.truncated,
            "budget_breakdown": assembled.breakdown,
        }

    def generate_response_node(state: ChatGraphState) -> dict[str, Any]:
        if state.get("insufficient_evidence"):
            is_non_english = state.get("detected_language") in {
                LanguageCode.HINDI.value,
                LanguageCode.MIXED_HI_EN.value,
            }
            return {
                "english_answer": INSUFFICIENT_EVIDENCE_MESSAGE,
                "final_answer": (
                    INSUFFICIENT_EVIDENCE_MESSAGE_HI
                    if is_non_english
                    else INSUFFICIENT_EVIDENCE_MESSAGE
                ),
                "citations": [],
                "status": "completed",
            }

        _emit(
            "progress",
            {
                "stage": "generating_response",
                "message": "Generating grounded response...",
                "request_id": state["request_id"],
                "thread_id": state["thread_id"],
            },
        )

        # Re-assemble exact bounded messages from included_chunks for hard token safety.
        included = [_deserialize_chunk(c) for c in state.get("included_chunks", [])]
        assembled = assemble_rag_context(
            question=state["english_query"],
            chunks=included,
            history=_to_history_messages(state.get("history", [])),
            rolling_summary=state.get("rolling_summary", ""),
            max_input_tokens=deps.settings.max_input_tokens,
            chunk_budget_cap=deps.settings.retrieved_chunks_token_budget,
            max_chunk_reallocation_tokens=deps.settings.max_chunk_reallocation_tokens,
            history_budget_cap=deps.settings.recent_history_token_budget,
            summary_budget_cap=deps.settings.rolling_summary_token_budget,
            model_name=deps.settings.openai_chat_model,
        )

        is_non_english = state.get("detected_language") in {
            LanguageCode.HINDI.value,
            LanguageCode.MIXED_HI_EN.value,
        }
        pieces: list[str] = []
        # Stream tokens directly for English answers. For Hindi/Hinglish, generate the
        # canonical English answer honestly first, then emit translating_response.
        for chunk in deps.llm.stream(
            assembled.messages,
            max_output_tokens=deps.settings.max_output_tokens,
        ):
            if chunk:
                pieces.append(chunk)
                if not is_non_english:
                    _emit(
                        "token",
                        {
                            "text": chunk,
                            "request_id": state["request_id"],
                            "thread_id": state["thread_id"],
                        },
                    )

        english_answer = "".join(pieces).strip() or INSUFFICIENT_EVIDENCE_MESSAGE
        refused = is_insufficient_evidence_answer(english_answer)
        if refused:
            return {
                "english_answer": INSUFFICIENT_EVIDENCE_MESSAGE,
                "final_answer": (
                    INSUFFICIENT_EVIDENCE_MESSAGE_HI
                    if is_non_english
                    else english_answer
                ),
                "citations": [],
                "insufficient_evidence": True,
                "total_input_tokens": assembled.total_input_tokens,
                "status": "completed",
            }
        return {
            "english_answer": english_answer,
            "final_answer": english_answer,
            "citations": build_citations(assembled.included_chunks),
            "total_input_tokens": assembled.total_input_tokens,
            "status": "completed",
        }

    def translate_response_node(state: ChatGraphState) -> dict[str, Any]:
        _emit(
            "progress",
            {
                "stage": "translating_response",
                "message": "Translating response to Hindi...",
                "request_id": state["request_id"],
                "thread_id": state["thread_id"],
            },
        )
        hindi_answer = deps.translator.from_english(
            state["english_answer"],
            target_language=LanguageCode.HINDI,
        )
        return {
            "final_answer": hindi_answer,
            "status": "completed",
        }

    # Conditional routing helpers (deterministic — zero extra LLM calls).
    def route_after_detect(state: ChatGraphState) -> str:
        if state.get("detected_language") in {
            LanguageCode.HINDI.value,
            LanguageCode.MIXED_HI_EN.value,
        }:
            return "translate_query"
        return _route_rewrite_or_retrieve(state)

    def _route_rewrite_or_retrieve(state: ChatGraphState) -> str:
        history_msgs = _to_history_messages(state.get("history", []))
        if needs_query_rewrite(state.get("english_query", ""), history_msgs):
            return "rewrite_query"
        return "retrieve_documents"

    def route_after_generate(state: ChatGraphState) -> str:
        # Skip unnecessary LLM translation call when returning the localized refusal message.
        if state.get("insufficient_evidence"):
            return "__end__"
        if state.get("detected_language") in {
            LanguageCode.HINDI.value,
            LanguageCode.MIXED_HI_EN.value,
        }:
            return "translate_response"
        return "__end__"

    return {
        "load_context": load_context_node,
        "detect_language": detect_language_node,
        "translate_query": translate_query_node,
        "rewrite_query": rewrite_query_node,
        "retrieve_documents": retrieve_documents_node,
        "build_context": build_context_node,
        "generate_response": generate_response_node,
        "translate_response": translate_response_node,
        "route_after_detect": route_after_detect,
        "route_after_translate_query": _route_rewrite_or_retrieve,
        "route_after_generate": route_after_generate,
    }
