"""Persistent LangGraph chat service supporting both SSE streaming and REST JSON.

Consistency & recovery contract (never assumes DB + checkpointer writes are atomic):
1. Acquire cross-process DB thread lock (reclaims stale locks after timeout).
2. Enforce idempotency via ``(thread_id, role, client_request_id)``:
   - Existing completed pair -> return cached turn without re-running LangGraph.
   - Existing interrupted/failed user message -> reuse row safely on retry.
3. Persist user message (``status='in_progress'``) BEFORE invoking LangGraph.
4. Stream/execute deterministic LangGraph workflow with checkpointer.
5. Commit assistant message (``status='completed'``) + mark user message completed
   + release thread lock in one DB transaction.
6. Emit SSE ``completed`` ONLY after DB commit succeeds.
7. On disconnect or error: mark user message ``interrupted``/``failed``, release lock,
   and never emit ``completed``.
8. Rolling summary runs post-commit at controlled intervals and never fails a turn.
"""

import json
import uuid
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from backend.documind.ai.graphs.chat_graph import build_chat_graph
from backend.documind.ai.graphs.chat_nodes import ChatGraphDeps
from backend.documind.ai.memory.context_budget import HistoryMessage
from backend.documind.ai.memory.summarizer import ConversationSummarizer
from backend.documind.ai.memory.token_counter import count_text_tokens
from backend.documind.ai.providers.embedding_provider import EmbeddingProvider
from backend.documind.ai.providers.llm_provider import LLMProvider
from backend.documind.ai.rag.query_rewriter import QueryRewriter
from backend.documind.ai.rag.retriever import RAGRetriever
from backend.documind.ai.rag.translator import Translator
from backend.documind.core.config import Settings
from backend.documind.core.constants import MessageRole, MessageStatus
from backend.documind.core.exceptions import (
    ConflictError,
    DocuMindError,
    NotFoundError,
)
from backend.documind.core.logging import logger, thread_id_ctx
from backend.documind.db.base import utc_now
from backend.documind.db.checkpointer import open_checkpointer
from backend.documind.db.models.message import Message
from backend.documind.db.repositories.conversation_repo import ConversationRepository
from backend.documind.db.repositories.vector_base import create_vector_repository
from backend.documind.schemas.message import ChatTurnResponse, MessageResponse


def format_sse_event(event_type: str, data: dict[str, Any]) -> str:
    """Format one Server-Sent Event frame with JSON payload."""
    return f"event: {event_type}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


