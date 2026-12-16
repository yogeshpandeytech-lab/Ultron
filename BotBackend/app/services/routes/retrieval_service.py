"""Hybrid retrieval. Today: vector-only against the configured vectordb.
Growth path (same signature): add BM25 + RRF fusion 1/(60+r1)+1/(60+r2) + reranker."""
import logging
from dataclasses import dataclass

from app.config import settings
from app.providers.embeddings.base import Embedder
from app.providers.vectordb.base import VectorDB


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    text: str
    score: float


class RetrievalService:
    def __init__(self, embedder: Embedder, vectordb: VectorDB) -> None:
        self._embedder = embedder
        self._vectordb = vectordb

    async def index(self, *, workspace_id: str, doc_id: str, texts: list[str]) -> int:
        vectors = await self._embedder.embed(texts)
        await self._vectordb.upsert(workspace_id=workspace_id, doc_id=doc_id,
                                    texts=texts, vectors=vectors)
        return len(texts)

    async def search(self, *, workspace_id: str, query: str,
                     top_k: int | None = None) -> list[Chunk]:
        qvec = (await self._embedder.embed([query]))[0]
        hits = await self._vectordb.search(workspace_id=workspace_id, vector=qvec,
                                           top_k=top_k or settings.RETRIEVAL_TOP_K)
        return [Chunk(chunk_id=h["id"], text=h["text"], score=h["score"]) for h in hits]
