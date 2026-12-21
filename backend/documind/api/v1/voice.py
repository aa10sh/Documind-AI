"""Authenticated voice transcription route returning an editable transcript."""

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import JSONResponse

from backend.documind.api.deps import (
    CurrentUserDep,
    SettingsDep,
    VoiceServiceDep,
    verify_csrf_and_origin,
)
from backend.documind.core.constants import LanguageMode
from backend.documind.core.exceptions import PayloadTooLargeError
from backend.documind.core.logging import request_id_ctx
from backend.documind.schemas.voice import VoiceTranscriptionResponse
from backend.documind.services.auth_service import RateLimitExceededError

router = APIRouter(prefix="/voice", tags=["Voice"])


@router.post(
    "/transcribe",
    response_model=VoiceTranscriptionResponse,
    dependencies=[Depends(verify_csrf_and_origin)],
)
async def transcribe_audio(
    current_user: CurrentUserDep,
    settings: SettingsDep,
    voice_service: VoiceServiceDep,
    file: UploadFile = File(...),  # noqa: B008
    language_hint: LanguageMode = Form(default=LanguageMode.AUTO),  # noqa: B008
) -> VoiceTranscriptionResponse | JSONResponse:
    """Transcribe uploaded audio into an editable transcript (never auto-submits chat)."""
    max_bytes = settings.max_audio_size_bytes
    chunks: list[bytes] = []
    total = 0
    try:
        while True:
            piece = await file.read(1024 * 1024)
            if not piece:
                break
            total += len(piece)
            if total > max_bytes:
                raise PayloadTooLargeError(
                    f"Audio exceeds the maximum allowed size of {settings.max_audio_size_mb} MB."
                )
            chunks.append(piece)
    finally:
        await file.close()

    data = b"".join(chunks)
    try:
        return voice_service.transcribe_audio(
            user_id=current_user.id,
            filename=file.filename,
            data=data,
            language_hint=language_hint,
        )
    except RateLimitExceededError as exc:
        return JSONResponse(
            status_code=exc.status_code,
            headers={"Retry-After": str(exc.retry_after_seconds)},
            content={
                "error": {
                    "code": exc.error_code,
                    "message": "Too many voice transcription requests. Please try again shortly.",
                    "details": exc.details,
                },
                "request_id": request_id_ctx.get(),
            },
        )
