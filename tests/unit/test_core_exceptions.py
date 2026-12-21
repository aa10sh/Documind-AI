"""Unit tests for DocuMind v2 typed exceptions, JSON handlers, and logging context."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.documind.core.exceptions import (
    CSRFError,
    NotFoundError,
    QuotaExceededError,
    register_exception_handlers,
)
from backend.documind.core.logging import (
    configure_logging,
    logger,
    request_id_ctx,
    thread_id_ctx,
    user_id_ctx,
)


def _create_test_app() -> FastAPI:
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/not-found")
    def trigger_not_found():
        raise NotFoundError("Document missing.")

    @app.get("/csrf")
    def trigger_csrf():
        raise CSRFError()

    @app.get("/quota")
    def trigger_quota():
        raise QuotaExceededError(
            "Maximum 10 documents reached.",
            details={"limit": 10},
        )

    @app.get("/crash")
    def trigger_crash():
        raise RuntimeError("sensitive internal traceback detail")

    return app


def test_exception_handlers_return_safe_consistent_json():
    client = TestClient(_create_test_app(), raise_server_exceptions=False)
    token = request_id_ctx.set("req-123")
    try:
        res = client.get("/not-found")
        assert res.status_code == 404
        body = res.json()
        assert body["error"]["code"] == "not_found"
        assert body["error"]["message"] == "Document missing."
        assert body["request_id"] == "req-123"

        res = client.get("/csrf")
        assert res.status_code == 403
        assert res.json()["error"]["code"] == "csrf_validation_failed"

        res = client.get("/quota")
        assert res.status_code == 429
        assert res.json()["error"]["details"] == {"limit": 10}

        res = client.get("/crash")
        assert res.status_code == 500
        assert res.json()["error"]["code"] == "internal_error"
        assert "sensitive internal traceback" not in res.text
    finally:
        request_id_ctx.reset(token)


def test_logging_configuration_with_correlation_context(tmp_path):
    configure_logging(log_level="INFO", log_to_file=True, log_dir=tmp_path)
    t_req = request_id_ctx.set("req-abc")
    t_user = user_id_ctx.set("user-1")
    t_thread = thread_id_ctx.set("thread-2")
    try:
        logger.info("Module 1 logging smoke test")
    finally:
        request_id_ctx.reset(t_req)
        user_id_ctx.reset(t_user)
        thread_id_ctx.reset(t_thread)

    log_file = tmp_path / "documind_v2.log"
    assert log_file.exists()
    content = log_file.read_text(encoding="utf-8")
    assert "req=req-abc" in content
    assert "user=user-1" in content
    assert "thread=thread-2" in content
    assert "Module 1 logging smoke test" in content
