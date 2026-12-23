import logging
import asyncio

from app.schemas.chat import RetrievedChunk
from app.providers.embeddings.bge_m3 import BGEM3EmbeddingProvider
from app.repository.qdrant_repository import QdrantRepository
from app.config import settings

logger = logging.getLogger(__name__)


class RetrievalService:
    def __init__(self, embedder: BGEM3EmbeddingProvider, qdrant_repo: QdrantRepository):
        self.embedder = embedder
        self.qdrant_repo = qdrant_repo

    async def retrieve(self, queries: list[str] | str) -> list[dict]:
        if isinstance(queries, str):
            queries = [queries]
        try:
            results = await asyncio.gather(*[self._search_one(q) for q in queries])
        except Exception as exc:
            logger.warning("Qdrant retrieval encountered error, falling back gracefully: %s", exc)
            return []
        all_points = []
        for points in results:
            all_points.extend(points)

        deduped = self._dedupe_and_sort(all_points)
        if not deduped:
            return []

        chunk_ids = [d["chunk_id"] for d in deduped]
        chunk_records = await self.qdrant_repo.get_chunks_by_ids(chunk_ids)

        # chunk_id -> full payload (text, word_count, etc.)
        chunk_by_id = {r.payload["chunk_id"]: r.payload for r in chunk_records}

        final = []
        for d in deduped:
            payload = chunk_by_id.get(d["chunk_id"])
            if not payload:
                continue  # chunk point missing/deleted — skip defensively
            final.append(RetrievedChunk(
                chunk_id=d["chunk_id"],
                doc_id=payload.get("doc_id"),
                chunk_serial_no=payload.get("chunk_serial_no"),
                text=payload.get("text"),
                page_start=payload.get("page_start"),
                page_end=payload.get("page_end"),
                word_count=payload.get("word_count"),
                score=d["score"],
            ))

        return final

    async def _search_one(self, q: str) -> list:
        # Offload synchronous model inference to thread pool
        embedding = await asyncio.to_thread(self.embedder.embed_query, q)
        lexical_weights = embedding.get("sparse", {})

        points = await self.qdrant_repo.search(
            dense_vector=embedding.get("dense", []),
            sparse_indices=[int(k) for k in lexical_weights.keys()],
            sparse_values=list(lexical_weights.values()),
            limit=settings.RETRIEVAL_TOP_K_LIMIT,
            prefetch_limit=settings.PREFETCH_LIMIT
        )
        logger.debug("Retrieved %d points", len(points))  # never the query text
        return points

    def _dedupe_and_sort(self, points) -> list[dict]:
        """Dedupe by parent_chunk_id — multiple question-points
        can map to the same underlying chunk."""
        seen: dict[str, dict] = {}
        for p in points:
            chunk_id = p.payload.get("parent_chunk_id")
            if not chunk_id:
                continue  # skip malformed points defensively
            if chunk_id not in seen or p.score > seen[chunk_id]["score"]:
                seen[chunk_id] = {
                    "chunk_id": chunk_id,
                    "chunk_serial_no": p.payload.get("parent_chunk_serial_no"),
                    "doc_id": p.payload.get("doc_id"),
                    "page_start": p.payload.get("page_start"),
                    "page_end": p.payload.get("page_end"),
                    "score": p.score,
                }
        return sorted(seen.values(), key=lambda x: x["score"], reverse=True)
