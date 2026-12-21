"""Integration tests for Module 3 authentication, sessions, CSRF, Origin, and isolation."""

import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.documind.api.deps import CurrentUserDep
from backend.documind.core.config import Settings
from backend.documind.core.constants import AppEnvironment
from backend.documind.core.logging import logger
from backend.documind.core.security import ensure_owner, hash_token
from backend.documind.db.base import Base, utc_now
from backend.documind.db.models.session import AuthSession
from backend.documind.db.session import create_db_engine, create_session_factory, get_db
from backend.documind.main import create_app

ORIGIN = "http://localhost:5173"


@pytest.fixture
def auth_env(tmp_path):
    db_file = tmp_path / "auth_test.db"
    settings = Settings(
        app_env=AppEnvironment.TEST,
        _env_file=None,
        public_base_url=ORIGIN,
        cookie_secure=False,
        cookie_samesite="lax",
        database_url=f"sqlite:///{db_file.as_posix()}",
        session_ttl_hours=24,
        session_idle_timeout_minutes=30,
        session_touch_interval_seconds=0,
        login_rate_limit_attempts=3,
        login_rate_limit_window_seconds=300,
    )
    engine = create_db_engine(settings)
    Base.metadata.create_all(engine)
    SessionLocal = create_session_factory(engine)

    app = create_app(settings)

    def _override_get_db():
        db = SessionLocal()
        try:
            yield db
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db

    # Prepend test-only protected route before the /api/{path:path} catch-all.
    @app.get("/api/v1/_test/resources/{owner_id}")
    def read_owned_resource(owner_id: uuid.UUID, current_user: CurrentUserDep):
        ensure_owner(owner_id, current_user.id, resource_name="Resource")
        return {"owner_id": str(owner_id), "ok": True}

    test_route = app.router.routes.pop()
    app.router.routes.insert(0, test_route)

    with TestClient(app) as client:
        yield client, SessionLocal, settings, app

    engine.dispose()


def _register(client: TestClient, email: str, password: str = "ValidPass123!"):
    return client.post(
        "/api/v1/auth/register",
        headers={"Origin": ORIGIN},
        json={"email": email, "password": password, "full_name": "Test User"},
    )


def _cookie_header(settings: Settings, token: str) -> dict[str, str]:
    return {"Cookie": f"{settings.cookie_name}={token}"}


def test_health_and_unknown_api_route_returns_json_404(auth_env):
    client, *_ = auth_env
    assert client.get("/api/v1/health").status_code == 200
    assert client.get("/api/v1/health/ready").status_code == 200
    missing = client.get("/api/does-not-exist")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"


def test_register_cookie_flags_hashed_storage_and_duplicate_email(auth_env):
    client, SessionLocal, settings, _ = auth_env

    res = _register(client, "Alice@Example.com")
    assert res.status_code == 201
    body = res.json()
    assert body["user"]["email"] == "alice@example.com"
    assert "password_hash" not in body["user"]
    assert "token" not in body
    csrf_token = body["csrf_token"]
    assert len(csrf_token) >= 40

    set_cookie = res.headers["set-cookie"].lower()
    assert "httponly" in set_cookie
    assert "samesite=lax" in set_cookie
    assert "secure" not in set_cookie  # local HTTP dev setting

    raw_session_token = client.cookies.get(settings.cookie_name)
    assert raw_session_token is not None

    # DB stores ONLY hashes, never plaintext session or CSRF tokens.
    with SessionLocal() as db:
        stored = db.execute(select(AuthSession)).scalar_one()
        assert stored.token_hash == hash_token(raw_session_token)
        assert stored.token_hash != raw_session_token
        assert stored.csrf_token_hash == hash_token(csrf_token)
        assert stored.csrf_token_hash != csrf_token

    # Duplicate email (different casing) rejected with 409
    dup = _register(client, "alice@example.com")
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "conflict"


