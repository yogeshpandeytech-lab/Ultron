from fastapi import APIRouter, Depends, File, UploadFile, status

from app.api.deps import AdminDep, DocumentServiceDep, rate_limit
from app.schemas.document import ChunkDetail, CollectionChunksViewResponse, DocumentResponse, DocumentWithChunksResponse , EditChunkRequest, EditChunkResponse, RetryPendingChunksResponse, BulkEditChunksRequest, BulkEditChunksResponse, ChunkEditResult
from app.config import settings
from app.core.exceptions import RequestError

router = APIRouter(
    prefix="/documents",
    tags=["Documents"],
    dependencies=[Depends(rate_limit("documents"))],
)

MAX_PDF_SIZE_BYTES = settings.MAX_PDF_SIZE_IN_MB * 1024 * 1024
# task_id -> progress dict. Ingestion is synchronous today, so unknown ids report 'completed'.
_ingestion_progress: dict[str, dict] = {}
PDF_MAGIC = b"%PDF-"


@router.post("/upload-document", response_model=DocumentWithChunksResponse, status_code=status.HTTP_200_OK)
@router.post("/uploadPdf", response_model=DocumentWithChunksResponse, status_code=status.HTTP_200_OK)
async def upload_pdf(svc: DocumentServiceDep, _admin: AdminDep,
                     file: UploadFile = File(...)) -> DocumentWithChunksResponse:
    """Extract + chunk a PDF, embed + index it, and return every chunk. Returns 200
    only when the document reaches 'completed' state; otherwise raises a clear error."""
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise RequestError("Only PDF files are allowed.", status_code=415)
    if file.content_type != "application/pdf":
        raise RequestError("Only PDF files are allowed.", status_code=415)

    content = await file.read()
    if not content:
        raise RequestError("Uploaded file is empty.")
    if len(content) > MAX_PDF_SIZE_BYTES:
        raise RequestError(f"PDF exceeds {settings.MAX_PDF_SIZE_IN_MB} MB limit.", status_code=413)
    if not content.startswith(PDF_MAGIC):
        raise RequestError("File is not a valid PDF.")

    doc, chunks = await svc.ingest_pdf_sync(
        filename=file.filename or "upload.pdf", content=content
    )

    if doc.state != "completed":
        raise RequestError(
            f"Oops..! This Document was uploaded and chunked, but embedding/"
            f"indexing failed after retries and is left in '{doc.state}' state. "
            f"Please Retry It from the Documnet Tab.",
            status_code=502,
        )

    return DocumentWithChunksResponse(
    id=doc.id, name=doc.name, state=doc.state, chunk_count=doc.chunk_count,
    chunks=[
        ChunkDetail(
            id=c.id,
            index=i+1,
            text=c.text,
            char_count=len(c.text),
            word_count=c.word_count,
            page_start=c.page_start,
            page_end=c.page_end,
            generated_questions=c.questions,
        )
        for i, c in enumerate(chunks)
    ],
)

@router.post("/{doc_id}/retry", status_code=status.HTTP_200_OK)
async def retry_document(svc: DocumentServiceDep, _admin: AdminDep, doc_id: str) -> dict:
    """Manually re-attempts embedding+Qdrant-store for a document stuck in 'pending'.
    Returns 200 only if the retry actually reaches 'completed'; otherwise raises a clear error."""
    result = await svc.retry_document_embedding(doc_id)
    if result.get("status") != "completed":
        raise RequestError(
            f"Retry failed for document id={doc_id}: embedding/indexing failed again after "
            f"retries and is still left in 'pending' state. Please try again later.",
            status_code=502,
        )
    return result

@router.delete("/{doc_id}", status_code=status.HTTP_200_OK)
async def delete_document(svc: DocumentServiceDep, _admin: AdminDep, doc_id: str) -> dict:
    """
    Soft-deletes a document: marks it deleted in SQL (source of truth), then
    soft-deletes its Qdrant points (chunks + questions), then confirms the
    deletion back in SQL. If either of the last two steps fails, the
    document is still correctly hidden everywhere it's read from; call
    POST /{doc_id}/retry-delete later to finish whichever step didn't complete.
    """
    return await svc.delete_document(doc_id)


@router.delete("/{doc_id}/permanent", status_code=status.HTTP_200_OK)
async def permanently_delete_document(svc: DocumentServiceDep, _admin: AdminDep, doc_id: str) -> dict:
    """
    Permanently deletes a document — irreversible. Checks Qdrant is
    reachable first, then physically deletes its points from Qdrant; only
    if that succeeds does it call the .NET PermanentlyDeleteDocument
    endpoint (which itself requires the document already be soft-deleted).
    Any failure along the way halts the operation and raises an error —
    there's no retry endpoint for this, unlike the soft-delete flow.
    """
    return await svc.permanently_delete_document(doc_id)


