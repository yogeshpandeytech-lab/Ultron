from __future__ import annotations

import logging

import httpx

from app.config import settings
from app.core.exceptions  import ProviderError

logger = logging.getLogger(__name__)


class DotNetDocumentClient:
    """
    Calls the .NET backend's /api/UploadDocument/IngestDocumentWithChunks endpoint
    to persist document + chunk metadata in SQL Server. This is a side-effect
    of PDF ingestion — Qdrant remains the source of truth for embeddings,
    SQL is the source of truth for relational metadata/joins.
    """

    def __init__(self, base_url: str | None = None, api_key: str | None = None, timeout: float | None = None):
        self.base_url = (base_url or settings.DOTNET_API_BASE_URL).rstrip("/")
        self.api_key = api_key or settings.DOTNET_API_KEY
        self.timeout = timeout or settings.DOTNET_API_TIMEOUT_SECONDS

        self.verify_ssl = settings.ENVIRONMENT == "production"

    async def ingest_document_with_chunks(self, qdrant_doc_id: str, doc_name: str, chunks: list[dict]) -> dict:
        try:
            async with httpx.AsyncClient(timeout=self.timeout, verify=self.verify_ssl) as client:
                resp = await client.post(
                    f"{self.base_url}/api/UploadDocument/IngestDocumentWithChunks",
                    json={"qdrantDocId": qdrant_doc_id, "docName": doc_name, "chunks": chunks},
                    headers={"X-Internal-Api-Key": self.api_key},
                )
                resp.raise_for_status()
                body = resp.json()
        except httpx.TimeoutException as e:
            logger.error("DotNet ingest timed out: %s", e)
            raise ProviderError(f".NET backend timed out: {e}") from e
        except httpx.HTTPStatusError as e:
            logger.error("DotNet ingest returned %s: %s", e.response.status_code, e.response.text)
            raise ProviderError(f".NET backend returned {e.response.status_code}") from e
        except httpx.RequestError as e:
            logger.error("DotNet ingest request failed: %s", e)
            raise ProviderError(f".NET backend unreachable: {e}") from e

        if body.get("result") != 1:
            error_text = (body.get("error_value") or {}).get("errorText", "unknown error")
            logger.error("DotNet ingest business failure: %s", error_text)
            raise ProviderError(f".NET backend ingest failed: {error_text}")

        return body["result_value"]

    async def mark_document_completed(self, qdrant_doc_id: str) -> None:
        try:
            async with httpx.AsyncClient(timeout=self.timeout, verify=self.verify_ssl) as client:
                resp = await client.post(
                    f"{self.base_url}/api/UploadDocument/MarkDocumentCompleted",
                    json={"qdrantDocId": qdrant_doc_id},
                    headers={"X-Internal-Api-Key": self.api_key},
                )
                resp.raise_for_status()
                body = resp.json()
        except (httpx.TimeoutException, httpx.HTTPStatusError, httpx.RequestError) as e:
            logger.error("mark_document_completed failed for doc_id=%s: %s", qdrant_doc_id, e)
            raise ProviderError(f"Failed to mark document completed: {e}") from e

        if body.get("result") != 1:
            raise ProviderError(f"mark_document_completed business failure: {body.get('error_value')}")

    async def delete_document(self, qdrant_doc_id: str) -> None:
        """Soft-deletes a document in SQL (source of truth for deletion state)."""
        try:
            async with httpx.AsyncClient(timeout=self.timeout, verify=self.verify_ssl) as client:
                resp = await client.post(
                    f"{self.base_url}/api/UploadDocument/DeleteDocument",
                    json={"qdrantDocId": qdrant_doc_id},
                    headers={"X-Internal-Api-Key": self.api_key},
                )
                resp.raise_for_status()
                body = resp.json()
        except (httpx.TimeoutException, httpx.HTTPStatusError, httpx.RequestError) as e:
            logger.error("delete_document failed for doc_id=%s: %s", qdrant_doc_id, e)
            raise ProviderError(f"Failed to delete document: {e}") from e

        if body.get("result") != 1:
            raise ProviderError(f"delete_document business failure: {body.get('error_value')}")

    async def permanently_delete_document(self, qdrant_doc_id: str) -> None:
        """
        Permanently deletes a document in SQL. Only succeeds if the document
        is already soft-deleted in SQL — the .NET side rejects it otherwise
        (e.g. "document not found or not in 'deleted' state"). Must only be
        called after the Qdrant leg has already been physically removed,
        since this is irreversible on both sides.
        """
        try:
            async with httpx.AsyncClient(timeout=self.timeout, verify=self.verify_ssl) as client:
                resp = await client.post(
                    f"{self.base_url}/api/UploadDocument/PermanentlyDeleteDocument",
                    json={"qdrantDocId": qdrant_doc_id},
                    headers={"X-Internal-Api-Key": self.api_key},
                )
                resp.raise_for_status()
                body = resp.json()
        except (httpx.TimeoutException, httpx.HTTPStatusError, httpx.RequestError) as e:
            logger.error("permanently_delete_document failed for doc_id=%s: %s", qdrant_doc_id, e)
            raise ProviderError(f"Failed to permanently delete document: {e}") from e

        if body.get("result") != 1:
            error_text = (body.get("error_value") or {}).get("errorText", "unknown error")
            raise ProviderError(f"permanently_delete_document business failure: {error_text}")

    async def restore_document(self, qdrant_doc_id: str) -> None:
        """Un-deletes a document in SQL (source of truth for deletion state)."""
        try:
            async with httpx.AsyncClient(timeout=self.timeout, verify=self.verify_ssl) as client:
                resp = await client.post(
                    f"{self.base_url}/api/UploadDocument/RestoreDocument",
                    json={"qdrantDocId": qdrant_doc_id},
                    headers={"X-Internal-Api-Key": self.api_key},
                )
                resp.raise_for_status()
                body = resp.json()
        except (httpx.TimeoutException, httpx.HTTPStatusError, httpx.RequestError) as e:
            logger.error("restore_document failed for doc_id=%s: %s", qdrant_doc_id, e)
            raise ProviderError(f"Failed to restore document: {e}") from e

        if body.get("result") != 1:
            raise ProviderError(f"restore_document business failure: {body.get('error_value')}")

    async def mark_doc_deleted_status(self, qdrant_doc_id: str) -> None:
        """Confirms in SQL that a document's Qdrant points were successfully
        soft-deleted — called only after the Qdrant leg of delete_document
        (or retry_delete) succeeds."""
        try:
            async with httpx.AsyncClient(timeout=self.timeout, verify=self.verify_ssl) as client:
                resp = await client.post(
                    f"{self.base_url}/api/UploadDocument/MarkDocDeletedStatus",
                    json={"qdrantDocId": qdrant_doc_id},
                    headers={"X-Internal-Api-Key": self.api_key},
                )
                resp.raise_for_status()
                body = resp.json()
        except (httpx.TimeoutException, httpx.HTTPStatusError, httpx.RequestError) as e:
            logger.error("mark_doc_deleted_status failed for doc_id=%s: %s", qdrant_doc_id, e)
            raise ProviderError(f"Failed to mark document deleted status: {e}") from e

        if body.get("result") != 1:
            raise ProviderError(f"mark_doc_deleted_status business failure: {body.get('error_value')}")

    async def mark_document_edit_pending(self, qdrant_doc_id: str) -> None:
        try:
            async with httpx.AsyncClient(timeout=self.timeout, verify=self.verify_ssl) as client:
                resp = await client.post(
                    f"{self.base_url}/api/UploadDocument/MarkDocumentEditPending",
                    json={"qdrantDocId": qdrant_doc_id},
                    headers={"X-Internal-Api-Key": self.api_key},
                )
                resp.raise_for_status()
                body = resp.json()
        except (httpx.TimeoutException, httpx.HTTPStatusError, httpx.RequestError) as e:
            logger.error("mark_document_edit_pending failed for doc_id=%s: %s", qdrant_doc_id, e)
            raise ProviderError(f"Failed to mark document edit-pending: {e}") from e

        if body.get("result") != 1:
            raise ProviderError(f"mark_document_edit_pending business failure: {body.get('error_value')}")

    async def get_chunks_by_document(self, qdrant_doc_id: str) -> list[dict]:

    

        
        """Returns [{qdrantChunkId, chunkText, serialNumber}, ...] ordered by serial_number."""
        try:
            async with httpx.AsyncClient(timeout=self.timeout, verify=self.verify_ssl) as client:
                resp = await client.post(
                    f"{self.base_url}/api/UploadDocument/GetChunksByDocument",
                    json={"qdrantDocId": qdrant_doc_id},
                    headers={"X-Internal-Api-Key": self.api_key},
                )
                resp.raise_for_status()
                body = resp.json()
        except (httpx.TimeoutException, httpx.HTTPStatusError, httpx.RequestError) as e:
            logger.error("get_chunks_by_document failed for doc_id=%s: %s", qdrant_doc_id, e)
            raise ProviderError(f"Failed to fetch chunks for retry: {e}") from e

        if body.get("result") != 1:
            raise ProviderError(f"get_chunks_by_document business failure: {body.get('error_value')}")

        return body["result_value"]


    async def update_chunk_text(self, qdrant_chunk_id: str, chunk_text: str) -> None:
        try:
            async with httpx.AsyncClient(timeout=self.timeout, verify=self.verify_ssl) as client:
                resp = await client.post(
                    f"{self.base_url}/api/UploadDocument/UpdateChunkText",
                    json={"qdrantChunkId": qdrant_chunk_id, "chunkText": chunk_text},
                    headers={"X-Internal-Api-Key": self.api_key},
                )
                resp.raise_for_status()
                body = resp.json()
        except (httpx.TimeoutException, httpx.HTTPStatusError, httpx.RequestError) as e:
            logger.error("update_chunk_text failed for chunk_id=%s: %s", qdrant_chunk_id, e)
            raise ProviderError(f"Failed to update chunk text: {e}") from e

        if body.get("result") != 1:
            raise ProviderError(f"update_chunk_text business failure: {body.get('error_value')}")

    async def mark_chunk_completed(self, qdrant_chunk_id: str) -> None:
        try:
            async with httpx.AsyncClient(timeout=self.timeout, verify=self.verify_ssl) as client:
                resp = await client.post(
                    f"{self.base_url}/api/UploadDocument/MarkChunkCompleted",
                    json={"qdrantChunkId": qdrant_chunk_id},
                    headers={"X-Internal-Api-Key": self.api_key},
                )
                resp.raise_for_status()
                body = resp.json()
        except (httpx.TimeoutException, httpx.HTTPStatusError, httpx.RequestError) as e:
            logger.error("mark_chunk_completed failed for chunk_id=%s: %s", qdrant_chunk_id, e)
            raise ProviderError(f"Failed to mark chunk completed : {e}") from e

        if body.get("result") != 1:
            raise ProviderError(f"mark_chunk_completed business failure: {body.get('error_value')}")

    async def mark_document_edit_completed(self, qdrant_doc_id: str) -> None:
        try:
            async with httpx.AsyncClient(timeout=self.timeout, verify=self.verify_ssl) as client:
                resp = await client.post(
                    f"{self.base_url}/api/UploadDocument/MarkDocumentEditCompleted",
                    json={"qdrantDocId": qdrant_doc_id},
                    headers={"X-Internal-Api-Key": self.api_key},
                )
                resp.raise_for_status()
                body = resp.json()
        except (httpx.TimeoutException, httpx.HTTPStatusError, httpx.RequestError) as e:
            logger.error("mark_document_edit_completed failed for doc_id=%s: %s", qdrant_doc_id, e)
            raise ProviderError(f"Failed to mark document edit completed: {e}") from e

        if body.get("result") != 1:
            raise ProviderError(f"mark_document_edit_completed business failure: {body.get('error_value')}")

    async def get_single_chunk(self, qdrant_chunk_id: str) -> dict:
        """Returns {qdrantChunkId, chunkText, serialNumber, pageStart, pageEnd, status, qdrantDocId}."""
        try:
            async with httpx.AsyncClient(timeout=self.timeout, verify=self.verify_ssl) as client:
                resp = await client.post(
                    f"{self.base_url}/api/UploadDocument/GetSingleChunk",
                    json={"qdrantChunkId": qdrant_chunk_id},
                    headers={"X-Internal-Api-Key": self.api_key},
                )
                resp.raise_for_status()
                body = resp.json()
        except (httpx.TimeoutException, httpx.HTTPStatusError, httpx.RequestError) as e:
            logger.error("get_single_chunk failed for chunk_id=%s: %s", qdrant_chunk_id, e)
            raise ProviderError(f"Failed to fetch chunk: {e}") from e

        if body.get("result") != 1:
            raise ProviderError(f"get_single_chunk business failure: {body.get('error_value')}")

        return body["result_value"]

    async def get_chunks_by_ids(self, chunk_ids: list[str]) -> list[dict]:
        try:
            async with httpx.AsyncClient(timeout=self.timeout, verify=self.verify_ssl) as client:
                resp = await client.post(
                    f"{self.base_url}/api/UploadDocument/GetChunksByIds",
                    json={"qdrantChunkIds": chunk_ids},
                    headers={"X-Internal-Api-Key": self.api_key},
                )
                resp.raise_for_status()
                body = resp.json()
        except (httpx.TimeoutException, httpx.HTTPStatusError, httpx.RequestError) as e:
            logger.error("get_chunks_by_ids failed: %s", e)
            raise ProviderError(f"Failed to fetch chunks by ids: {e}") from e

        if body.get("result") != 1:
            raise ProviderError(f"get_chunks_by_ids business failure: {body.get('error_value')}")

        return body["result_value"] or []

    async def update_bulk_chunk_text(self, qdrant_doc_id: str, chunks: list[dict]) -> int:
        """chunks: [{"qdrantChunkId": str, "chunkText": str}, ...]. Returns updated count."""
        try:
            async with httpx.AsyncClient(timeout=self.timeout, verify=self.verify_ssl) as client:
                resp = await client.post(
                    f"{self.base_url}/api/UploadDocument/UpdateBulkChunkText",
                    json={"qdrantDocId": qdrant_doc_id, "chunks": chunks},
                    headers={"X-Internal-Api-Key": self.api_key},
                )
                resp.raise_for_status()
                body = resp.json()
        except (httpx.TimeoutException, httpx.HTTPStatusError, httpx.RequestError) as e:
            logger.error("update_bulk_chunk_text failed: %s", e)
            raise ProviderError(f"Failed to bulk-update chunk text: {e}") from e

        if body.get("result") != 1:
            raise ProviderError(f"update_bulk_chunk_text business failure: {body.get('error_value')}")

        return body["result_value"]["updatedCount"]

    async def get_pending_chunks_by_document(self, qdrant_doc_id: str) -> list[dict]:
        try:
            async with httpx.AsyncClient(timeout=self.timeout, verify=self.verify_ssl) as client:
                resp = await client.post(
                    f"{self.base_url}/api/UploadDocument/GetPendingChunksByDocument",
                    json={"qdrantDocId": qdrant_doc_id},
                    headers={"X-Internal-Api-Key": self.api_key},
                )
                resp.raise_for_status()
                body = resp.json()
        except (httpx.TimeoutException, httpx.HTTPStatusError, httpx.RequestError) as e:
            logger.error("get_pending_chunks_by_document failed for doc_id=%s: %s", qdrant_doc_id, e)
            raise ProviderError(f"Failed to fetch pending chunks: {e}") from e

        if body.get("result") != 1:
            raise ProviderError(f"get_pending_chunks_by_document business failure: {body.get('error_value')}")

        return body["result_value"] or []