def test_login_generic_errors_rate_limiting_and_secret_free_logs(auth_env):
    client, _, settings, _ = auth_env
    captured_logs: list[str] = []
    sink_id = logger.add(lambda msg: captured_logs.append(str(msg)))
    try:
        secret_pw = "MyUltraSecret!99"
        reg = _register(client, "bob@example.com", password=secret_pw)
        assert reg.status_code == 201
        raw_session = client.cookies.get(settings.cookie_name)
        csrf_token = reg.json()["csrf_token"]

        unknown = client.post(
            "/api/v1/auth/login",
            headers={"Origin": ORIGIN},
            json={"email": "nobody@example.com", "password": "wrong"},
        )
        wrong_1 = client.post(
            "/api/v1/auth/login",
            headers={"Origin": ORIGIN},
            json={"email": "bob@example.com", "password": "wrong"},
        )
        assert unknown.status_code == 401
        assert wrong_1.status_code == 401
        assert unknown.json()["error"]["message"] == wrong_1.json()["error"]["message"]
        assert wrong_1.json()["error"]["message"] == "Invalid email or password."

        # Attempts 2 and 3 for bob@example.com return 401; attempt 4 returns 429
        wrong_2 = client.post(
            "/api/v1/auth/login",
            headers={"Origin": ORIGIN},
            json={"email": "bob@example.com", "password": "wrong"},
        )
        wrong_3 = client.post(
            "/api/v1/auth/login",
            headers={"Origin": ORIGIN},
            json={"email": "bob@example.com", "password": "wrong"},
        )
        assert wrong_2.status_code == 401
        assert wrong_3.status_code == 401

        limited = client.post(
            "/api/v1/auth/login",
            headers={"Origin": ORIGIN},
            json={"email": "bob@example.com", "password": "wrong"},
        )
        assert limited.status_code == 429
        assert "retry-after" in {k.lower() for k in limited.headers}

        # Verify no plaintext secrets ever entered logs
        all_logs = "\n".join(captured_logs)
        assert secret_pw not in all_logs
        assert raw_session not in all_logs
        assert csrf_token not in all_logs
    finally:
        logger.remove(sink_id)


def test_session_rotation_csrf_origin_and_revocation(auth_env):
    client, _, settings, _ = auth_env
    reg = _register(client, "carol@example.com")
    assert reg.status_code == 201
    old_session = client.cookies.get(settings.cookie_name)
    old_csrf = reg.json()["csrf_token"]

    # Login while holding an existing session must rotate and revoke the old token
    login_res = client.post(
        "/api/v1/auth/login",
        headers={"Origin": ORIGIN},
        json={"email": "carol@example.com", "password": "ValidPass123!"},
    )
    assert login_res.status_code == 200
    new_session = client.cookies.get(settings.cookie_name)
    new_csrf = login_res.json()["csrf_token"]
    assert new_session != old_session

    # Clear jar so explicit Cookie headers test exact tokens without httpx duplicate-domain quirks
    client.cookies.clear()

    # Replaying old rotated session token must fail with 401
    assert client.get("/api/v1/auth/me", headers=_cookie_header(settings, old_session)).status_code == 401

    # New session succeeds
    assert client.get("/api/v1/auth/me", headers=_cookie_header(settings, new_session)).status_code == 200

    # Refresh CSRF rotates stored CSRF token (invalidates prior one)
    csrf_res = client.get("/api/v1/auth/csrf", headers=_cookie_header(settings, new_session))
    assert csrf_res.status_code == 200
    refreshed_csrf = csrf_res.json()["csrf_token"]
    assert refreshed_csrf != new_csrf

    # Missing Origin -> 403
    no_origin = client.post(
        "/api/v1/auth/logout",
        headers={
            **_cookie_header(settings, new_session),
            settings.csrf_header_name: refreshed_csrf,
        },
    )
    assert no_origin.status_code == 403

    # Invalid Origin -> 403
    bad_origin = client.post(
        "/api/v1/auth/logout",
        headers={
            **_cookie_header(settings, new_session),
            "Origin": "https://attacker.example",
            settings.csrf_header_name: refreshed_csrf,
        },
    )
    assert bad_origin.status_code == 403

    # Mismatched CSRF token -> 403
    bad_csrf = client.post(
        "/api/v1/auth/logout",
        headers={
            **_cookie_header(settings, new_session),
            "Origin": ORIGIN,
            settings.csrf_header_name: old_csrf,
        },
    )
    assert bad_csrf.status_code == 403

    # Valid logout revokes server-side session across subsequent requests
    logout_res = client.post(
        "/api/v1/auth/logout",
        headers={
            **_cookie_header(settings, new_session),
            "Origin": ORIGIN,
            settings.csrf_header_name: refreshed_csrf,
        },
    )
    assert logout_res.status_code == 200

    # Replaying revoked cookie must return 401
    assert client.get("/api/v1/auth/me", headers=_cookie_header(settings, new_session)).status_code == 401


