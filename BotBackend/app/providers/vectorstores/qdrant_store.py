from __future__ import annotations

import logging
import uuid
from functools import lru_cache
from qdrant_client import AsyncQdrantClient, models
from app.config import settings
from app.core.qdrant_client import get_qdrant_client

logger = logging.getLogger(__name__)

DENSE_VECTOR_NAME = "dense"
SPARSE_VECTOR_NAME = "sparse"


def _sparse_from_lexical_weights(weights: dict) -> models.SparseVector:
    """
    BGE-M3 lexical_weights come back as {token_id_str: weight}. Qdrant's
    sparse vector format wants parallel indices/values arrays.
    """
    if not weights:
        return models.SparseVector(indices=[], values=[])
    indices = [int(token_id) for token_id in weights.keys()]
    values = [float(w) for w in weights.values()]
    return models.SparseVector(indices=indices, values=values)


class QdrantStore:
    """
    One collection holds two kinds of points:
      - "chunk" points: one per document chunk, vector = embedding of the
        chunk's own text. Point ID == the chunk's own uuid (chunk.id).
      - "question" points: one per LLM-generated retrieval question, vector
        = embedding of the question text. Payload carries chunk_id so a
        question hit resolves back to its parent chunk.
    """
    def __init__(self, collection_name: str | None = None, dense_dim: int | None = None):
        self.collection_name = collection_name or settings.QDRANT_COLLECTION_NAME
        self.dense_dim = dense_dim or getattr(settings, "QDRANT_VECTOR_SIZE", getattr(settings, "EMBEDDING_DENSE_DIM", 1024))
        logger.info(
            "Initializing QdrantStore | collection=%s | dense_dim=%s",
            self.collection_name,
            self.dense_dim,
        )
        self.client = get_qdrant_client()

    async def is_healthy(self) -> bool:
        """
        Lightweight connectivity probe — same idiom as the /health/ready
        qdrant check (get_collections()), but reuses this store's own
        already-open client instead of spinning up a throwaway one.
        """
        try:
            await self.client.get_collections()
            return True
        except Exception as e:
            logger.error("Qdrant health check failed: %s", e)
            return False

    async def hard_delete_by_doc_id(self, doc_id: str) -> None:
        """
        Physically removes every point (chunk + question) for a document,
        unlike soft_delete_by_doc_id which only flips is_deleted. Used for
        permanent delete, where the caller has already decided there's no
        going back — idempotent, safe to call on a doc_id with no points.
        """
        await self.client.delete(
            collection_name=self.collection_name,
            points_selector=models.FilterSelector(
                filter=models.Filter(
                    must=[
                        models.FieldCondition(key="doc_id", match=models.MatchValue(value=doc_id)),
                    ]
                )
            ),
        )
        logger.warning("Hard-deleted all points for doc_id=%r in %r", doc_id, self.collection_name)

    async def soft_delete_by_doc_id(self, doc_id: str) -> None:
        """
        Soft-deletes every point (chunk + question) for a document by flipping
        is_deleted to true via set_payload, instead of physically removing the
        points. Qdrant has no native soft-delete concept, so this is a payload
        update filtered by doc_id — idempotent, safe to call repeatedly (used
        both by the initial delete and by the retry-delete endpoint).
        """
        await self.client.set_payload(
            collection_name=self.collection_name,
            payload={"is_deleted": True},
            points=models.Filter(
                must=[
                    models.FieldCondition(key="doc_id", match=models.MatchValue(value=doc_id)),
                ]
            ),
        )
        logger.info("Soft-deleted all points for doc_id=%r in %r", doc_id, self.collection_name)

    async def restore_by_doc_id(self, doc_id: str) -> None:
        """
        Restores every point (chunk + question) for a document by flipping
        is_deleted back to false via set_payload — the inverse of
        soft_delete_by_doc_id. Idempotent, safe to call repeatedly (used
        both by the initial restore and by the retry-restore endpoint).
        """
        await self.client.set_payload(
            collection_name=self.collection_name,
            payload={"is_deleted": False},
            points=models.Filter(
                must=[
                    models.FieldCondition(key="doc_id", match=models.MatchValue(value=doc_id)),
                ]
            ),
        )
        logger.info("Restored all points for doc_id=%r in %r", doc_id, self.collection_name)

    async def delete_collection(self) -> None:
        """
        Drops the entire collection (all documents, all points). Destructive
        — intended for admin/dev use only, e.g. resetting a test environment.
        """
        if await self.client.collection_exists(self.collection_name):
            await self.client.delete_collection(self.collection_name)
            logger.warning("Deleted entire Qdrant collection %r", self.collection_name)
        else:
            logger.info("Collection %r does not exist, nothing to delete", self.collection_name)

    async def get_all_points(self, collection_name: str | None = None) -> list[models.Record]:
        """
        Fetches every point (chunk + question types, across ALL documents)
        in the given collection — payload only, no vectors. Paginates
        internally via scroll so large collections are fully retrieved.
        Returns an empty list if the collection doesn't exist (e.g. no
        documents have ever been ingested), instead of letting Qdrant's
        404 propagate as an unexpected 500.
        """
        target_collection = collection_name or self.collection_name

        if not await self.client.collection_exists(target_collection):
            logger.info("Collection %r does not exist — returning empty result.", target_collection)
            return []

        all_points: list[models.Record] = []
        offset = None
        logger.info("Fetching all points from collection=%s", target_collection)

        while True:
            points, next_offset = await self.client.scroll(
                collection_name=target_collection,
                limit=200,
                offset=offset,
                with_payload=True,
                with_vectors=False,   # embeddings excluded at the query level
            )
            all_points.extend(points)
            if next_offset is None:
                break
            offset = next_offset

            logger.info(
                "Fetched %d total points from collection=%s",
                len(all_points),
                target_collection,
            )

        return all_points

    async def get_points_by_doc_id(self, doc_id: str) -> list[models.Record]:
            """
            Fetches every point (chunk + question types) for a document, with
            payload only — no vectors, since embeddings aren't useful to a
            human viewing this data and would bloat the response.
            Uses scroll with pagination internally so large documents (many
            chunks/questions) are fully retrieved, not just the first page.
            """
            all_points: list[models.Record] = []
            offset = None
            logger.info(
                "Fetching points for doc_id=%s",
                doc_id,
            )

            while True:
                points, next_offset = await self.client.scroll(
                    collection_name=self.collection_name,
                    scroll_filter=models.Filter(
                        must=[models.FieldCondition(key="doc_id", match=models.MatchValue(value=doc_id))]
                    ),
                    limit=100,
                    offset=offset,
                    with_payload=True,
                    with_vectors=False,   # <-- embeddings excluded at the query level
                )
                all_points.extend(points)
                if next_offset is None:
                    break
                offset = next_offset

                logger.info(
                    "Fetched %d points for doc_id=%s",
                    len(all_points),
                    doc_id,
                )

            return all_points

    async def ensure_collection(self) -> None:

        logger.info(
            "Checking collection=%s",
            self.collection_name,
        )
        if await self.client.collection_exists(self.collection_name):
            logger.info("Collection %r already exists", self.collection_name)
            return
        await self.client.create_collection(
            collection_name=self.collection_name,
            vectors_config={
                DENSE_VECTOR_NAME: models.VectorParams(
                    size=self.dense_dim, distance=models.Distance.COSINE
                ),
            },
            sparse_vectors_config={
                SPARSE_VECTOR_NAME: models.SparseVectorParams(),
            },
        )
        logger.info("Created Qdrant collection %r", self.collection_name)

    async def delete_questions_by_chunk_id(self, chunk_id: str) -> None:
        """
        Deletes only the question-type points for a specific chunk. Used
        only from the edit-chunk flow, right before re-embedding, so stale
        questions (from the old chunk text) don't linger.
        """
        await self.client.delete(
            collection_name=self.collection_name,
            points_selector=models.FilterSelector(
                filter=models.Filter(
                    must=[
                        models.FieldCondition(key="type", match=models.MatchValue(value="question")),
                        models.FieldCondition(key="parent_chunk_id", match=models.MatchValue(value=chunk_id)),
                    ]
                )
            ),
        )

    @staticmethod
    def new_id() -> str:
        return str(uuid.uuid4())

    def _make_point(self, point_id: str, dense_vector: list[float], sparse_weights: dict, payload: dict) -> models.PointStruct:
        return models.PointStruct(
            id=point_id,
            vector={
                DENSE_VECTOR_NAME: dense_vector,
                SPARSE_VECTOR_NAME: _sparse_from_lexical_weights(sparse_weights),
            },
            payload={**payload, "is_deleted": False},
        )

    async def upsert_points(self, points: list[models.PointStruct]) -> None:
        if not points:
            logger.warning("No points supplied for upsert.")
            return

        logger.info(
        "Upserting %d points into collection=%s",
        len(points),
        self.collection_name,
        )
        await self.client.upsert(collection_name=self.collection_name, points=points)

        logger.info(
        "Successfully upserted %d points",
        len(points),

        )


    def build_chunk_point(
        self, chunk_id: str, doc_id: str, chunk_serial_no: int, text: str,
        dense_vector: list[float], sparse_weights: dict,
        page_start: int, page_end: int, word_count: int,
    ) -> models.PointStruct:
        logger.debug(
            "Building chunk point | chunk_id=%s | doc_id=%s | serial=%d",
            chunk_id,
            doc_id,
            chunk_serial_no,
        )
        return self._make_point(
            point_id=chunk_id,
            dense_vector=dense_vector,
            sparse_weights=sparse_weights,
            payload={
                "type": "chunk",
                "doc_id": doc_id,
                "chunk_id": chunk_id,
                "chunk_serial_no": chunk_serial_no,
                "text": text,
                "page_start": page_start,
                "page_end": page_end,
                "word_count": word_count,
            },
        )

    def build_question_point(
        self, doc_id: str, parent_chunk_id: str, parent_chunk_serial_no: int, question: str,
        dense_vector: list[float], sparse_weights: dict,
        page_start: int, page_end: int,
    ) -> models.PointStruct:
        logger.debug(
            "Building question point | parent_chunk=%s",
            parent_chunk_id,
        )
        return self._make_point(
            point_id=self.new_id(),
            dense_vector=dense_vector,
            sparse_weights=sparse_weights,
            payload={
                "type": "question",
                "doc_id": doc_id,
                "parent_chunk_id": parent_chunk_id,
                "parent_chunk_serial_no": parent_chunk_serial_no,
                "question": question,
                "page_start": page_start,
                "page_end": page_end,
            },
        )


@lru_cache(maxsize=1)
def make_qdrant_store() -> QdrantStore:
    """Process-wide singleton — avoids opening a fresh AsyncQdrantClient
    connection on every DocumentService construction."""
    return QdrantStore()

    