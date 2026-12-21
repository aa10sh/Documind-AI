"""Data-access repository for users and opaque authentication sessions."""

import uuid
from datetime import datetime

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session, joinedload

from backend.documind.db.base import utc_now
from backend.documind.db.models.session import AuthSession
from backend.documind.db.models.user import User


class AuthRepository:
    """Handles persistence for users and hashed opaque sessions.

    Never calls ``commit()`` or ``rollback()`` — callers own transaction boundaries.
    """

    def __init__(self, db: Session) -> None:
        self.db = db

    @staticmethod
    def normalize_email(email: str) -> str:
        return email.strip().lower()

    # ------------------------------------------------------------------
    # Users
    # ------------------------------------------------------------------
    def get_user_by_id(self, user_id: uuid.UUID) -> User | None:
        stmt = select(User).where(User.id == user_id)
        return self.db.execute(stmt).scalar_one_or_none()

    def get_user_by_email(self, email: str) -> User | None:
        stmt = select(User).where(User.email == self.normalize_email(email))
        return self.db.execute(stmt).scalar_one_or_none()

    def create_user(
        self,
        *,
        email: str,
        password_hash: str,
        full_name: str = "",
        preferred_language: str = "auto",
    ) -> User:
        user = User(
            email=self.normalize_email(email),
            password_hash=password_hash,
            full_name=full_name.strip(),
            preferred_language=preferred_language,
        )
        self.db.add(user)
        self.db.flush()
        return user

    # ------------------------------------------------------------------
    # Sessions (opaque hashed tokens)
    # ------------------------------------------------------------------
    def create_session(
        self,
        *,
        user_id: uuid.UUID,
        token_hash: str,
        csrf_token_hash: str,
        expires_at: datetime,
        last_seen_at: datetime | None = None,
    ) -> AuthSession:
        ts = last_seen_at or utc_now()
        session_row = AuthSession(
            user_id=user_id,
            token_hash=token_hash,
            csrf_token_hash=csrf_token_hash,
            expires_at=expires_at,
            last_seen_at=ts,
        )
        self.db.add(session_row)
        self.db.flush()
        return session_row

    def get_active_session_by_hash(
        self,
        token_hash: str,
        *,
        now: datetime | None = None,
        idle_cutoff: datetime | None = None,
    ) -> AuthSession | None:
        current = now or utc_now()
        conditions = [
            AuthSession.token_hash == token_hash,
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > current,
        ]
        if idle_cutoff is not None:
            conditions.append(AuthSession.last_seen_at > idle_cutoff)
        stmt = (
            select(AuthSession)
            .options(joinedload(AuthSession.user))
            .where(*conditions)
        )
        return self.db.execute(stmt).scalar_one_or_none()

    def touch_session(
        self,
        session_row: AuthSession,
        *,
        now: datetime | None = None,
    ) -> AuthSession:
        session_row.last_seen_at = now or utc_now()
        self.db.flush()
        return session_row

    def update_csrf_token_hash(
        self,
        session_row: AuthSession,
        csrf_token_hash: str,
    ) -> AuthSession:
        session_row.csrf_token_hash = csrf_token_hash
        self.db.flush()
        return session_row

    def revoke_session(
        self,
        session_id: uuid.UUID,
        *,
        revoked_at: datetime | None = None,
    ) -> int:
        ts = revoked_at or utc_now()
        stmt = (
            update(AuthSession)
            .where(AuthSession.id == session_id, AuthSession.revoked_at.is_(None))
            .values(revoked_at=ts)
        )
        result = self.db.execute(stmt)
        return result.rowcount or 0

    def revoke_all_user_sessions(
        self,
        user_id: uuid.UUID,
        *,
        revoked_at: datetime | None = None,
    ) -> int:
        ts = revoked_at or utc_now()
        stmt = (
            update(AuthSession)
            .where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
            .values(revoked_at=ts)
        )
        result = self.db.execute(stmt)
        return result.rowcount or 0

    def delete_expired_sessions(self, *, now: datetime | None = None) -> int:
        current = now or utc_now()
        stmt = delete(AuthSession).where(AuthSession.expires_at <= current)
        result = self.db.execute(stmt)
        return result.rowcount or 0