@router.post("/{doc_id}/retry-delete", status_code=status.HTTP_200_OK)
async def retry_delete_document(svc: DocumentServiceDep, _admin: AdminDep, doc_id: str) -> dict:
    """
    Manually re-attempts whichever leg of a soft delete didn't complete for
    a document already marked deleted in SQL (Qdrant soft-delete and/or the
    SQL confirmation). Safe to call multiple times.
    """
    return await svc.retry_delete(doc_id)


@router.post("/{doc_id}/restore", status_code=status.HTTP_200_OK)
async def restore_document(svc: DocumentServiceDep, _admin: AdminDep, doc_id: str) -> dict:
    """
    Restores a soft-deleted document: un-deletes it in SQL (source of
    truth) via the .NET RestoreDocument endpoint, then restores its Qdrant
    points (chunks + questions) by flipping is_deleted back to false. If
    the Qdrant leg fails, the document is still correctly restored in SQL;
    call POST /{doc_id}/retry-restore later to finish syncing Qdrant.
    """
    return await svc.restore_document(doc_id)


@router.post("/{doc_id}/retry-restore", status_code=status.HTTP_200_OK)
async def retry_restore_document(svc: DocumentServiceDep, _admin: AdminDep, doc_id: str) -> dict:
    """
    Manually re-attempts the Qdrant leg of a restore for a document already
    restored in SQL. Safe to call multiple times.
    """
    return await svc.retry_restore(doc_id)


@router.delete("/admin/collection", status_code=status.HTTP_200_OK)
async def delete_collection(svc: DocumentServiceDep, _admin: AdminDep) -> dict:
    """
    drops the entire Qdrant collection (RagCollection)(all documents).
    """
    await svc.reset_vector_collection()
    return {"status": "collection_deleted"}

@router.get("/collection/{collection_name}/chunks", response_model=CollectionChunksViewResponse, status_code=status.HTTP_200_OK)
async def view_collection_chunks(svc: DocumentServiceDep, _admin: AdminDep, collection_name: str) -> CollectionChunksViewResponse:
    """
    Returns every chunk + its related questions across ALL documents in the
    given Qdrant collection, ordered as [chunk, its questions, next chunk, ...].
    No embedding values included.
    """
    items = await svc.get_all_chunks_ordered(collection_name)

    if not items:
        raise RequestError(
            f"No data found in collection {collection_name!r} — it may not exist yet or has no documents ingested.",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    return CollectionChunksViewResponse(
        collection_name=collection_name,
        total_items=len(items),
        items=items,
    )
@router.put("/chunks/bulk-edit", response_model=BulkEditChunksResponse, status_code=status.HTTP_200_OK)
async def bulk_edit_chunks(svc: DocumentServiceDep, _admin: AdminDep, request: BulkEditChunksRequest) -> BulkEditChunksResponse:
    """
    Edits multiple chunks at once (token-limited, roughly 500-550 words
    each). If ANY chunk fails validation (not found, empty, or over the
    token limit), the WHOLE request is rejected and nothing is changed.
    Once validated, each chunk's Qdrant sync succeeds/fails independently.
    """
    results = await svc.bulk_edit_chunks(request.doc_id, [c.model_dump() for c in request.chunks])
    return BulkEditChunksResponse(results=[ChunkEditResult(**r) for r in results])

@router.put("/chunks/{chunk_id}", response_model=EditChunkResponse, status_code=status.HTTP_200_OK)
async def edit_chunk(svc: DocumentServiceDep, _admin: AdminDep, chunk_id: str, request: EditChunkRequest) -> EditChunkResponse:
    """
    Edits a chunk's text (token-limited, roughly 500-550 words). Fetches
    existing chunk details first, updates SQL, then regenerates questions +
    embeddings and re-syncs to Qdrant. Calling this again (even with
    unchanged text) retries a failed sync.
    """
    result = await svc.edit_chunk(chunk_id=chunk_id, new_text=request.new_text)
    return EditChunkResponse(**result)


@router.post("/{doc_id}/retry-pending", response_model=RetryPendingChunksResponse, status_code=status.HTTP_200_OK)
async def retry_pending_chunks(svc: DocumentServiceDep, _admin: AdminDep, doc_id: str) -> RetryPendingChunksResponse:
    """
    Retries ONLY chunks currently 'pending' under this document — already-
    completed chunks are left untouched (unlike the full-document retry).
    """
    result = await svc.retry_pending_chunks(doc_id)
    return RetryPendingChunksResponse(**result)

@router.get("/ingestion-status/{task_id}")
async def get_ingestion_status(_admin: AdminDep, task_id: str) -> dict:
    return _ingestion_progress.get(task_id, {
        "task_id": task_id,
        "phase": "completed",
        "progress": 100,
        "message": "Ingestion ready",
        "state": "completed"
    })
