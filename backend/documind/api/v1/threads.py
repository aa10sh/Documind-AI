"""Persistent 3-thread management routes (CRUD, rename, reset, doc filters)."""

import uuid

from fastapi import APIRouter, Depends, status

from backend.documind.api.deps import (
    CurrentUserDep,
    SettingsDep,
    ThreadServiceDep,
    verify_csrf_and_origin,
)
from backend.documind.schemas.thread import (
    ThreadCreateRequest,
    ThreadDeleteResponse,
    ThreadDocumentFilterRequest,
    ThreadListResponse,
    ThreadResetResponse,
    ThreadResponse,
    ThreadUpdateRequest,
)

router = APIRouter(prefix="/threads", tags=["Threads"])


@router.get("", response_model=ThreadListResponse)
def list_threads(
    current_user: CurrentUserDep,
    settings: SettingsDep,
    thread_service: ThreadServiceDep,
) -> ThreadListResponse:
    threads = thread_service.list_threads(current_user.id)
    return ThreadListResponse(
        threads=[ThreadResponse.from_orm_thread(t) for t in threads],
        max_threads=settings.max_threads_per_user,
    )


@router.post(
    "",
    response_model=ThreadResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(verify_csrf_and_origin)],
)
def create_thread(
    payload: ThreadCreateRequest,
    current_user: CurrentUserDep,
    thread_service: ThreadServiceDep,
) -> ThreadResponse:
    thread = thread_service.create_thread(
        user_id=current_user.id,
        title=payload.title,
        language_mode=payload.language_mode.value,
    )
    return ThreadResponse.from_orm_thread(thread)


@router.get("/{thread_id}", response_model=ThreadResponse)
def get_thread(
    thread_id: uuid.UUID,
    current_user: CurrentUserDep,
    thread_service: ThreadServiceDep,
) -> ThreadResponse:
    thread = thread_service.get_thread(thread_id, current_user.id)
    return ThreadResponse.from_orm_thread(thread)


@router.patch(
    "/{thread_id}",
    response_model=ThreadResponse,
    dependencies=[Depends(verify_csrf_and_origin)],
)
def update_thread(
    thread_id: uuid.UUID,
    payload: ThreadUpdateRequest,
    current_user: CurrentUserDep,
    thread_service: ThreadServiceDep,
) -> ThreadResponse:
    thread = thread_service.update_thread(
        thread_id=thread_id,
        user_id=current_user.id,
        title=payload.title,
        language_mode=payload.language_mode.value if payload.language_mode else None,
    )
    return ThreadResponse.from_orm_thread(thread)


@router.put(
    "/{thread_id}/documents",
    response_model=ThreadResponse,
    dependencies=[Depends(verify_csrf_and_origin)],
)
def set_thread_document_filters(
    thread_id: uuid.UUID,
    payload: ThreadDocumentFilterRequest,
    current_user: CurrentUserDep,
    thread_service: ThreadServiceDep,
) -> ThreadResponse:
    thread = thread_service.set_document_filters(
        thread_id=thread_id,
        user_id=current_user.id,
        document_ids=payload.document_ids,
    )
    return ThreadResponse.from_orm_thread(thread)


@router.post(
    "/{thread_id}/reset",
    response_model=ThreadResetResponse,
    dependencies=[Depends(verify_csrf_and_origin)],
)
def reset_thread(
    thread_id: uuid.UUID,
    current_user: CurrentUserDep,
    thread_service: ThreadServiceDep,
) -> ThreadResetResponse:
    deleted_messages, checkpoints_cleared = thread_service.reset_thread(
        thread_id=thread_id,
        user_id=current_user.id,
    )
    return ThreadResetResponse(
        thread_id=thread_id,
        deleted_messages=deleted_messages,
        checkpoints_cleared=checkpoints_cleared,
    )


@router.delete(
    "/{thread_id}",
    response_model=ThreadDeleteResponse,
    dependencies=[Depends(verify_csrf_and_origin)],
)
def delete_thread(
    thread_id: uuid.UUID,
    current_user: CurrentUserDep,
    thread_service: ThreadServiceDep,
) -> ThreadDeleteResponse:
    checkpoints_cleared = thread_service.delete_thread(
        thread_id=thread_id,
        user_id=current_user.id,
    )
    return ThreadDeleteResponse(
        thread_id=thread_id,
        checkpoints_cleared=checkpoints_cleared,
    )
