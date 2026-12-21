"""Thread management service enforcing max 3 persistent slots per user."""

import uuid

from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from backend.documind.core.config import Settings
from backend.documind.core.constants import MAX_THREAD_SLOT, MIN_THREAD_SLOT
from backend.documind.core.exceptions import (
    BadRequestError,
    ConflictError,
    NotFoundError,
    QuotaExceededError,
)
from backend.documind.core.logging import logger
from backend.documind.db.checkpointer import (
    delete_thread_checkpoints,
    open_checkpointer,
)
from backend.documind.db.models.thread import ChatThread
from backend.documind.db.repositories.conversation_repo import ConversationRepository
from backend.documind.db.repositories.document_repo import DocumentRepository


class ThreadService:
    """Owns 3-thread lifecycle, doc filters, reset, deletion, and checkpoint purge."""

    def __init__(self, db: Session, settings: Settings) -> None:
        self.db = db
        self.settings = settings
        self.conv_repo = ConversationRepository(db)
        self.doc_repo = DocumentRepository(db)

    def list_threads(self, user_id: uuid.UUID) -> list[ChatThread]:
        return self.conv_repo.list_threads(user_id)

    def get_thread(self, thread_id: uuid.UUID, user_id: uuid.UUID) -> ChatThread:
        thread = self.conv_repo.get_thread(thread_id, user_id)
        if thread is None:
            raise NotFoundError("Thread was not found.")
        return thread

    def create_thread(
        self,
        *,
        user_id: uuid.UUID,
        title: str = "New Chat",
        language_mode: str = "auto",
    ) -> ChatThread:
        """Create a thread in the lowest open slot (1..3), safe against races."""
        max_slots = min(self.settings.max_threads_per_user, MAX_THREAD_SLOT)
        for _attempt in range(max_slots):
            occupied = self.conv_repo.get_occupied_slots(user_id)
            available = [
                slot
                for slot in range(MIN_THREAD_SLOT, max_slots + 1)
                if slot not in occupied
            ]
            if not available:
                raise QuotaExceededError(
                    f"Maximum limit of {max_slots} persistent chat threads reached.",
                    details={"max_threads": max_slots},
                )
            slot_number = available[0]
            try:
                thread = self.conv_repo.create_thread(
                    user_id=user_id,
                    slot_number=slot_number,
                    title=title,
                    language_mode=language_mode,
                )
                self.db.commit()
                return self.get_thread(thread.id, user_id)
            except IntegrityError:
                # Another concurrent request claimed the same slot — retry cleanly.
                self.db.rollback()
                continue

        raise ConflictError("Could not allocate a thread slot due to concurrent requests.")

    def update_thread(
        self,
        *,
        thread_id: uuid.UUID,
        user_id: uuid.UUID,
        title: str | None = None,
        language_mode: str | None = None,
    ) -> ChatThread:
        thread = self.get_thread(thread_id, user_id)
        try:
            self.conv_repo.update_thread(
                thread,
                title=title,
                language_mode=language_mode,
            )
            self.db.commit()
            return self.get_thread(thread_id, user_id)
        except Exception:
            self.db.rollback()
            raise

    def set_document_filters(
        self,
        *,
        thread_id: uuid.UUID,
        user_id: uuid.UUID,
        document_ids: list[uuid.UUID],
    ) -> ChatThread:
        """Restrict thread retrieval to user-owned documents (empty list = all shared docs)."""
        self.get_thread(thread_id, user_id)
        if document_ids:
            owned_ids = set(self.doc_repo.get_existing_document_ids(user_id, document_ids))
            missing = [str(d) for d in document_ids if d not in owned_ids]
            if missing:
                raise BadRequestError(
                    "One or more selected documents were not found in your workspace.",
                    details={"missing_document_ids": missing},
                )

        try:
            self.conv_repo.replace_thread_document_filters(thread_id, document_ids)
            self.db.commit()
            return self.get_thread(thread_id, user_id)
        except Exception:
            self.db.rollback()
            raise

    def _purge_checkpoints_safely(self, thread_id: uuid.UUID) -> bool:
        try:
            with open_checkpointer(self.settings, run_setup=True) as checkpointer:
                delete_thread_checkpoints(checkpointer, str(thread_id))
            return True
        except (SQLAlchemyError, OSError, RuntimeError):
            logger.exception(f"Checkpoint cleanup failed for thread_id={thread_id}")
            return False

    def reset_thread(
        self,
        *,
        thread_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> tuple[int, bool]:
        """Clear messages, rolling summary, and LangGraph checkpoints (keeps thread slot)."""
        self.get_thread(thread_id, user_id)
        try:
            deleted = self.conv_repo.clear_thread_history(thread_id, user_id)
            self.conv_repo.release_thread_lock(thread_id=thread_id, user_id=user_id)
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

        checkpoints_cleared = self._purge_checkpoints_safely(thread_id)
        return deleted, checkpoints_cleared

    def delete_thread(
        self,
        *,
        thread_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> bool:
        """Delete thread row (cascading messages/summary/filters) and purge checkpoints."""
        thread = self.get_thread(thread_id, user_id)
        try:
            self.conv_repo.delete_thread(thread)
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

        return self._purge_checkpoints_safely(thread_id)
