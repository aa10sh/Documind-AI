"""FastAPI dependency injection for settings, DB, auth, storage, AI, and services."""

from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from backend.documind.ai.providers.embedding_provider import (
    EmbeddingProvider,
    OpenAIEmbeddingProvider,
)
from backend.documind.ai.providers.llm_provider import LLMProvider, OpenAILLMProvider
from backend.documind.core.config import Settings, get_settings
from backend.documind.core.exceptions import CSRFError
from backend.documind.core.logging import user_id_ctx
from backend.documind.core.security import LoginRateLimiter, validate_request_origin
from backend.documind.db.models.session import AuthSession
from backend.documind.db.models.user import User
from backend.documind.db.session import get_db
from backend.documind.services.auth_service import AuthService
from backend.documind.services.chat_service import ChatService
from backend.documind.services.document_service import DocumentService
from backend.documind.services.summary_service import SummaryService
from backend.documind.services.thread_service import ThreadService
from backend.documind.services.voice_service import VoiceService
from backend.documind.storage import FileStorageProvider, create_storage_provider
from backend.documind.voice.base import STTProvider
from backend.documind.voice.openai_stt import OpenAISTTProvider


def get_app_settings(request: Request) -> Settings:
    """Return app-scoped Settings (supports clean override in tests)."""
    settings = getattr(request.app.state, "settings", None)
    return settings if isinstance(settings, Settings) else get_settings()


def get_login_rate_limiter(request: Request) -> LoginRateLimiter:
    """Return app-scoped login rate limiter."""
    limiter = getattr(request.app.state, "login_rate_limiter", None)
    if limiter is None:
        settings = get_app_settings(request)
        limiter = LoginRateLimiter(
            max_attempts=settings.login_rate_limit_attempts,
            window_seconds=settings.login_rate_limit_window_seconds,
        )
        request.app.state.login_rate_limiter = limiter
    return limiter


SettingsDep = Annotated[Settings, Depends(get_app_settings)]
DbSessionDep = Annotated[Session, Depends(get_db)]
RateLimiterDep = Annotated[LoginRateLimiter, Depends(get_login_rate_limiter)]


def get_auth_service(
    db: DbSessionDep,
    settings: SettingsDep,
    rate_limiter: RateLimiterDep,
) -> AuthService:
    return AuthService(db=db, settings=settings, rate_limiter=rate_limiter)


AuthServiceDep = Annotated[AuthService, Depends(get_auth_service)]


def get_storage_provider(
    request: Request,
    settings: SettingsDep,
) -> FileStorageProvider:
    """Return app-scoped storage provider (overridable cleanly in tests)."""
    provider = getattr(request.app.state, "storage_provider", None)
    if provider is None:
        provider = create_storage_provider(settings)
        request.app.state.storage_provider = provider
    return provider


StorageProviderDep = Annotated[FileStorageProvider, Depends(get_storage_provider)]


def get_llm_provider(
    request: Request,
    settings: SettingsDep,
) -> LLMProvider:
    """Return injectable LLMProvider (overridable via ``app.state.llm_provider``)."""
    provider = getattr(request.app.state, "llm_provider", None)
    if provider is None:
        provider = OpenAILLMProvider(settings)
        request.app.state.llm_provider = provider
    return provider


LLMProviderDep = Annotated[LLMProvider, Depends(get_llm_provider)]


def get_embedding_provider(
    request: Request,
    settings: SettingsDep,
) -> EmbeddingProvider:
    """Return injectable EmbeddingProvider (overridable via ``app.state.embedding_provider``)."""
    provider = getattr(request.app.state, "embedding_provider", None)
    if provider is None:
        provider = OpenAIEmbeddingProvider(settings)
        request.app.state.embedding_provider = provider
    return provider


EmbeddingProviderDep = Annotated[EmbeddingProvider, Depends(get_embedding_provider)]


def get_document_service(
    request: Request,
    db: DbSessionDep,
    settings: SettingsDep,
    storage: StorageProviderDep,
) -> DocumentService:
    embedder = getattr(request.app.state, "embedding_provider", None)
    if embedder is None and settings.openai_api_key:
        embedder = OpenAIEmbeddingProvider(settings)
        request.app.state.embedding_provider = embedder
    embed_fn = embedder.embed_documents if embedder is not None else None
    return DocumentService(db=db, settings=settings, storage=storage, embed_fn=embed_fn)


