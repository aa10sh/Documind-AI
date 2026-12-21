"""Authentication routes: register, login, logout, current user, and CSRF token."""

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import JSONResponse

from backend.documind.api.deps import (
    AuthServiceDep,
    CurrentSessionDep,
    CurrentUserDep,
    SettingsDep,
    get_client_ip,
    verify_csrf_and_origin,
    verify_origin,
)
from backend.documind.core.config import Settings
from backend.documind.core.logging import request_id_ctx
from backend.documind.schemas.auth import (
    AuthResponse,
    CSRFResponse,
    LoginRequest,
    LogoutResponse,
    RegisterRequest,
    UserResponse,
)
from backend.documind.services.auth_service import RateLimitExceededError

router = APIRouter(prefix="/auth", tags=["Auth"])


def _set_session_cookie(
    response: Response,
    *,
    token: str,
    settings: Settings,
) -> None:
    response.set_cookie(
        key=settings.cookie_name,
        value=token,
        max_age=settings.session_ttl_hours * 3600,
        path="/",
        domain=settings.cookie_domain,
        secure=settings.cookie_secure,
        httponly=True,
        samesite=settings.cookie_samesite,
    )


def _clear_session_cookie(response: Response, *, settings: Settings) -> None:
    response.delete_cookie(
        key=settings.cookie_name,
        path="/",
        domain=settings.cookie_domain,
        secure=settings.cookie_secure,
        httponly=True,
        samesite=settings.cookie_samesite,
    )


@router.post(
    "/register",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(verify_origin)],
)
def register(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    settings: SettingsDep,
    auth_service: AuthServiceDep,
) -> AuthResponse:
    previous_token = request.cookies.get(settings.cookie_name)
    issued = auth_service.register(payload, previous_session_token=previous_token)
    _set_session_cookie(response, token=issued.session_token, settings=settings)
    return AuthResponse(
        user=UserResponse.model_validate(issued.user),
        csrf_token=issued.csrf_token,
    )


@router.post(
    "/login",
    response_model=AuthResponse,
    dependencies=[Depends(verify_origin)],
)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    settings: SettingsDep,
    auth_service: AuthServiceDep,
) -> AuthResponse | JSONResponse:
    previous_token = request.cookies.get(settings.cookie_name)
    try:
        issued = auth_service.login(
            payload,
            client_ip=get_client_ip(request),
            previous_session_token=previous_token,
        )
    except RateLimitExceededError as exc:
        return JSONResponse(
            status_code=exc.status_code,
            headers={"Retry-After": str(exc.retry_after_seconds)},
            content={
                "error": {
                    "code": exc.error_code,
                    "message": exc.message,
                    "details": exc.details,
                },
                "request_id": request_id_ctx.get(),
            },
        )

    _set_session_cookie(response, token=issued.session_token, settings=settings)
    return AuthResponse(
        user=UserResponse.model_validate(issued.user),
        csrf_token=issued.csrf_token,
    )


@router.post(
    "/logout",
    response_model=LogoutResponse,
    dependencies=[Depends(verify_csrf_and_origin)],
)
def logout(
    request: Request,
    response: Response,
    settings: SettingsDep,
    auth_service: AuthServiceDep,
) -> LogoutResponse:
    raw_token = request.cookies.get(settings.cookie_name)
    auth_service.logout(raw_token)
    _clear_session_cookie(response, settings=settings)
    return LogoutResponse()


@router.get("/me", response_model=UserResponse)
def me(current_user: CurrentUserDep) -> UserResponse:
    return UserResponse.model_validate(current_user)


@router.get("/csrf", response_model=CSRFResponse)
def refresh_csrf(
    session_row: CurrentSessionDep,
    auth_service: AuthServiceDep,
) -> CSRFResponse:
    """Mint a new synchronizer CSRF token bound to the caller's active session."""
    new_token = auth_service.rotate_csrf_token(session_row)
    return CSRFResponse(csrf_token=new_token)
