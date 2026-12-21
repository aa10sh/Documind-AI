"""FastAPI application factory for DocuMind AI v2 (Option B single-origin ready)."""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.documind.api.router import api_v1_router
from backend.documind.core.config import Settings, get_settings
from backend.documind.core.exceptions import register_exception_handlers
from backend.documind.core.logging import (
    configure_logging,
    logger,
    request_id_ctx,
    thread_id_ctx,
    user_id_ctx,
)
from backend.documind.core.security import LoginRateLimiter


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the DocuMind v2 FastAPI application."""
    cfg = settings or get_settings()
    configure_logging(
        log_level=cfg.log_level,
        log_to_file=cfg.log_to_file,
        log_dir=cfg.log_dir,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        logger.info(
            f"Starting {cfg.app_name} v{cfg.app_version} (env={cfg.app_env.value})"
        )
        yield
        logger.info(f"Shutting down {cfg.app_name}")

    app = FastAPI(
        title=cfg.app_name,
        version=cfg.app_version,
        lifespan=lifespan,
        docs_url=None if cfg.is_production else "/api/docs",
        redoc_url=None if cfg.is_production else "/api/redoc",
        openapi_url=None if cfg.is_production else "/api/openapi.json",
    )

    app.state.settings = cfg
    app.state.login_rate_limiter = LoginRateLimiter(
        max_attempts=cfg.login_rate_limit_attempts,
        window_seconds=cfg.login_rate_limit_window_seconds,
    )

    # Strict origin-scoped CORS (supports local Vite dev proxy and future custom domains).
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", cfg.csrf_header_name, "X-Request-ID"],
    )

    @app.middleware("http")
    async def correlation_and_security_headers(request: Request, call_next):
        req_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
        t_req = request_id_ctx.set(req_id)
        t_user = user_id_ctx.set("-")
        t_thread = thread_id_ctx.set("-")
        try:
            response = await call_next(request)
            response.headers["X-Request-ID"] = req_id
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
            if cfg.is_production:
                response.headers["Strict-Transport-Security"] = (
                    "max-age=31536000; includeSubDomains"
                )
            return response
        finally:
            request_id_ctx.reset(t_req)
            user_id_ctx.reset(t_user)
            thread_id_ctx.reset(t_thread)

    register_exception_handlers(app)

    # Mount API routers BEFORE any static SPA fallback.
    app.include_router(api_v1_router, prefix=cfg.api_v1_prefix)

    @app.api_route(
        "/api/{path:path}",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        include_in_schema=False,
    )
    async def api_not_found(path: str) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={
                "error": {
                    "code": "not_found",
                    "message": f"API endpoint '/api/{path}' was not found.",
                    "details": {},
                },
                "request_id": request_id_ctx.get(),
            },
        )

    _mount_frontend_spa(app, cfg.frontend_dist_dir)
    return app


def _mount_frontend_spa(app: FastAPI, dist_dir: Path) -> None:
    """Serve compiled React SPA from the same origin when frontend/dist exists."""
    index_file = dist_dir / "index.html"
    if not index_file.is_file():
        return

    assets_dir = dist_dir / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

    dist_root = dist_dir.resolve()

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_spa(full_path: str):
        if full_path:
            candidate = (dist_root / full_path).resolve()
            if candidate.is_file() and candidate.is_relative_to(dist_root):
                return FileResponse(candidate)
        return FileResponse(index_file)


app = create_app()
