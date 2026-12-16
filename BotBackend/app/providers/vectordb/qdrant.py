"""Real Qdrant adapter. Single collection, workspace_id payload filter (Qdrant's
recommended multitenancy pattern). Selected with VECTORDB_PROVIDER=qdrant."""
import logging
import uuid

from qdrant_client import models

from app.config import settings
from app.core.qdrant_client import get_qdrant_client
from app.core.exceptions import ProviderError
from app.providers.vectordb.base import VectorDB

logger = logging.getLogger(__name__)

class QdrantVectorDB(VectorDB):
    def __init__(self) -> None:
        self._client = get_qdrant_client()
        self._collection = settings.QDRANT_COLLECTION_NAME
        self._ready = False

    async def _ensure_collection(self) -> None:
        if self._ready:
            return
        try:
            if not await self._client.collection_exists(self._collection):
                await self._client.create_collection(
                    collection_name=self._collection,
                    vectors_config=models.VectorParams(size=settings.EMBEDDING_DIM,
                                                       distance=models.Distance.COSINE))
                await self._client.create_payload_index(
                    collection_name=self._collection, field_name="workspace_id",
                    field_schema=models.KeywordIndexParams(
                        type=models.KeywordIndexType.KEYWORD, is_tenant=True))
            self._ready = True
                    
        except Exception as exc:   
            logger.error("Qdrant collection setup failed", extra={"collection": self._collection}, exc_info=True)
            raise ProviderError(f"Qdrant unavailable: {exc}") from exc
        
        

    async def upsert(self, *, workspace_id: str, doc_id: str,
                     texts: list[str], vectors: list[list[float]]) -> None:
        await self._ensure_collection()
        try:
            points = [models.PointStruct(id=uuid.uuid4().hex, vector=vec,
                                                 payload={"workspace_id": workspace_id,
                                                          "doc_id": doc_id, "text": text})
                              for text, vec in zip(texts, vectors)]
            await self._client.upsert(collection_name=self._collection, points=points)
        except Exception as exc:
            logger.error("Qdrant upsert failed", extra={"workspace_id": workspace_id, "doc_id": doc_id}, exc_info=True)
            raise ProviderError(f"Qdrant upsert failed: {exc}") from exc
            
        

    async def search(self, *, workspace_id: str, vector: list[float],
                     top_k: int) -> list[dict]:
        await self._ensure_collection()
        try:
            res = await self._client.query_points(
                        collection_name=self._collection, query=vector, limit=top_k,
                        query_filter=models.Filter(must=[models.FieldCondition(
                            key="workspace_id", match=models.MatchValue(value=workspace_id))]))
            return [{"id": str(p.id), "text": p.payload["text"], "score": p.score}
                            for p in res.points]
        except Exception as exc:
            logger.error("Qdrant search failed", extra={"workspace_id": workspace_id}, exc_info=True)
            raise ProviderError(f"Qdrant search failed: {exc}") from exc 
        
        

    async def purge_document(self, *, workspace_id: str, doc_id: str) -> None:
        await self._client.delete(collection_name=self._collection,
            points_selector=models.Filter(must=[
                models.FieldCondition(key="workspace_id", match=models.MatchValue(value=workspace_id)),
                models.FieldCondition(key="doc_id", match=models.MatchValue(value=doc_id))]))
