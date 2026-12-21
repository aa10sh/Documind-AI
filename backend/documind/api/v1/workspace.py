"""Workspace quota and usage summary route."""

from fastapi import APIRouter

from backend.documind.api.deps import CurrentUserDep, DbSessionDep, SettingsDep
from backend.documind.db.repositories.conversation_repo import ConversationRepository
from backend.documind.db.repositories.document_repo import DocumentRepository
from backend.documind.schemas.common import WorkspaceUsageResponse

router = APIRouter(prefix="/workspace", tags=["Workspace"])


@router.get("/usage", response_model=WorkspaceUsageResponse)
def get_workspace_usage(
    current_user: CurrentUserDep,
    db: DbSessionDep,
    settings: SettingsDep,
) -> WorkspaceUsageResponse:
    doc_repo = DocumentRepository(db)
    conv_repo = ConversationRepository(db)
    usage = doc_repo.get_user_usage(current_user.id)
    threads = conv_repo.list_threads(current_user.id)
    return WorkspaceUsageResponse(
        document_count=usage["document_count"],
        max_docs_per_user=settings.max_docs_per_user,
        total_storage_bytes=usage["total_storage_bytes"],
        max_total_storage_bytes_per_user=settings.max_total_storage_bytes_per_user,
        active_processing_jobs=usage["active_processing_jobs"],
        max_concurrent_processing_jobs_per_user=settings.max_concurrent_processing_jobs_per_user,
        chunk_count=usage["chunk_count"],
        thread_count=len(threads),
        max_threads_per_user=settings.max_threads_per_user,
    )
