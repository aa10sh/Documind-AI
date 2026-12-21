"""Serializable TypedDict state definitions for LangGraph workflows.

All fields use plain JSON/msgpack-safe primitives so SqliteSaver and PostgresSaver
checkpoint cleanly across restarts without storing ORM objects.
"""

from typing import TypedDict


class ChatGraphState(TypedDict, total=False):
    request_id: str
    user_id: str
    thread_id: str
    input_type: str  # "text" | "voice"
    requested_language: str  # "auto" | "en" | "hi"
    raw_query: str
    normalized_query: str
    detected_language: str  # "en" | "hi"
    english_query: str
    retrieval_query: str
    query_rewritten: bool
    document_ids: list[str] | None
    history: list[dict[str, str]]  # [{"role": "user"|"assistant", "content": "..."}]
    rolling_summary: str
    retrieved_chunks: list[dict]  # serialized RetrievedChunk dicts
    included_chunks: list[dict]  # subset that actually fit inside 2,000-token budget
    citations: list[dict]
    english_answer: str
    final_answer: str
    insufficient_evidence: bool
    total_input_tokens: int
    context_truncated: bool
    budget_breakdown: dict[str, int]
    status: str  # "running" | "completed" | "failed"
    error_message: str | None


class SummaryGraphState(TypedDict, total=False):
    sections: list[str]
    section_summaries: list[str]
    final_summary: str
    used_map_reduce: bool
