"""In-memory cosine search, workspace-scoped. Swap: VECTORDB_PROVIDER=qdrant."""
import uuid

from app.providers.vectordb.base import VectorDB

_STORE: list[dict] = []


class MemoryVectorDB(VectorDB):
    async def upsert(self, *, workspace_id: str, doc_id: str,
                     texts: list[str], vectors: list[list[float]]) -> None:
        for text, vec in zip(texts, vectors):
            _STORE.append({"id": uuid.uuid4().hex[:8], "workspace_id": workspace_id,
                           "doc_id": doc_id, "text": text, "vector": vec})

    async def search(self, *, workspace_id: str, vector: list[float],
                     top_k: int) -> list[dict]:
        def cos(a: list[float], b: list[float]) -> float:
            return sum(x * y for x, y in zip(a, b))
        hits = [{"id": r["id"], "text": r["text"], "score": cos(vector, r["vector"])}
                for r in _STORE if r["workspace_id"] == workspace_id]     # tenancy filter
        return sorted(hits, key=lambda h: -h["score"])[:top_k]
