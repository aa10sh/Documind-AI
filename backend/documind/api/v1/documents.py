"""Document upload, processing, retry, listing, download, and deletion routes."""

import uuid
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Query, Response, UploadFile, status

from backend.documind.api.deps import (
    CurrentUserDep,
    DocumentServiceDep,
    SettingsDep,
    SummaryServiceDep,
    verify_csrf_and_origin,
)
from backend.documind.core.exceptions import PayloadTooLargeError
from backend.documind.schemas.common import DocumentSummaryResponse
from backend.documind.schemas.document import (
    DocumentDeleteResponse,
    DocumentListResponse,
    DocumentResponse,
    DocumentUploadResponse,
)

router = APIRouter(prefix="/documents", tags=["Documents"])


@router.post(
    "",
    response_model=DocumentUploadResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(verify_csrf_and_origin)],
)
async def upload_document(
    file: UploadFile = File(...),  # noqa: B008
    process_now: bool = Query(default=False),
    current_user: CurrentUserDep = ...,
    settings: SettingsDep = ...,
    doc_service: DocumentServiceDep = ...,
) -> DocumentUploadResponse:
    """Upload a validated document into the user's shared private workspace."""
    # Read bounded by max_file_size_bytes + 1 to avoid unbounded memory reads.
    max_bytes = settings.max_file_size_bytes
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
                    f"File exceeds the maximum allowed size of {settings.max_file_size_mb} MB."
                )
            chunks.append(piece)
    finally:
        await file.close()

    data = b"".join(chunks)
    result = doc_service.upload_document(
        user_id=current_user.id,
        filename=file.filename,
        data=data,
        declared_content_type=file.content_type,
    )
    doc = result.document
    message = (
        "Document already exists in your workspace."
        if result.duplicate
        else "Document uploaded successfully."
    )

    if process_now and not result.duplicate:
        doc = doc_service.claim_and_process(doc.id, current_user.id)
        message = f"Document uploaded and finished with status '{doc.status}'."

    return DocumentUploadResponse(
        document=DocumentResponse.from_orm_doc(doc),
        duplicate=result.duplicate,
        message=message,
    )


@router.get("", response_model=DocumentListResponse)
def list_documents(
    current_user: CurrentUserDep,
    doc_service: DocumentServiceDep,
) -> DocumentListResponse:
    docs = doc_service.list_documents(current_user.id)
    return DocumentListResponse(
        documents=[DocumentResponse.from_orm_doc(doc) for doc in docs]
    )


@router.get("/{document_id}", response_model=DocumentResponse)
def get_document(
    document_id: uuid.UUID,
    current_user: CurrentUserDep,
    doc_service: DocumentServiceDep,
) -> DocumentResponse:
    doc = doc_service.get_document(document_id, current_user.id)
    return DocumentResponse.from_orm_doc(doc)


@router.post(
    "/{document_id}/process",
    response_model=DocumentResponse,
    dependencies=[Depends(verify_csrf_and_origin)],
)
@router.post(
    "/{document_id}/retry",
    response_model=DocumentResponse,
    dependencies=[Depends(verify_csrf_and_origin)],
)
def process_or_retry_document(
    document_id: uuid.UUID,
    current_user: CurrentUserDep,
    doc_service: DocumentServiceDep,
) -> DocumentResponse:
    """Atomically claim and (re)process an UPLOADED, FAILED, or PARTIALLY_PROCESSED document."""
    doc = doc_service.claim_and_process(document_id, current_user.id)
    return DocumentResponse.from_orm_doc(doc)


@router.post(
    "/{document_id}/summarize",
    response_model=DocumentSummaryResponse,
    dependencies=[Depends(verify_csrf_and_origin)],
)
def summarize_document(
    document_id: uuid.UUID,
    current_user: CurrentUserDep,
    summary_service: SummaryServiceDep,
    force_refresh: bool = Query(default=False),
) -> DocumentSummaryResponse:
    """Generate or return cached map-reduce summary for a processed document."""
    result = summary_service.summarize_document(
        document_id=document_id,
        user_id=current_user.id,
        force_refresh=force_refresh,
    )
    return DocumentSummaryResponse(
        document_id=result.document_id,
        filename=result.filename,
        summary=result.summary,
        cached=result.cached,
        used_map_reduce=result.used_map_reduce,
    )


@router.get("/{document_id}/download")
def download_document(
    document_id: uuid.UUID,
    current_user: CurrentUserDep,
    doc_service: DocumentServiceDep,
) -> Response:
    """Authenticated backend-mediated download (never exposes raw bucket URLs)."""
    doc, data = doc_service.download_document(document_id, current_user.id)
    encoded_name = quote(doc.original_filename)
    return Response(
        content=data,
        media_type=doc.content_type,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{encoded_name}",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.delete(
    "/{document_id}",
    response_model=DocumentDeleteResponse,
    dependencies=[Depends(verify_csrf_and_origin)],
)
def delete_document(
    document_id: uuid.UUID,
    current_user: CurrentUserDep,
    doc_service: DocumentServiceDep,
) -> DocumentDeleteResponse:
    result = doc_service.delete_document(document_id, current_user.id)
    msg = (
        "Document deleted from workspace and storage."
        if result.storage_cleaned
        else "Document removed from workspace; storage cleanup is pending reconciliation."
    )
    return DocumentDeleteResponse(
        document_id=result.document_id,
        deleted=True,
        storage_cleaned=result.storage_cleaned,
        citations_marked_deleted=result.citations_marked_deleted,
        message=msg,
    )
