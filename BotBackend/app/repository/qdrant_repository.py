import logging
logger = logging.getLogger(__name__)
# app/repository/qdrant_repository.py
from qdrant_client import models
from app.core.qdrant_client import get_qdrant_client
from app.config import settings
from app.schemas.chat import RetrievedChunk 

PAYLOAD_FIELDS = [
    "doc_id", "type", "text", "question",
    "chunk_id", "chunk_serial_no",
    "parent_chunk_id", "parent_chunk_serial_no",
    "page_start", "page_end",
]

# Excludes soft-deleted points. A missing is_deleted key (points ingested
# before this field existed) never matches match=True, so old points pass
# through unaffected.
NOT_DELETED_FILTER = models.Filter(
    must_not=[models.FieldCondition(key="is_deleted", match=models.MatchValue(value=True))]
)


class QdrantRepository:
    def __init__(self, collection_name: str = settings.QDRANT_COLLECTION_NAME):
        self.client = get_qdrant_client()
        self.collection_name = collection_name

    async def search(
        self,
        dense_vector: list[float],
        sparse_indices: list[int],
        sparse_values: list[float],
        limit: int = 20,
        prefetch_limit: int = 80,
    ) -> list[models.ScoredPoint]:
        """Single entry point — routes to dense-only or RRF hybrid based on settings.SEARCH_MODE with graceful fallback."""
        try:
            if settings.SEARCH_MODE == "dense":
                return await self._search_dense(dense_vector, limit)
            return await self._search_rrf(dense_vector, sparse_indices, sparse_values, limit, prefetch_limit)
        except Exception as exc:
            logger.warning("Qdrant vector search failed (remote unreachable or error): %s. Falling back to direct response.", exc)
            return []


    async def _search_dense(self, dense_vector: list[float], limit: int) -> list[models.ScoredPoint]:
        results = await self.client.query_points(
            collection_name=self.collection_name,
            query=dense_vector,
            using="dense",
            limit=limit,
            query_filter=NOT_DELETED_FILTER,
            with_payload=models.PayloadSelectorInclude(include=PAYLOAD_FIELDS),
            with_vectors=False,
        )
        return results.points

    async def _search_rrf(
        self,
        dense_vector: list[float],
        sparse_indices: list[int],
        sparse_values: list[float],
        limit: int,
        prefetch_limit: int,
    ) -> list[models.ScoredPoint]:
        results = await self.client.query_points(
            collection_name=self.collection_name,
            prefetch=[
                models.Prefetch(query=dense_vector, using="dense", limit=prefetch_limit, filter=NOT_DELETED_FILTER),
                models.Prefetch(
                    query=models.SparseVector(indices=sparse_indices, values=sparse_values),
                    using="sparse",
                    limit=prefetch_limit,
                    filter=NOT_DELETED_FILTER,
                ),
            ],
            query=models.FusionQuery(fusion=models.Fusion.RRF),
            limit=limit,
            query_filter=NOT_DELETED_FILTER,
            with_payload=models.PayloadSelectorInclude(include=PAYLOAD_FIELDS),
            with_vectors=False,
        )
        return results.points


    #get chunk by ids
    async def get_chunks_by_ids(self, chunk_ids: list[str]) -> list[models.Record]:
        """Fetch the actual parent chunk points (with text) by their chunk_id."""
        if not chunk_ids:
            return []

        try:
            results = await self.client.scroll(
                collection_name=self.collection_name,
                scroll_filter=models.Filter(
                    must=[
                        models.FieldCondition(key="type", match=models.MatchValue(value="chunk")),
                        models.FieldCondition(key="chunk_id", match=models.MatchAny(any=chunk_ids)),
                    ],
                    must_not=NOT_DELETED_FILTER.must_not,
                ),
                limit=len(chunk_ids),
                with_payload=models.PayloadSelectorInclude(
                    include=["doc_id", "chunk_id", "chunk_serial_no", "text", "page_start", "page_end", "word_count"]
                ),
                with_vectors=False,
            )
            return results[0]
        except Exception as exc:
            logger.warning("get_chunks_by_ids failed: %s", exc)
            return []  # scroll returns (points, next_page_offset)


    # get chunks by serial numbers (scoped to a document)
    async def get_chunks_by_doc_serial_pairs(
        self, pairs: list[tuple[str, int]]
    ) -> list[models.Record]:
        """Fetch parent chunk points by (doc_id, chunk_serial_no) pairs."""
        if not pairs:
            return []

        should_conditions = [
            models.Filter(
                must=[
                    models.FieldCondition(key="doc_id", match=models.MatchValue(value=doc_id)),
                    models.FieldCondition(key="chunk_serial_no", match=models.MatchValue(value=serial_no)),
                ]
            )
            for doc_id, serial_no in pairs
        ]

        results = await self.client.scroll(
            collection_name=self.collection_name,
            scroll_filter=models.Filter(
                must=[models.FieldCondition(key="type", match=models.MatchValue(value="chunk"))],
                must_not=NOT_DELETED_FILTER.must_not,
                min_should=models.MinShould(
                    conditions=should_conditions,
                    min_count=1,
                ),
            ),
            limit=len(pairs),
            with_payload=models.PayloadSelectorInclude(
                include=["doc_id", "chunk_id", "chunk_serial_no", "text", "page_start", "page_end", "word_count"]
            ),
            with_vectors=False,
        )
        return [self._record_to_retrieved_chunk(r) for r in results[0]]

    async def get_neighbor_chunks_by_serial_no(
        self,
        doc_id: str,
        serial_no: int | None,
        window: int = 1,
    ) -> list[RetrievedChunk]:
        """Fetch immediate neighboring chunks (serial_no ± window) for a document chunk."""
        if not doc_id or serial_no is None or window < 1:
            return []
        try:
            center = int(serial_no)
        except (TypeError, ValueError):
            return []
        pairs = [
            (str(doc_id), s)
            for s in range(max(0, center - window), center + window + 1)
            if s != center
        ]
        if not pairs:
            return []
        return await self.get_chunks_by_doc_serial_pairs(pairs)



    # app/repository/qdrant_repository.py
    def _record_to_retrieved_chunk(self, record: models.Record) -> RetrievedChunk:
        """Convert a raw Qdrant Record (payload dict) into a RetrievedChunk."""
        payload = record.payload or {}
        return RetrievedChunk(
            chunk_id=str(record.id),
            doc_id=payload.get("doc_id"),
            chunk_serial_no=payload.get("chunk_serial_no"),
            text=payload.get("text"),
            page_start=payload.get("page_start"),
            page_end=payload.get("page_end"),
            word_count=payload.get("word_count"),
            score=None,  # neighbor chunks weren't reranked, no score to assign
        )