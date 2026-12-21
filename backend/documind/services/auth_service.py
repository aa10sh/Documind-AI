"""Authentication, opaque session rotation, idle/absolute expiry, and CSRF service."""

from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.documind.core.config import Settings
from backend.documind.core.exceptions import (
    AuthenticationError,
    ConflictError,
    DocuMindError,
)
from backend.documind.core.logging import logger
from backend.documind.core.security import (
    LoginRateLimiter,
    generate_opaque_token,
    hash_password,
    hash_token,
    verify_dummy_password,
    verify_password_and_update,
    verify_token_hash,
)
from backend.documind.db.base import ensure_utc, utc_now
from backend.documind.db.models.session import AuthSession
from backend.documind.db.models.user import User
from backend.documind.db.repositories.auth_repo import AuthRepository
from backend.documind.schemas.auth import LoginRequest, RegisterRequest

GENERIC_LOGIN_ERROR = "Invalid email or password."


class RateLimitExceededError(DocuMindError):
    """Raised when too many login attempts occur within the sliding window."""

    status_code = 429
    error_code = "rate_limit_exceeded"
    default_message = "Too many login attempts. Please try again later."

    def __init__(self, retry_after_seconds: int) -> None:
        self.retry_after_seconds = retry_after_seconds
        super().__init__(
            "Too many login attempts. Please try again later.",
            details={"retry_after_seconds": retry_after_seconds},
        )


@dataclass(frozen=True)
class IssuedAuthSession:
    """Service result carrying user + newly minted plaintext tokens for transport only."""

    user: User
    session: AuthSession
    session_token: str
    csrf_token: str


class AuthService:
    """Owns authentication workflows and DB transaction commits/rollbacks."""

    def __init__(
        self,
        db: Session,
        settings: Settings,
        rate_limiter: LoginRateLimiter,
    ) -> None:
        self.db = db
        self.settings = settings
        self.rate_limiter = rate_limiter
        self.repo = AuthRepository(db)

    def _issue_session_locked(
        self,
        user: User,
        *,
        previous_session_token: str | None = None,
    ) -> IssuedAuthSession:
        """Rotate any existing session token and create a fresh opaque DB session."""
        now = utc_now()
        if previous_session_token:
            prev_hash = hash_token(previous_session_token)
            prev_session = self.repo.get_active_session_by_hash(prev_hash, now=now)
            if prev_session is not None:
                self.repo.revoke_session(prev_session.id, revoked_at=now)

        raw_session_token = generate_opaque_token(32)
        raw_csrf_token = generate_opaque_token(32)
        expires_at = now + timedelta(hours=self.settings.session_ttl_hours)

        session_row = self.repo.create_session(
            user_id=user.id,
            token_hash=hash_token(raw_session_token),
            csrf_token_hash=hash_token(raw_csrf_token),
            expires_at=expires_at,
            last_seen_at=now,
        )
        return IssuedAuthSession(
            user=user,
            session=session_row,
            session_token=raw_session_token,
            csrf_token=raw_csrf_token,
        )

    def register(
        self,
        payload: RegisterRequest,
        *,
        previous_session_token: str | None = None,
    ) -> IssuedAuthSession:
        """Register a new user account and issue a fresh authenticated session."""
        existing = self.repo.get_user_by_email(payload.email)
        if existing is not None:
            raise ConflictError("An account with this email already exists.")

        password_hash = hash_password(payload.password)
        try:
            user = self.repo.create_user(
                email=payload.email,
                password_hash=password_hash,
                full_name=payload.full_name,
                preferred_language=payload.preferred_language.value,
            )
            issued = self._issue_session_locked(
                user,
                previous_session_token=previous_session_token,
            )
            self.db.commit()
        except IntegrityError as exc:
            self.db.rollback()
            raise ConflictError("An account with this email already exists.") from exc
        except Exception:
            self.db.rollback()
            raise

        logger.info(f"User registered successfully (user_id={user.id})")
        return issued

    def login(
        self,
        payload: LoginRequest,
        *,
        client_ip: str,
        previous_session_token: str | None = None,
    ) -> IssuedAuthSession:
        """Authenticate credentials with rate limiting, timing shield, and session rotation."""
        rate_key = f"{client_ip}:{payload.email}"
        allowed, retry_after = self.rate_limiter.check_and_record(rate_key)
        if not allowed:
            logger.warning("Login rate limit exceeded")
            raise RateLimitExceededError(retry_after_seconds=retry_after)

        user = self.repo.get_user_by_email(payload.email)
        if user is None:
            verify_dummy_password(payload.password)
            logger.warning("Failed login attempt (invalid credentials)")
            raise AuthenticationError(GENERIC_LOGIN_ERROR)

        is_valid, updated_hash = verify_password_and_update(
            payload.password, user.password_hash
        )
        if not is_valid:
            logger.warning("Failed login attempt (invalid credentials)")
            raise AuthenticationError(GENERIC_LOGIN_ERROR)

        self.rate_limiter.reset(rate_key)

        try:
            if updated_hash is not None:
                user.password_hash = updated_hash
                self.db.flush()

            issued = self._issue_session_locked(
                user,
                previous_session_token=previous_session_token,
            )
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

        logger.info(f"User logged in and session rotated (user_id={user.id})")
        return issued

    def resolve_active_session(self, raw_session_token: str | None) -> AuthSession:
        """Validate session existence, revocation, absolute expiry, and idle expiry."""
        if not raw_session_token:
            raise AuthenticationError()

        now = utc_now()
        idle_cutoff = now - timedelta(
            minutes=self.settings.session_idle_timeout_minutes
        )
        token_digest = hash_token(raw_session_token)
        session_row = self.repo.get_active_session_by_hash(
            token_digest,
            now=now,
            idle_cutoff=idle_cutoff,
        )
        if session_row is None:
            raise AuthenticationError()

        # Defense-in-depth UTC check (guards against SQLite naive timestamp quirks)
        expires_at = ensure_utc(session_row.expires_at)
        last_seen_at = ensure_utc(session_row.last_seen_at)
        if (
            session_row.revoked_at is not None
            or expires_at is None
            or expires_at <= now
            or last_seen_at is None
            or last_seen_at <= idle_cutoff
        ):
            raise AuthenticationError()

        # Throttled touch keeps idle timeout accurate without writing every sub-second call.
        elapsed = (now - last_seen_at).total_seconds()
        if elapsed >= self.settings.session_touch_interval_seconds:
            try:
                self.repo.touch_session(session_row, now=now)
                self.db.commit()
            except Exception:
                self.db.rollback()
                raise

        return session_row

    def rotate_csrf_token(self, session_row: AuthSession) -> str:
        """Issue and persist a new synchronizer CSRF token bound to this session."""
        raw_csrf_token = generate_opaque_token(32)
        try:
            self.repo.update_csrf_token_hash(session_row, hash_token(raw_csrf_token))
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise
        return raw_csrf_token

    @staticmethod
    def verify_csrf_token(session_row: AuthSession, raw_csrf_token: str | None) -> bool:
        """Verify presented CSRF token against stored session hash in constant time."""
        if not raw_csrf_token:
            return False
        return verify_token_hash(raw_csrf_token, session_row.csrf_token_hash)

    def logout(self, raw_session_token: str | None) -> None:
        """Revoke the active server-side session if present."""
        if not raw_session_token:
            return
        token_digest = hash_token(raw_session_token)
        session_row = self.repo.get_active_session_by_hash(token_digest)
        if session_row is None:
            return
        try:
            self.repo.revoke_session(session_row.id)
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise
        logger.info(f"Session revoked on logout (user_id={session_row.user_id})")
