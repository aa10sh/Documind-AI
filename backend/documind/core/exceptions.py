"""Typed domain exceptions and consistent FastAPI error handlers."""

from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from backend.documind.core.logging import logger, request_id_ctx


class DocuMindError(Exception):
    """Base application exception mapped to a safe client JSON response."""

    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR
    error_code: str = "internal_error"
    default_message: str = "An unexpected error occurred."

    def __init__(
        self,
        message: str | None = None,
        *,
        details: dict[str, Any] | None = None,
        error_code: str | None = None,
    ) -> None:
        self.message = message or self.default_message
        self.details = details or {}
        if error_code is not None:
            self.error_code = error_code
        super().__init__(self.message)


class BadRequestError(DocuMindError):
    status_code = status.HTTP_400_BAD_REQUEST
    error_code = "bad_request"
    default_message = "Invalid request."


class AuthenticationError(DocuMindError):
    status_code = status.HTTP_401_UNAUTHORIZED
    error_code = "unauthorized"
    default_message = "Authentication required."


class AuthorizationError(DocuMindError):
    status_code = status.HTTP_403_FORBIDDEN
    error_code = "forbidden"
    default_message = "You do not have permission to perform this action."


class CSRFError(AuthorizationError):
    error_code = "csrf_validation_failed"
    default_message = "CSRF or origin validation failed."


class NotFoundError(DocuMindError):
    status_code = status.HTTP_404_NOT_FOUND
    error_code = "not_found"
    default_message = "Requested resource was not found."


class ConflictError(DocuMindError):
    status_code = status.HTTP_409_CONFLICT
    error_code = "conflict"
    default_message = "Resource already exists or conflicts with current state."


class PayloadTooLargeError(DocuMindError):
    status_code = status.HTTP_413_CONTENT_TOO_LARGE
    error_code = "payload_too_large"
    default_message = "Uploaded payload exceeds the maximum allowed size."


class QuotaExceededError(DocuMindError):
    status_code = status.HTTP_429_TOO_MANY_REQUESTS
    error_code = "quota_exceeded"
    default_message = "Workspace quota limit reached."


class ExternalServiceError(DocuMindError):
    status_code = status.HTTP_502_BAD_GATEWAY
    error_code = "external_service_error"
    default_message = "An external service failed to respond properly."


def _error_payload(
    *,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "error": {
            "code": code,
            "message": message,
            "details": details or {},
        },
        "request_id": request_id_ctx.get(),
    }


def register_exception_handlers(app: FastAPI) -> None:
    """Attach safe, consistent JSON exception handlers to a FastAPI app."""

    @app.exception_handler(DocuMindError)
    async def handle_documind_error(
        _request: Request, exc: DocuMindError
    ) -> JSONResponse:
        log_fn = logger.warning if exc.status_code < 500 else logger.error
        log_fn(f"{exc.error_code}: {exc.message}")
        return JSONResponse(
            status_code=exc.status_code,
            content=_error_payload(
                code=exc.error_code,
                message=exc.message,
                details=exc.details,
            ),
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        safe_errors = [
            {
                "loc": list(err.get("loc", ())),
                "msg": err.get("msg", "Invalid value"),
                "type": err.get("type", "validation_error"),
            }
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content=_error_payload(
                code="validation_error",
                message="Request validation failed.",
                details={"fields": safe_errors},
            ),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(
        _request: Request, exc: Exception
    ) -> JSONResponse:
        logger.exception(f"Unhandled exception: {type(exc).__name__}")
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=_error_payload(
                code="internal_error",
                message="An unexpected server error occurred.",
            ),
        )