class ChatService:
    """Orchestrates persistent 3-thread RAG chat with SSE streaming and idempotency."""

    def __init__(
        self,
        *,
        db: Session,
        settings: Settings,
        llm: LLMProvider,
        embedding_provider: EmbeddingProvider,
    ) -> None:
        self.db = db
        self.settings = settings
        self.llm = llm
        self.embedding_provider = embedding_provider
        self.conv_repo = ConversationRepository(db)
        self.vector_repo = create_vector_repository(db)

    def list_messages(
        self,
        *,
        thread_id: uuid.UUID,
        user_id: uuid.UUID,
        limit: int = 100,
        offset: int = 0,
    ) -> list[Message]:
        thread = self.conv_repo.get_thread(thread_id, user_id)
        if thread is None:
            raise NotFoundError("Thread was not found.")
        return self.conv_repo.list_messages(thread_id, user_id, limit=limit, offset=offset)

    def _load_context_for_graph(
        self,
        user_id: uuid.UUID,
        thread_id: uuid.UUID,
    ) -> tuple[list[dict[str, str]], str, list[uuid.UUID] | None]:
        recent = self.conv_repo.get_recent_messages(
            thread_id,
            user_id,
            limit=max(10, self.settings.summary_keep_recent_messages * 2),
            completed_only=True,
        )
        history = [
            {"role": msg.role, "content": msg.content_en}
            for msg in recent
            if msg.role in {MessageRole.USER.value, MessageRole.ASSISTANT.value}
        ]
        summary_row = self.conv_repo.get_summary(thread_id, user_id)
        summary_text = summary_row.summary_text if summary_row else ""

        filter_ids = self.conv_repo.get_thread_document_ids(thread_id, user_id)
        # Empty filter list means search ALL ready documents in user's shared workspace.
        doc_filter: list[uuid.UUID] | None = filter_ids if filter_ids else None
        return history, summary_text, doc_filter

    def _build_graph_deps(self) -> ChatGraphDeps:
        retriever = RAGRetriever(
            embedding_provider=self.embedding_provider,
            vector_repo=self.vector_repo,
            top_k=self.settings.top_k_results,
            min_similarity_score=self.settings.min_similarity_score,
        )
        translator = Translator(self.llm, max_output_tokens=self.settings.max_output_tokens)
        rewriter = QueryRewriter(self.llm)
        return ChatGraphDeps(
            settings=self.settings,
            llm=self.llm,
            retriever=retriever,
            translator=translator,
            rewriter=rewriter,
            load_context_fn=self._load_context_for_graph,
        )

    def _prepare_turn(
        self,
        *,
        thread_id: uuid.UUID,
        user_id: uuid.UUID,
        question: str,
        input_type: str,
        language_mode: str | None,
        client_request_id: str | None,
    ) -> tuple[str, str, Message, ChatTurnResponse | None]:
        """Validate ownership, check idempotency, acquire lock, and persist user message."""
        thread = self.conv_repo.get_thread(thread_id, user_id)
        if thread is None:
            raise NotFoundError("Thread was not found.")

        req_id = client_request_id or uuid.uuid4().hex
        effective_lang = language_mode or thread.language_mode

        # 1. Idempotency check: return existing completed turn immediately if retried.
        existing_user = self.conv_repo.get_message_by_request_id(
            thread_id=thread_id,
            user_id=user_id,
            role=MessageRole.USER.value,
            client_request_id=req_id,
        )
        existing_assistant = self.conv_repo.get_message_by_request_id(
            thread_id=thread_id,
            user_id=user_id,
            role=MessageRole.ASSISTANT.value,
            client_request_id=req_id,
        )
        if (
            existing_user is not None
            and existing_assistant is not None
            and existing_assistant.status == MessageStatus.COMPLETED.value
        ):
            cached = ChatTurnResponse(
                request_id=req_id,
                user_message=MessageResponse.model_validate(existing_user),
                assistant_message=MessageResponse.model_validate(existing_assistant),
                citations=existing_assistant.citations,
                detected_language=existing_assistant.original_language,
                total_input_tokens=int(
                    (existing_assistant.message_metadata or {}).get(
                        "total_input_tokens", 0
                    )
                ),
                reused_cached_response=True,
            )
            return req_id, effective_lang, existing_user, cached

        # 2. Acquire per-thread DB execution lock (blocks concurrent runs on same thread).
        stale_cutoff = utc_now() - timedelta(
            seconds=self.settings.thread_execution_lock_timeout_seconds
        )
        acquired = self.conv_repo.try_acquire_thread_lock(
            thread_id=thread_id,
            user_id=user_id,
            request_id=req_id,
            stale_cutoff=stale_cutoff,
        )
        if not acquired:
            self.db.rollback()
            raise ConflictError(
                "This thread is already generating a response. Please wait a moment.",
                error_code="thread_busy",
            )

        # 3. Persist or reuse user message BEFORE invoking LangGraph.
        try:
            if existing_user is None:
                user_msg = self.conv_repo.add_message(
                    thread_id=thread_id,
                    user_id=user_id,
                    role=MessageRole.USER.value,
                    status=MessageStatus.IN_PROGRESS.value,
                    client_request_id=req_id,
                    input_type=input_type,
                    original_language="en",
                    content=question.strip(),
                    content_en=question.strip(),
                    token_count=count_text_tokens(
                        question.strip(), model_name=self.settings.openai_chat_model
                    ),
                )
            else:
                user_msg = self.conv_repo.update_message_status(
                    existing_user,
                    status=MessageStatus.IN_PROGRESS.value,
                )
            self.db.commit()
        except Exception:
            self.db.rollback()
            self._safe_release_lock(thread_id, user_id, req_id)
            raise

        return req_id, effective_lang, user_msg, None

    def _safe_release_lock(
        self,
        thread_id: uuid.UUID,
        user_id: uuid.UUID,
        req_id: str,
    ) -> None:
        try:
            self.conv_repo.release_thread_lock(
                thread_id=thread_id,
                user_id=user_id,
                request_id=req_id,
            )
            self.db.commit()
        except SQLAlchemyError:
            self.db.rollback()
            logger.exception(f"Failed releasing thread lock for thread_id={thread_id}")

    def _mark_turn_terminal_failure(
        self,
        *,
        thread_id: uuid.UUID,
        user_id: uuid.UUID,
        user_msg_id: uuid.UUID,
        req_id: str,
        status_value: MessageStatus,
        reason: str,
    ) -> None:
        try:
            user_msg = self.db.get(Message, user_msg_id)
            if user_msg is not None and user_msg.status == MessageStatus.IN_PROGRESS.value:
                self.conv_repo.update_message_status(
                    user_msg,
                    status=status_value.value,
                    metadata_updates={"error": reason},
                )
            self.conv_repo.release_thread_lock(
                thread_id=thread_id,
                user_id=user_id,
                request_id=req_id,
            )
            self.db.commit()
        except SQLAlchemyError:
            self.db.rollback()
            logger.exception(
                f"Failed marking message {status_value.value} for req_id={req_id}"
            )

    def _commit_completed_turn(
        self,
        *,
        thread_id: uuid.UUID,
        user_id: uuid.UUID,
        user_msg_id: uuid.UUID,
        req_id: str,
        input_type: str,
        final_state: dict[str, Any],
    ) -> tuple[Message, Message]:
        detected_lang = final_state.get("detected_language", "en")
        english_query = final_state.get("english_query", "")
        final_answer = final_state.get("final_answer", "")
        english_answer = final_state.get("english_answer", final_answer)
        citations = list(final_state.get("citations") or [])
        metadata = {
            "total_input_tokens": int(final_state.get("total_input_tokens", 0)),
            "context_truncated": bool(final_state.get("context_truncated", False)),
            "insufficient_evidence": bool(final_state.get("insufficient_evidence", False)),
            "query_rewritten": bool(final_state.get("query_rewritten", False)),
            "budget_breakdown": dict(final_state.get("budget_breakdown") or {}),
        }

        try:
            user_msg = self.db.get(Message, user_msg_id)
            if user_msg is None:
                raise NotFoundError("User message record missing during turn commit.")
            self.conv_repo.update_message_status(
                user_msg,
                status=MessageStatus.COMPLETED.value,
                content_en=english_query or user_msg.content_en,
                original_language=detected_lang,
            )

            existing_assistant = self.conv_repo.get_message_by_request_id(
                thread_id=thread_id,
                user_id=user_id,
                role=MessageRole.ASSISTANT.value,
                client_request_id=req_id,
            )
            if existing_assistant is None:
                assistant_msg = self.conv_repo.add_message(
                    thread_id=thread_id,
                    user_id=user_id,
                    role=MessageRole.ASSISTANT.value,
                    status=MessageStatus.COMPLETED.value,
                    client_request_id=req_id,
                    input_type=input_type,
                    original_language=detected_lang,
                    content=final_answer,
                    content_en=english_answer,
                    citations=citations,
                    token_count=count_text_tokens(
                        final_answer, model_name=self.settings.openai_chat_model
                    ),
                    metadata=metadata,
                )
            else:
                assistant_msg = existing_assistant

            self.conv_repo.release_thread_lock(
                thread_id=thread_id,
                user_id=user_id,
                request_id=req_id,
            )
            self.db.commit()
            return user_msg, assistant_msg
        except Exception:
            self.db.rollback()
            raise

    def _maybe_update_rolling_summary(
        self,
        *,
        thread_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> None:
        """Update rolling summary only when enough new messages have accumulated."""
        try:
            completed = self.conv_repo.list_completed_messages(thread_id, user_id)
            keep_recent = self.settings.summary_keep_recent_messages
            if len(completed) <= keep_recent:
                return

            older = completed[:-keep_recent]
            summary_row = self.conv_repo.get_summary(thread_id, user_id)
            if summary_row and summary_row.last_summarized_message_id:
                ids = [m.id for m in older]
                if summary_row.last_summarized_message_id in ids:
                    idx = ids.index(summary_row.last_summarized_message_id)
                    new_to_fold = older[idx + 1 :]
                else:
                    new_to_fold = older
            else:
                new_to_fold = older

            if len(new_to_fold) < self.settings.summary_trigger_min_new_messages:
                return

            summarizer = ConversationSummarizer(
                self.llm,
                max_output_tokens=min(250, self.settings.max_output_tokens),
            )
            turns = [
                HistoryMessage(role=m.role, content=m.content_en) for m in new_to_fold
            ]
            updated_text, token_count = summarizer.update_summary(
                existing_summary=summary_row.summary_text if summary_row else "",
                messages_to_fold=turns,
                model_name=self.settings.openai_chat_model,
            )
            self.conv_repo.upsert_summary(
                thread_id=thread_id,
                summary_text=updated_text,
                last_summarized_message_id=new_to_fold[-1].id,
                token_count=token_count,
            )
            self.db.commit()
        except (SQLAlchemyError, DocuMindError, RuntimeError):
            self.db.rollback()
            logger.warning(f"Rolling summary update skipped for thread_id={thread_id}")

    # ------------------------------------------------------------------
    # Non-streaming REST fallback
    # ------------------------------------------------------------------
    def run_turn(
        self,
        *,
        thread_id: uuid.UUID,
        user_id: uuid.UUID,
        question: str,
        input_type: str = "text",
        language_mode: str | None = None,
        client_request_id: str | None = None,
    ) -> ChatTurnResponse:
        token_ctx = thread_id_ctx.set(str(thread_id))
        try:
            req_id, effective_lang, user_msg, cached = self._prepare_turn(
                thread_id=thread_id,
                user_id=user_id,
                question=question,
                input_type=input_type,
                language_mode=language_mode,
                client_request_id=client_request_id,
            )
            if cached is not None:
                return cached

            try:
                initial_state = {
                    "request_id": req_id,
                    "user_id": str(user_id),
                    "thread_id": str(thread_id),
                    "input_type": input_type,
                    "requested_language": effective_lang,
                    "raw_query": question,
                }
                config = {"configurable": {"thread_id": str(thread_id)}}
                with open_checkpointer(self.settings, run_setup=True) as checkpointer:
                    graph = build_chat_graph(
                        self._build_graph_deps(),
                        checkpointer=checkpointer,
                    )
                    final_state = graph.invoke(initial_state, config=config)

                committed_user, assistant_msg = self._commit_completed_turn(
                    thread_id=thread_id,
                    user_id=user_id,
                    user_msg_id=user_msg.id,
                    req_id=req_id,
                    input_type=input_type,
                    final_state=final_state,
                )
            except Exception as exc:
                safe_msg = (
                    exc.message
                    if isinstance(exc, DocuMindError)
                    else "Unable to generate a response right now."
                )
                self._mark_turn_terminal_failure(
                    thread_id=thread_id,
                    user_id=user_id,
                    user_msg_id=user_msg.id,
                    req_id=req_id,
                    status_value=MessageStatus.FAILED,
                    reason=safe_msg,
                )
                raise

            self._maybe_update_rolling_summary(thread_id=thread_id, user_id=user_id)
            return ChatTurnResponse(
                request_id=req_id,
                user_message=MessageResponse.model_validate(committed_user),
                assistant_message=MessageResponse.model_validate(assistant_msg),
                citations=assistant_msg.citations,
                detected_language=assistant_msg.original_language,
                total_input_tokens=int(final_state.get("total_input_tokens", 0)),
                reused_cached_response=False,
            )
        finally:
            thread_id_ctx.reset(token_ctx)

    # ------------------------------------------------------------------
    # SSE Streaming turn (uses LangGraph stream_mode=['custom', 'values'])
    # ------------------------------------------------------------------
    def stream_turn(
        self,
        *,
        thread_id: uuid.UUID,
        user_id: uuid.UUID,
        question: str,
        input_type: str = "text",
        language_mode: str | None = None,
        client_request_id: str | None = None,
    ) -> Iterator[str]:
        """Yield formatted SSE events with guaranteed persistence ordering."""
        token_ctx = thread_id_ctx.set(str(thread_id))
        completed_successfully = False
        user_msg_id: uuid.UUID | None = None
        req_id = client_request_id or ""
        try:
            # Auth, ownership, idempotency, and thread lock run before streaming starts.
            req_id, effective_lang, user_msg, cached = self._prepare_turn(
                thread_id=thread_id,
                user_id=user_id,
                question=question,
                input_type=input_type,
                language_mode=language_mode,
                client_request_id=client_request_id,
            )
            user_msg_id = user_msg.id

            if cached is not None:
                completed_successfully = True
                yield format_sse_event(
                    "progress",
                    {
                        "stage": "request_received",
                        "message": "Returning previously completed response.",
                        "request_id": req_id,
                        "thread_id": str(thread_id),
                        "reused": True,
                    },
                )
                if cached.citations:
                    yield format_sse_event(
                        "citation",
                        {
                            "request_id": req_id,
                            "thread_id": str(thread_id),
                            "message_id": str(cached.assistant_message.id),
                            "citations": cached.citations,
                        },
                    )
                yield format_sse_event(
                    "completed",
                    {
                        "request_id": req_id,
                        "thread_id": str(thread_id),
                        "message_id": str(cached.assistant_message.id),
                        "answer": cached.assistant_message.content,
                        "detected_language": cached.detected_language,
                        "total_input_tokens": cached.total_input_tokens,
                        "citations": cached.citations,
                        "reused_cached_response": True,
                    },
                )
                return

            yield format_sse_event(
                "progress",
                {
                    "stage": "request_received",
                    "message": "Query accepted.",
                    "request_id": req_id,
                    "thread_id": str(thread_id),
                },
            )

            initial_state = {
                "request_id": req_id,
                "user_id": str(user_id),
                "thread_id": str(thread_id),
                "input_type": input_type,
                "requested_language": effective_lang,
                "raw_query": question,
            }
            config = {"configurable": {"thread_id": str(thread_id)}}
            final_state: dict[str, Any] = {}

            with open_checkpointer(self.settings, run_setup=True) as checkpointer:
                graph = build_chat_graph(
                    self._build_graph_deps(),
                    checkpointer=checkpointer,
                )
                for mode, payload in graph.stream(
                    initial_state,
                    config=config,
                    stream_mode=["custom", "values"],
                ):
                    if mode == "custom" and isinstance(payload, dict):
                        event_name = str(payload.get("event", "progress"))
                        event_data = dict(payload.get("data") or {})
                        yield format_sse_event(event_name, event_data)
                    elif mode == "values" and isinstance(payload, dict):
                        final_state = payload

            yield format_sse_event(
                "progress",
                {
                    "stage": "saving_response",
                    "message": "Saving response and conversation state...",
                    "request_id": req_id,
                    "thread_id": str(thread_id),
                },
            )

            _committed_user, assistant_msg = self._commit_completed_turn(
                thread_id=thread_id,
                user_id=user_id,
                user_msg_id=user_msg.id,
                req_id=req_id,
                input_type=input_type,
                final_state=final_state,
            )
            completed_successfully = True

            if assistant_msg.citations:
                yield format_sse_event(
                    "citation",
                    {
                        "request_id": req_id,
                        "thread_id": str(thread_id),
                        "message_id": str(assistant_msg.id),
                        "citations": assistant_msg.citations,
                    },
                )

            yield format_sse_event(
                "completed",
                {
                    "request_id": req_id,
                    "thread_id": str(thread_id),
                    "message_id": str(assistant_msg.id),
                    "answer": assistant_msg.content,
                    "detected_language": assistant_msg.original_language,
                    "total_input_tokens": int(final_state.get("total_input_tokens", 0)),
                    "citations": assistant_msg.citations,
                    "reused_cached_response": False,
                },
            )

            self._maybe_update_rolling_summary(thread_id=thread_id, user_id=user_id)

        except GeneratorExit:
            # Client disconnected mid-stream: mark turn interrupted cleanly.
            if user_msg_id is not None and not completed_successfully:
                self._mark_turn_terminal_failure(
                    thread_id=thread_id,
                    user_id=user_id,
                    user_msg_id=user_msg_id,
                    req_id=req_id,
                    status_value=MessageStatus.INTERRUPTED,
                    reason="Client disconnected before completion.",
                )
            raise
        except Exception as exc:  # noqa: BLE001 (SSE boundary must emit safe error frame)
            safe_msg = (
                exc.message
                if isinstance(exc, DocuMindError)
                else "Unable to generate a response right now."
            )
            error_code = exc.error_code if isinstance(exc, DocuMindError) else "internal_error"
            if user_msg_id is not None and not completed_successfully:
                self._mark_turn_terminal_failure(
                    thread_id=thread_id,
                    user_id=user_id,
                    user_msg_id=user_msg_id,
                    req_id=req_id,
                    status_value=MessageStatus.FAILED,
                    reason=safe_msg,
                )
            logger.error(f"Chat stream failed ({error_code}) for req_id={req_id}")
            yield format_sse_event(
                "error",
                {
                    "code": error_code,
                    "message": safe_msg,
                    "request_id": req_id,
                    "thread_id": str(thread_id),
                },
            )
        finally:
            thread_id_ctx.reset(token_ctx)