DocumentServiceDep = Annotated[DocumentService, Depends(get_document_service)]


def get_thread_service(
    db: DbSessionDep,
    settings: SettingsDep,
) -> ThreadService:
    return ThreadService(db=db, settings=settings)


ThreadServiceDep = Annotated[ThreadService, Depends(get_thread_service)]


def get_summary_service(
    db: DbSessionDep,
    settings: SettingsDep,
    llm: LLMProviderDep,
) -> SummaryService:
    return SummaryService(db=db, settings=settings, llm=llm)


SummaryServiceDep = Annotated[SummaryService, Depends(get_summary_service)]


def get_chat_service(
    db: DbSessionDep,
    settings: SettingsDep,
    llm: LLMProviderDep,
    embedding_provider: EmbeddingProviderDep,
) -> ChatService:
    return ChatService(
        db=db,
        settings=settings,
        llm=llm,
        embedding_provider=embedding_provider,
    )


ChatServiceDep = Annotated[ChatService, Depends(get_chat_service)]


def get_stt_provider(
    request: Request,
    settings: SettingsDep,
) -> STTProvider:
    """Return injectable STTProvider (overridable via ``app.state.stt_provider``)."""
    provider = getattr(request.app.state, "stt_provider", None)
    if provider is None:
        provider = OpenAISTTProvider(settings)
        request.app.state.stt_provider = provider
    return provider


def get_voice_rate_limiter(
    request: Request,
    settings: SettingsDep,
) -> LoginRateLimiter:
    limiter = getattr(request.app.state, "voice_rate_limiter", None)
    if limiter is None:
        limiter = LoginRateLimiter(
            max_attempts=settings.voice_rate_limit_attempts,
            window_seconds=settings.voice_rate_limit_window_seconds,
        )
        request.app.state.voice_rate_limiter = limiter
    return limiter


STTProviderDep = Annotated[STTProvider, Depends(get_stt_provider)]
VoiceRateLimiterDep = Annotated[LoginRateLimiter, Depends(get_voice_rate_limiter)]


def get_voice_service(
    settings: SettingsDep,
    stt_provider: STTProviderDep,
    rate_limiter: VoiceRateLimiterDep,
) -> VoiceService:
    return VoiceService(
        settings=settings,
        stt_provider=stt_provider,
        rate_limiter=rate_limiter,
    )


VoiceServiceDep = Annotated[VoiceService, Depends(get_voice_service)]


def get_client_ip(request: Request) -> str:
    """Extract client IP safely (respecting proxy headers configured by Uvicorn)."""
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def verify_origin(
    request: Request,
    settings: SettingsDep,
) -> None:
    """Reject state-changing requests with missing or untrusted Origin/Referer."""
    validate_request_origin(
        origin_header=request.headers.get("origin"),
        referer_header=request.headers.get("referer"),
        allowed_origins=settings.allowed_origins,
    )


def get_current_session(
    request: Request,
    settings: SettingsDep,
    auth_service: AuthServiceDep,
) -> AuthSession:
    """Resolve authenticated session strictly from HttpOnly cookie."""
    raw_token = request.cookies.get(settings.cookie_name)
    session_row = auth_service.resolve_active_session(raw_token)
    user_id_ctx.set(str(session_row.user_id))
    return session_row


CurrentSessionDep = Annotated[AuthSession, Depends(get_current_session)]


def get_current_user(session_row: CurrentSessionDep) -> User:
    """Return authenticated User derived exclusively from verified server session."""
    return session_row.user


CurrentUserDep = Annotated[User, Depends(get_current_user)]


def verify_csrf_and_origin(
    request: Request,
    settings: SettingsDep,
    session_row: CurrentSessionDep,
    auth_service: AuthServiceDep,
) -> AuthSession:
    """Enforce Origin check + session-bound synchronizer CSRF token on mutations."""
    validate_request_origin(
        origin_header=request.headers.get("origin"),
        referer_header=request.headers.get("referer"),
        allowed_origins=settings.allowed_origins,
    )
    presented_csrf = request.headers.get(settings.csrf_header_name)
    if not auth_service.verify_csrf_token(session_row, presented_csrf):
        raise CSRFError("Invalid or missing CSRF token.")
    return session_row
