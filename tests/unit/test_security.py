"""Unit tests for Argon2id, opaque tokens, CSRF/Origin checks, ownership, and rate limiting."""

import uuid

import pytest

from backend.documind.core.exceptions import CSRFError, NotFoundError
from backend.documind.core.security import (
    LoginRateLimiter,
    ensure_owner,
    generate_opaque_token,
    hash_password,
    hash_token,
    validate_request_origin,
    verify_password,
    verify_token_hash,
)


def test_argon2id_password_hashing_and_verification():
    hashed = hash_password("StrongPass!2026")
    assert hashed.startswith("$argon2id$")
    assert "StrongPass!2026" not in hashed
    assert verify_password("StrongPass!2026", hashed) is True
    assert verify_password("wrong-password", hashed) is False
    assert verify_password("StrongPass!2026", "corrupted-hash") is False


def test_opaque_token_generation_and_hashed_comparison():
    t1 = generate_opaque_token()
    t2 = generate_opaque_token()
    assert t1 != t2
    assert len(t1) >= 40

    digest = hash_token(t1)
    assert len(digest) == 64
    assert t1 not in digest
    assert verify_token_hash(t1, digest) is True
    assert verify_token_hash(t2, digest) is False
    assert verify_token_hash("", digest) is False


def test_origin_validation_accepts_trusted_and_rejects_missing_or_evil():
    allowed = ["https://documind.onrender.com"]
    validate_request_origin(
        origin_header="https://documind.onrender.com",
        referer_header=None,
        allowed_origins=allowed,
    )
    validate_request_origin(
        origin_header=None,
        referer_header="https://documind.onrender.com/app/threads/1",
        allowed_origins=allowed,
    )
    with pytest.raises(CSRFError):
        validate_request_origin(
            origin_header=None,
            referer_header=None,
            allowed_origins=allowed,
        )
    with pytest.raises(CSRFError):
        validate_request_origin(
            origin_header="https://evil.example.com",
            referer_header=None,
            allowed_origins=allowed,
        )


def test_ensure_owner_enforces_user_isolation():
    owner = uuid.uuid4()
    other = uuid.uuid4()
    ensure_owner(owner, owner, resource_name="Document")
    with pytest.raises(NotFoundError):
        ensure_owner(owner, other, resource_name="Document")


def test_login_rate_limiter_enforces_limit_and_resets():
    limiter = LoginRateLimiter(max_attempts=3, window_seconds=60)
    assert limiter.check_and_record("ip:a@example.com") == (True, 0)
    assert limiter.check_and_record("ip:a@example.com") == (True, 0)
    assert limiter.check_and_record("ip:a@example.com") == (True, 0)

    allowed, retry_after = limiter.check_and_record("ip:a@example.com")
    assert allowed is False
    assert retry_after >= 1

    # Different key is isolated
    assert limiter.check_and_record("ip:b@example.com") == (True, 0)

    # Reset clears bucket
    limiter.reset("ip:a@example.com")
    assert limiter.check_and_record("ip:a@example.com") == (True, 0)
