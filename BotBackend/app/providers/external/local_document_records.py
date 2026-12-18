from __future__ import annotations

import logging
from typing import Any

import httpx

from app.core.exceptions import ProviderError, ValidationError
from app.providers.vectorstores.qdrant_store import QdrantStore

logger = logging.getLogger(__name__)


class LocalDocumentRecords:
    """
    Stands in for DotNetDocumentClient when no .NET document server is configured.

    On a standalone PC the local vector store is the only copy of a document, so there is no
    second record to update: the "mark" calls do nothing and chunk details are read from Qdrant.
    """

    def __init__(self, vector_store: QdrantStore) -> None:
        self._vector_store = vector_store

    async def _chunks(self) -> list[dict]:
        try:
            points = await self._vector_store.get_all_points()
        except Exception as exc:
            raise ProviderError(f"The local document store could not be read: {exc}") from exc
        payloads = [p.payload or {} for p in points]
        return [
            {
                "qdrantChunkId": p["chunk_id"],
                "qdrantDocId": p.get("doc_id"),
                "chunkText": p.get("text") or "",
                "serialNumber": p.get("chunk_serial_no"),
                "pageStart": p.get("page_start"),
                "pageEnd": p.get("page_end"),
            }
            for p in payloads
            if p.get("type") == "chunk" and p.get("chunk_id")
        ]

    async def _require_document(self, doc_id: str) -> None:
        if not await self.get_chunks_by_document(doc_id):
            raise ValidationError("Document not found.")

    async def delete_document(self, qdrant_doc_id: str) -> None:
        await self._require_document(qdrant_doc_id)

    async def restore_document(self, qdrant_doc_id: str) -> None:
        await self._require_document(qdrant_doc_id)

    async def get_chunks_by_document(self, qdrant_doc_id: str) -> list[dict]:
        return [c for c in await self._chunks() if c["qdrantDocId"] == qdrant_doc_id]

    async def get_single_chunk(self, qdrant_chunk_id: str) -> dict:
        found = await self.get_chunks_by_ids([qdrant_chunk_id])
        if not found:
            raise ValidationError("Chunk not found.")
        return found[0]

    async def get_chunks_by_ids(self, chunk_ids: list[str]) -> list[dict]:
        wanted = set(chunk_ids)
        return [c for c in await self._chunks() if c["qdrantChunkId"] in wanted]

    async def get_pending_chunks_by_document(self, qdrant_doc_id: str) -> list[dict]:
        return []  # A chunk is either in the local store (complete) or was never saved.

    async def ingest_document_with_chunks(self, qdrant_doc_id: str, doc_name: str, chunks: list[dict]) -> dict:
        return {}

    async def permanently_delete_document(self, qdrant_doc_id: str) -> None:
        return None

    async def mark_document_completed(self, qdrant_doc_id: str) -> None:
        return None

    async def mark_doc_deleted_status(self, qdrant_doc_id: str) -> None:
        return None

    async def mark_document_edit_completed(self, qdrant_doc_id: str) -> None:
        return None

    async def mark_chunk_completed(self, qdrant_chunk_id: str) -> None:
        return None

    async def update_chunk_text(self, qdrant_chunk_id: str, chunk_text: str) -> None:
        return None

    async def update_bulk_chunk_text(self, qdrant_doc_id: str, chunks: list[dict]) -> int:
        return len(chunks)


class DotNetWithLocalFallback:
    """Uses the .NET records server, and the local store whenever that server cannot be reached.

    Upload already carries on without the server, so a document added while it was down
    must still be deletable, restorable and editable while it is down.
    """

    def __init__(self, dotnet_client: Any, local: LocalDocumentRecords) -> None:
        self._dotnet = dotnet_client
        self._local = local

    def __getattr__(self, name: str) -> Any:
        remote = getattr(self._dotnet, name)
        if not callable(remote):
            return remote

        async def call(*args: Any, **kwargs: Any) -> Any:
            try:
                return await remote(*args, **kwargs)
            except ProviderError as exc:
                if not isinstance(exc.__cause__, httpx.RequestError):
                    raise
                logger.warning(".NET records server unreachable for %s; using the local store instead.", name)
                return await getattr(self._local, name)(*args, **kwargs)

        return call