def test_session_idle_and_absolute_expiration(auth_env):
    client, SessionLocal, settings, _ = auth_env
    _register(client, "dave@example.com")
    token = client.cookies.get(settings.cookie_name)

    # Idle expiration (last_seen_at older than 30 minutes)
    with SessionLocal() as db:
        row = db.execute(
            select(AuthSession).where(AuthSession.token_hash == hash_token(token))
        ).scalar_one()
        row.last_seen_at = utc_now() - timedelta(minutes=31)
        db.commit()
    assert client.get("/api/v1/auth/me").status_code == 401

    # Absolute expiration (fresh last_seen_at, expired expires_at)
    with SessionLocal() as db:
        row = db.execute(
            select(AuthSession).where(AuthSession.token_hash == hash_token(token))
        ).scalar_one()
        row.last_seen_at = utc_now()
        row.expires_at = utc_now() - timedelta(seconds=5)
        db.commit()
    assert client.get("/api/v1/auth/me").status_code == 401


def test_unauthorized_access_to_another_users_resource(auth_env):
    client, _, settings, _ = auth_env

    # Register User A
    reg_a = _register(client, "usera@example.com")
    assert reg_a.status_code == 201
    user_a_id = reg_a.json()["user"]["id"]
    cookie_a = client.cookies.get(settings.cookie_name)

    # Register User B as a separate browser session
    client.cookies.clear()
    reg_b = _register(client, "userb@example.com")
    assert reg_b.status_code == 201
    cookie_b = client.cookies.get(settings.cookie_name)
    client.cookies.clear()

    # User A can access own resource
    assert (
        client.get(
            f"/api/v1/_test/resources/{user_a_id}",
            headers=_cookie_header(settings, cookie_a),
        ).status_code
        == 200
    )

    # User B receives 404 when attempting to access User A's resource
    assert (
        client.get(
            f"/api/v1/_test/resources/{user_a_id}",
            headers=_cookie_header(settings, cookie_b),
        ).status_code
        == 404
    )

    # Unauthenticated request receives 401
    assert client.get(f"/api/v1/_test/resources/{user_a_id}").status_code == 401
    assert client.get("/api/v1/auth/me").status_code == 401


def test_production_cookie_sets_secure_flag(tmp_path):
    db_file = tmp_path / "secure_cookie_test.db"
    settings = Settings(
        app_env=AppEnvironment.TEST,
        _env_file=None,
        public_base_url="https://documind.onrender.com",
        cookie_secure=True,
        cookie_samesite="lax",
        database_url=f"sqlite:///{db_file.as_posix()}",
    )
    engine = create_db_engine(settings)
    Base.metadata.create_all(engine)
    SessionLocal = create_session_factory(engine)
    app = create_app(settings)

    def _override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db

    with TestClient(app) as client:
        res = client.post(
            "/api/v1/auth/register",
            headers={"Origin": "https://documind.onrender.com"},
            json={"email": "sec@example.com", "password": "ValidPass123!"},
        )
        assert res.status_code == 201
        set_cookie = res.headers["set-cookie"].lower()
        assert "httponly" in set_cookie
        assert "secure" in set_cookie
        assert "samesite=lax" in set_cookie
    engine.dispose()
