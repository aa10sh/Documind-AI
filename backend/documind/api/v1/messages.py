"""Persistent chat message routes (REST JSON + SSE real-time streaming)."""

import asyncio
import queue
import threading
import uuid

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse

from backend.documind.api.deps import (
    ChatServiceDep,
    CurrentUserDep,
    SettingsDep,
    ThreadServiceDep,
    verify_csrf_and_origin,
)
from backend.documind.schemas.message import (
    AskMessageRequest,
    ChatTurnResponse,
    MessageListResponse,
    MessageResponse,
)

router = APIRouter(prefix="/threads/{thread_id}/messages", tags=["Messages"])


@router.get("", response_model=MessageListResponse)
def list_messages(
    thread_id: uuid.UUID,
    current_user: CurrentUserDep,
    chat_service: ChatServiceDep,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> MessageListResponse:
    messages = chat_service.list_messages(
        thread_id=thread_id,
        user_id=current_user.id,
        limit=limit,
        offset=offset,
    )
    return MessageListResponse(
        thread_id=thread_id,
        messages=[MessageResponse.model_validate(m) for m in messages],
    )


@router.post(
    "",
    response_model=ChatTurnResponse,
    dependencies=[Depends(verify_csrf_and_origin)],
)
def send_message(
    thread_id: uuid.UUID,
    payload: AskMessageRequest,
    current_user: CurrentUserDep,
    chat_service: ChatServiceDep,
) -> ChatTurnResponse:
    """Non-streaming REST JSON fallback using the same LangGraph workflow."""
    return chat_service.run_turn(
        thread_id=thread_id,
        user_id=current_user.id,
        question=payload.question,
        input_type=payload.input_type.value,
        language_mode=payload.language_mode.value if payload.language_mode else None,
        client_request_id=payload.client_request_id,
    )


@router.post(
    "/stream",
    dependencies=[Depends(verify_csrf_and_origin)],
)
async def stream_message(
    thread_id: uuid.UUID,
    payload: AskMessageRequest,
    current_user: CurrentUserDep,
    settings: SettingsDep,
    thread_service: ThreadServiceDep,
    chat_service: ChatServiceDep,
) -> StreamingResponse:
    """Stream real-time progress, incremental tokens, citations, and completion via SSE.

    Auth, CSRF, Origin, and thread ownership are strictly verified BEFORE opening the stream.
    """
    # Fail fast with HTTP 404 before sending SSE 200 headers if thread isn't owned by user.
    thread_service.get_thread(thread_id, current_user.id)

    event_queue: queue.Queue[str | None] = queue.Queue(maxsize=64)
    stop_event = threading.Event()
    heartbeat_interval = float(settings.sse_heartbeat_interval_seconds)

    def _produce() -> None:
        stream = chat_service.stream_turn(
            thread_id=thread_id,
            user_id=current_user.id,
            question=payload.question,
            input_type=payload.input_type.value,
            language_mode=payload.language_mode.value if payload.language_mode else None,
            client_request_id=payload.client_request_id,
        )
        try:
            for frame in stream:
                if stop_event.is_set():
                    stream.close()
                    return
                event_queue.put(frame)
        finally:
            stream.close()
            event_queue.put(None)

    worker = threading.Thread(target=_produce, daemon=True)
    worker.start()

    async def _consume():
        try:
            while True:
                try:
                    item = await asyncio.to_thread(
                        event_queue.get, True, heartbeat_interval
                    )
                except queue.Empty:
                    yield ": keep-alive\n\n"
                    continue
                if item is None:
                    break
                yield item
        finally:
            stop_event.set()
            worker.join(timeout=2.0)

    return StreamingResponse(
        _consume(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
