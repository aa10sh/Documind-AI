"""Data-access repository for threads, execution locks, doc filters, messages, and summaries."""

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session, joinedload

from backend.documind.core.constants import MessageStatus
from backend.documind.db.base import utc_now
from backend.documind.db.models.message import Message
from backend.documind.db.models.thread import ChatThread, ThreadDocumentFilter
from backend.documind.db.models.thread_summary import ThreadSummary


class ConversationRepository:
    """Combines thread, lock, filter, message, and summary persistence scoped by user_id.

    Never calls ``commit()`` or ``rollback()`` — callers own transaction boundaries.
    """

    def __init__(self, db: Session) -> None:
        self.db = db

    # ------------------------------------------------------------------
    # Threads (max 3 slots per user enforced at DB + service layer)
    # ------------------------------------------------------------------
    def list_threads(self, user_id: uuid.UUID) -> list[ChatThread]:
        stmt = (
            select(ChatThread)
            .options(joinedload(ChatThread.document_filters))
            .where(ChatThread.user_id == user_id)
            .order_by(ChatThread.slot_number.asc())
        )
        return list(self.db.execute(stmt).unique().scalars().all())

    def get_thread(
        self,
        thread_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> ChatThread | None:
        stmt = (
            select(ChatThread)
            .options(joinedload(ChatThread.document_filters))
            .where(ChatThread.id == thread_id, ChatThread.user_id == user_id)
        )
        return self.db.execute(stmt).unique().scalar_one_or_none()

    def get_occupied_slots(self, user_id: uuid.UUID) -> set[int]:
        stmt = select(ChatThread.slot_number).where(ChatThread.user_id == user_id)
        return set(self.db.execute(stmt).scalars().all())

    def create_thread(
        self,
        *,
        user_id: uuid.UUID,
        slot_number: int,
        title: str,
        language_mode: str = "auto",
    ) -> ChatThread:
        thread = ChatThread(
            user_id=user_id,
            slot_number=slot_number,
            title=title.strip() or f"Chat {slot_number}",
            language_mode=language_mode,
        )
        self.db.add(thread)
        self.db.flush()
        return thread

    def update_thread(
        self,
        thread: ChatThread,
        *,
        title: str | None = None,
        language_mode: str | None = None,
    ) -> ChatThread:
        if title is not None:
            thread.title = title.strip()
        if language_mode is not None:
            thread.language_mode = language_mode
        thread.updated_at = utc_now()
        self.db.flush()
        return thread

    def delete_thread(self, thread: ChatThread) -> None:
        self.db.delete(thread)
        self.db.flush()

    # ------------------------------------------------------------------
    # DB-backed per-thread execution serialization (cross-process safe)
    # ------------------------------------------------------------------
    def try_acquire_thread_lock(
        self,
        *,
        thread_id: uuid.UUID,
        user_id: uuid.UUID,
        request_id: str,
        stale_cutoff: datetime,
        now: datetime | None = None,
    ) -> bool:
        """Atomically claim exclusive execution on a thread (reclaims stale locks)."""
        ts = now or utc_now()
        stmt = (
            update(ChatThread)
            .where(
                ChatThread.id == thread_id,
                ChatThread.user_id == user_id,
                or_(
                    ChatThread.active_request_id.is_(None),
                    ChatThread.active_started_at.is_(None),
                    ChatThread.active_started_at < stale_cutoff,
                ),
            )
            .values(active_request_id=request_id, active_started_at=ts, updated_at=ts)
        )
        result = self.db.execute(stmt)
        self.db.flush()
        return (result.rowcount or 0) == 1

    def release_thread_lock(
        self,
        *,
        thread_id: uuid.UUID,
        user_id: uuid.UUID,
        request_id: str | None = None,
    ) -> int:
        conditions = [
            ChatThread.id == thread_id,
            ChatThread.user_id == user_id,
        ]
        if request_id is not None:
            conditions.append(ChatThread.active_request_id == request_id)
        stmt = (
            update(ChatThread)
            .where(*conditions)
            .values(active_request_id=None, active_started_at=None)
        )
        result = self.db.execute(stmt)
        self.db.flush()
        return result.rowcount or 0

    # ------------------------------------------------------------------
    # Optional thread-level document filters
    # ------------------------------------------------------------------
    def get_thread_document_ids(
        self,
        thread_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> list[uuid.UUID]:
        stmt = (
            select(ThreadDocumentFilter.document_id)
            .join(ChatThread, ChatThread.id == ThreadDocumentFilter.thread_id)
            .where(
                ThreadDocumentFilter.thread_id == thread_id,
                ChatThread.user_id == user_id,
            )
        )
        return list(self.db.execute(stmt).scalars().all())

    def replace_thread_document_filters(
        self,
        thread_id: uuid.UUID,
        document_ids: Sequence[uuid.UUID],
    ) -> None:
        self.db.execute(
            delete(ThreadDocumentFilter).where(
                ThreadDocumentFilter.thread_id == thread_id
            )
        )
        seen: set[uuid.UUID] = set()
        for doc_id in document_ids:
            if doc_id not in seen:
                seen.add(doc_id)
                self.db.add(
                    ThreadDocumentFilter(thread_id=thread_id, document_id=doc_id)
                )
        self.db.flush()

    # ------------------------------------------------------------------
    # Canonical Messages (with status + idempotency key support)
    # ------------------------------------------------------------------
    def add_message(
        self,
        *,
        thread_id: uuid.UUID,
        user_id: uuid.UUID,
        role: str,
        content: str,
        content_en: str,
        input_type: str = "text",
        original_language: str = "en",
        status: str = MessageStatus.COMPLETED.value,
        client_request_id: str | None = None,
        citations: list[dict[str, Any]] | None = None,
        token_count: int = 0,
        metadata: dict[str, Any] | None = None,
    ) -> Message:
        msg = Message(
            thread_id=thread_id,
            user_id=user_id,
            role=role,
            status=status,
            client_request_id=client_request_id,
            input_type=input_type,
            original_language=original_language,
            content=content,
            content_en=content_en,
            citations=list(citations or []),
            token_count=token_count,
            message_metadata=dict(metadata or {}),
        )
        self.db.add(msg)
        self.db.flush()
        return msg

    def get_message_by_request_id(
        self,
        *,
        thread_id: uuid.UUID,
        user_id: uuid.UUID,
        role: str,
        client_request_id: str,
    ) -> Message | None:
        stmt = select(Message).where(
            Message.thread_id == thread_id,
            Message.user_id == user_id,
            Message.role == role,
            Message.client_request_id == client_request_id,
        )
        return self.db.execute(stmt).scalar_one_or_none()

    def update_message_status(
        self,
        msg: Message,
        *,
        status: str,
        content_en: str | None = None,
        original_language: str | None = None,
        metadata_updates: dict[str, Any] | None = None,
    ) -> Message:
        msg.status = status
        if content_en is not None:
            msg.content_en = content_en
        if original_language is not None:
            msg.original_language = original_language
        if metadata_updates:
            merged = dict(msg.message_metadata or {})
            merged.update(metadata_updates)
            msg.message_metadata = merged
        self.db.flush()
        return msg

    def list_messages(
        self,
        thread_id: uuid.UUID,
        user_id: uuid.UUID,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> list[Message]:
        stmt = (
            select(Message)
            .where(Message.thread_id == thread_id, Message.user_id == user_id)
            .order_by(Message.created_at.asc(), Message.id.asc())
            .offset(offset)
            .limit(limit)
        )
        return list(self.db.execute(stmt).scalars().all())

    def list_completed_messages(
        self,
        thread_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> list[Message]:
        stmt = (
            select(Message)
            .where(
                Message.thread_id == thread_id,
                Message.user_id == user_id,
                Message.status == MessageStatus.COMPLETED.value,
            )
            .order_by(Message.created_at.asc(), Message.id.asc())
        )
        return list(self.db.execute(stmt).scalars().all())

    def get_recent_messages(
        self,
        thread_id: uuid.UUID,
        user_id: uuid.UUID,
        *,
        limit: int = 20,
        completed_only: bool = True,
    ) -> list[Message]:
        """Return newest messages ordered chronologically (oldest -> newest)."""
        conditions = [Message.thread_id == thread_id, Message.user_id == user_id]
        if completed_only:
            conditions.append(Message.status == MessageStatus.COMPLETED.value)
        stmt = (
            select(Message)
            .where(*conditions)
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(limit)
        )
        rows = list(self.db.execute(stmt).scalars().all())
        rows.reverse()
        return rows

    def clear_thread_history(
        self,
        thread_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> int:
        """Delete messages and rolling summary for a thread reset (keeps thread row)."""
        self.db.execute(
            delete(ThreadSummary).where(ThreadSummary.thread_id == thread_id)
        )
        result = self.db.execute(
            delete(Message).where(
                Message.thread_id == thread_id,
                Message.user_id == user_id,
            )
        )
        self.db.flush()
        return result.rowcount or 0

    def mark_document_deleted_in_citations(
        self,
        user_id: uuid.UUID,
        document_id: uuid.UUID,
    ) -> int:
        """Flag deleted document references inside retained historical messages.

        Preserves conversation history per explicit retention policy instead of
        silently deleting messages when a referenced document is removed.
        """
        target_id = str(document_id)
        stmt = select(Message).where(Message.user_id == user_id)
        updated_count = 0
        for msg in self.db.execute(stmt).scalars().all():
            if not msg.citations:
                continue
            changed = False
            updated_citations: list[dict[str, Any]] = []
            for cite in msg.citations:
                if str(cite.get("document_id")) == target_id and not cite.get(
                    "document_deleted"
                ):
                    new_cite = dict(cite)
                    new_cite["document_deleted"] = True
                    updated_citations.append(new_cite)
                    changed = True
                else:
                    updated_citations.append(cite)
            if changed:
                msg.citations = updated_citations
                updated_count += 1
        if updated_count:
            self.db.flush()
        return updated_count

    # ------------------------------------------------------------------
    # Rolling Thread Summary
    # ------------------------------------------------------------------
    def get_summary(
        self,
        thread_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> ThreadSummary | None:
        stmt = (
            select(ThreadSummary)
            .join(ChatThread, ChatThread.id == ThreadSummary.thread_id)
            .where(
                ThreadSummary.thread_id == thread_id,
                ChatThread.user_id == user_id,
            )
        )
        return self.db.execute(stmt).scalar_one_or_none()

    def upsert_summary(
        self,
        *,
        thread_id: uuid.UUID,
        summary_text: str,
        last_summarized_message_id: uuid.UUID | None,
        token_count: int,
    ) -> ThreadSummary:
        existing = self.db.get(ThreadSummary, thread_id)
        if existing is None:
            existing = ThreadSummary(
                thread_id=thread_id,
                summary_text=summary_text,
                last_summarized_message_id=last_summarized_message_id,
                token_count=token_count,
                updated_at=utc_now(),
            )
            self.db.add(existing)
        else:
            existing.summary_text = summary_text
            existing.last_summarized_message_id = last_summarized_message_id
            existing.token_count = token_count
            existing.updated_at = utc_now()
        self.db.flush()
        return existing
