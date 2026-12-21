"""Hard 2,000-input-token priority-based context allocator.

Strict priority order (per approved architecture):
1. System instructions & RAG prompt framing (never dropped)
2. Current user query (never dropped; rejected cleanly if it alone exceeds budget)
3. Relevant retrieved document chunks (score-ranked, metadata header preserved, sentence-safe trim)
4. Recent conversation history (newest complete messages first)
5. Rolling conversation summary (lowest priority; sentence-safe trim if partial space remains)

Unused headroom may be reallocated, and the final assembled ``list[BaseMessage]``
(including OpenAI chat message framing tokens) is strictly verified <= ``max_input_tokens``.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage

from backend.documind.ai.memory.token_counter import (
    count_chat_messages_tokens,
    count_text_tokens,
    get_encoding,
)
from backend.documind.ai.prompts import load_prompt
from backend.documind.core.exceptions import BadRequestError
from backend.documind.db.repositories.vector_base import RetrievedChunk

# Matches sentence boundaries including English (. ! ?) and Hindi danda (।).
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?।])\s+")


@dataclass(frozen=True)
class HistoryMessage:
    """Minimal turn representation for context assembly."""

    role: str  # "user" or "assistant"
    content: str


@dataclass(frozen=True)
class AssembledContext:
    """Final token-verified prompt payload and accounting breakdown."""

    messages: list[BaseMessage]
    included_chunks: list[RetrievedChunk]
    included_history_count: int
    included_summary: bool
    total_input_tokens: int
    max_input_tokens: int
    truncated: bool
    breakdown: dict[str, int] = field(default_factory=dict)


def format_chunk_header(chunk: RetrievedChunk) -> str:
    """Format canonical citation header preserved even when chunk body is trimmed."""
    page_part = f"p. {chunk.page_number}" if chunk.page_number is not None else "p. ?"
    return f"[{chunk.filename}, {page_part}]"


def _truncate_sentence_safe(
    text: str,
    *,
    max_tokens: int,
    model_name: str,
) -> str:
    """Truncate text at a sentence boundary to fit within ``max_tokens``."""
    cleaned = text.strip()
    if not cleaned or max_tokens <= 0:
        return ""
    if count_text_tokens(cleaned, model_name=model_name) <= max_tokens:
        return cleaned

    sentences = _SENTENCE_SPLIT_RE.split(cleaned)
    kept: list[str] = []
    for sentence in sentences:
        candidate = " ".join([*kept, sentence]).strip()
        if count_text_tokens(candidate, model_name=model_name) <= max_tokens:
            kept.append(sentence)
        else:
            break

    if kept:
        return " ".join(kept).strip()

    # Single overly long sentence fallback: trim cleanly on token boundary with ellipsis.
    encoding = get_encoding(model_name)
    ellipsis_tokens = encoding.encode("...")
    allowed = max_tokens - len(ellipsis_tokens)
    if allowed <= 0:
        return ""
    tokens = encoding.encode(cleaned, disallowed_special=())[:allowed]
    return encoding.decode(tokens).rstrip() + "..."


def _build_messages(
    *,
    system_prompt: str,
    rag_template: str,
    question: str,
    summary_text: str,
    chunk_blocks: Sequence[str],
    history: Sequence[HistoryMessage],
) -> list[BaseMessage]:
    summary_section = f"Conversation summary:\n{summary_text}\n\n" if summary_text else ""
    if chunk_blocks:
        joined = "\n\n".join(chunk_blocks)
        context_section = f"Document context:\n{joined}\n\n"
    else:
        context_section = "Document context:\n(No relevant document excerpts found.)\n\n"

    human_prompt = rag_template.format(
        summary_section=summary_section,
        context_section=context_section,
        question=question,
    ).strip()

    messages: list[BaseMessage] = [SystemMessage(content=system_prompt)]
    for turn in history:
        if turn.role == "assistant":
            messages.append(AIMessage(content=turn.content))
        else:
            messages.append(HumanMessage(content=turn.content))
    messages.append(HumanMessage(content=human_prompt))
    return messages


def assemble_rag_context(
    *,
    question: str,
    chunks: Sequence[RetrievedChunk],
    history: Sequence[HistoryMessage] = (),
    rolling_summary: str = "",
    max_input_tokens: int = 2000,
    chunk_budget_cap: int = 950,
    max_chunk_reallocation_tokens: int = 300,
    history_budget_cap: int = 450,
    summary_budget_cap: int = 250,
    model_name: str = "gpt-4o-mini",
    system_prompt: str | None = None,
    rag_template: str | None = None,
) -> AssembledContext:
    """Assemble and strictly enforce ``total_input_tokens <= max_input_tokens``.

    Priority:
      1. System prompt + RAG wrapper
      2. Current user query
      3. Retrieved document chunks (with filename & page metadata preserved)
      4. Recent conversation history (newest complete messages first)
      5. Rolling conversation summary
    """
    sys_text = (system_prompt or load_prompt("system_rag")).strip()
    qa_template = (rag_template or load_prompt("rag_qa")).strip()
    clean_question = question.strip()
    if not clean_question:
        raise BadRequestError("Question cannot be empty.")

    # Priority 1 & 2: Verify base system + query payload fits inside hard cap.
    base_messages = _build_messages(
        system_prompt=sys_text,
        rag_template=qa_template,
        question=clean_question,
        summary_text="",
        chunk_blocks=[],
        history=[],
    )
    base_tokens = count_chat_messages_tokens(base_messages, model_name=model_name)
    if base_tokens > max_input_tokens:
        raise BadRequestError(
            f"Question and system instructions ({base_tokens} tokens) exceed the "
            f"maximum input budget of {max_input_tokens} tokens."
        )

    truncated = False
    remaining = max_input_tokens - base_tokens

    # Priority 3: Relevant retrieved document chunks (reallocate unused headroom up to cap).
    sorted_chunks = sorted(chunks, key=lambda c: c.score, reverse=True)
    effective_chunk_cap = min(
        remaining,
        chunk_budget_cap + (max_chunk_reallocation_tokens if not history and not rolling_summary else 0),
    )
    chosen_chunks: list[RetrievedChunk] = []
    chunk_blocks: list[str] = []
    used_chunk_tokens = 0

    for chunk in sorted_chunks:
        header = format_chunk_header(chunk)
        full_block = f"{header}\n{chunk.content.strip()}"
        block_tokens = count_text_tokens(full_block + "\n\n", model_name=model_name)
        if used_chunk_tokens + block_tokens <= effective_chunk_cap:
            chosen_chunks.append(chunk)
            chunk_blocks.append(full_block)
            used_chunk_tokens += block_tokens
            continue

        # Try sentence-safe trim of boundary chunk while ALWAYS keeping its metadata header.
        avail = effective_chunk_cap - used_chunk_tokens
        header_tokens = count_text_tokens(header + "\n\n\n", model_name=model_name)
        body_avail = avail - header_tokens - 2
        if body_avail >= 20:
            trimmed_body = _truncate_sentence_safe(
                chunk.content,
                max_tokens=body_avail,
                model_name=model_name,
            )
            if trimmed_body:
                trimmed_block = f"{header}\n{trimmed_body}"
                if (
                    used_chunk_tokens
                    + count_text_tokens(trimmed_block + "\n\n", model_name=model_name)
                    <= effective_chunk_cap
                ):
                    chosen_chunks.append(chunk)
                    chunk_blocks.append(trimmed_block)
                    used_chunk_tokens += count_text_tokens(
                        trimmed_block + "\n\n", model_name=model_name
                    )
                    truncated = True
                    break
        truncated = True
        break

    # Priority 4: Recent conversation history (newest messages kept first).
    current_tokens = count_chat_messages_tokens(
        _build_messages(
            system_prompt=sys_text,
            rag_template=qa_template,
            question=clean_question,
            summary_text="",
            chunk_blocks=chunk_blocks,
            history=[],
        ),
        model_name=model_name,
    )
    history_allowance = min(history_budget_cap, max(0, max_input_tokens - current_tokens))
    # Allow reallocating spare budget if chunks used less than chunk_budget_cap.
    history_allowance = max(history_allowance, max(0, max_input_tokens - current_tokens))

    selected_history: list[HistoryMessage] = []
    if history_allowance > 0 and history:
        used_hist = 0
        for turn in reversed(history):
            msg_cost = count_text_tokens(turn.content, model_name=model_name) + 4
            if used_hist + msg_cost <= history_allowance:
                selected_history.append(turn)
                used_hist += msg_cost
            else:
                truncated = True
                break
        selected_history.reverse()

    # Priority 5: Rolling conversation summary (lowest priority; sentence-safe trim).
    current_tokens = count_chat_messages_tokens(
        _build_messages(
            system_prompt=sys_text,
            rag_template=qa_template,
            question=clean_question,
            summary_text="",
            chunk_blocks=chunk_blocks,
            history=selected_history,
        ),
        model_name=model_name,
    )
    summary_text = ""
    if rolling_summary.strip() and summary_budget_cap > 0:
        summary_allowance = min(
            summary_budget_cap,
            max(0, max_input_tokens - current_tokens - 6),
        )
        if summary_allowance >= 15:
            summary_text = _truncate_sentence_safe(
                rolling_summary,
                max_tokens=summary_allowance,
                model_name=model_name,
            )
            if summary_text != rolling_summary.strip():
                truncated = True
        else:
            truncated = True

    # Final hard verification loop (handles any edge-case boundary token merges).
    messages = _build_messages(
        system_prompt=sys_text,
        rag_template=qa_template,
        question=clean_question,
        summary_text=summary_text,
        chunk_blocks=chunk_blocks,
        history=selected_history,
    )
    total_tokens = count_chat_messages_tokens(messages, model_name=model_name)

    while total_tokens > max_input_tokens:
        truncated = True
        if summary_text:
            summary_text = ""
        elif selected_history:
            selected_history.pop(0)  # drop oldest history turn first
        elif chunk_blocks:
            chunk_blocks.pop()  # drop lowest-ranked chunk last
            chosen_chunks.pop()
        else:
            raise BadRequestError(
                f"Unable to fit query within {max_input_tokens}-token input limit."
            )
        messages = _build_messages(
            system_prompt=sys_text,
            rag_template=qa_template,
            question=clean_question,
            summary_text=summary_text,
            chunk_blocks=chunk_blocks,
            history=selected_history,
        )
        total_tokens = count_chat_messages_tokens(messages, model_name=model_name)

    return AssembledContext(
        messages=messages,
        included_chunks=chosen_chunks,
        included_history_count=len(selected_history),
        included_summary=bool(summary_text),
        total_input_tokens=total_tokens,
        max_input_tokens=max_input_tokens,
        truncated=truncated,
        breakdown={
            "base_system_and_query": base_tokens,
            "chunks_tokens": count_text_tokens(
                "\n\n".join(chunk_blocks), model_name=model_name
            ),
            "history_tokens": sum(
                count_text_tokens(t.content, model_name=model_name) + 3
                for t in selected_history
            ),
            "summary_tokens": count_text_tokens(summary_text, model_name=model_name),
            "total_input_tokens": total_tokens,
        },
    )
