"""Security primitives: Argon2id hashing, opaque tokens, CSRF, Origin, and rate limiting."""

import hashlib
import hmac
import secrets
import time
import uuid
from collections import deque
from collections.abc import Iterable
from threading import Lock
from urllib.parse import urlsplit

from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from pwdlib import PasswordHash
from pwdlib.exceptions import UnknownHashError
from pwdlib.hashers.argon2 import Argon2Hasher

from backend.documind.core.exceptions import CSRFError, NotFoundError

# Explicit OWASP-aligned Argon2id parameters tuned for Render Free (512 MB RAM, single vCPU).
_PASSWORD_HASHER = PasswordHash(
    (
        Argon2Hasher(
            time_cost=3,
            memory_cost=65536,  # 64 MiB
            parallelism=2,
            hash_len=32,
            salt_len=16,
        ),
    )
)

# Precomputed dummy hash used when login email is unknown (reduces timing side-channel).
_DUMMY_PASSWORD_HASH = _PASSWORD_HASHER.hash("documind-dummy-timing-shield-value")


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _PASSWORD_HASHER.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verify a plaintext password against an Argon2id hash safely."""
    try:
        return _PASSWORD_HASHER.verify(password, password_hash)
    except (
        UnknownHashError,
        InvalidHashError,
        VerificationError,
        VerifyMismatchError,
        ValueError,
    ):
        return False


def verify_password_and_update(password: str, password_hash: str) -> tuple[bool, str | None]:
    """Verify password and return (is_valid, upgraded_hash_if_needed)."""
    try:
        return _PASSWORD_HASHER.verify_and_update(password, password_hash)
    except (
        UnknownHashError,
        InvalidHashError,
        VerificationError,
        VerifyMismatchError,
        ValueError,
    ):
        return False, None


def verify_dummy_password(password: str) -> None:
    """Consume equivalent Argon2id verification time when an account does not exist."""
    verify_password(password, _DUMMY_PASSWORD_HASH)


def generate_opaque_token(nbytes: int = 32) -> str:
    """Generate a cryptographically secure URL-safe random token (default 256 bits)."""
    return secrets.token_urlsafe(nbytes)


def hash_token(raw_token: str) -> str:
    """Return deterministic hex SHA-256 hash for DB storage (never store raw tokens)."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def verify_token_hash(raw_token: str, expected_hash: str) -> bool:
    """Constant-time verification of a plaintext token against its stored SHA-256 hash."""
    if not raw_token or not expected_hash:
        return False
    actual_hash = hash_token(raw_token)
    return hmac.compare_digest(actual_hash, expected_hash)


def _extract_origin(url_value: str | None) -> str | None:
    if not url_value:
        return None
    parsed = urlsplit(url_value.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    return f"{parsed.scheme}://{parsed.netloc}".lower()


def validate_request_origin(
    *,
    origin_header: str | None,
    referer_header: str | None,
    allowed_origins: Iterable[str],
) -> None:
    """Enforce strict Origin (or Referer fallback) matching on state-changing requests.

    Rejects both missing and unrecognized origins to prevent cross-site requests.
    """
    normalized_allowed = {
        extracted
        for candidate in allowed_origins
        if (extracted := _extract_origin(candidate)) is not None
    }
    request_origin = _extract_origin(origin_header) or _extract_origin(referer_header)
    if request_origin is None or request_origin not in normalized_allowed:
        raise CSRFError("Missing or invalid request origin.")


def ensure_owner(
    resource_user_id: uuid.UUID,
    current_user_id: uuid.UUID,
    *,
    resource_name: str = "Resource",
) -> None:
    """Enforce backend ownership check, raising 404 to prevent ID enumeration."""
    if resource_user_id != current_user_id:
        raise NotFoundError(f"{resource_name} was not found.")


class LoginRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter for login attempts.

    Zero-cost and effective on single-worker Render Free Web Service.
    Note: multi-worker deployments would require a shared store (e.g., Redis/DB).
    """

    def __init__(self, *, max_attempts: int = 5, window_seconds: int = 300) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._attempts: dict[str, deque[float]] = {}
        self._lock = Lock()

    def _prune(self, bucket: deque[float], now: float) -> None:
        cutoff = now - self.window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

    def check_and_record(self, key: str) -> tuple[bool, int]:
        """Return (is_allowed, retry_after_seconds) for the given client key."""
        now = time.monotonic()
        with self._lock:
            bucket = self._attempts.setdefault(key, deque())
            self._prune(bucket, now)
            if len(bucket) >= self.max_attempts:
                retry_after = max(1, int(self.window_seconds - (now - bucket[0])) + 1)
                return False, retry_after
            bucket.append(now)
            return True, 0

    def reset(self, key: str) -> None:
        """Clear failed attempts for a key after successful authentication."""
        with self._lock:
            self._attempts.pop(key, None)

    def clear_all(self) -> None:
        """Clear all tracked rate-limit buckets (used in tests)."""
        with self._lock:
            self._attempts.clear()
