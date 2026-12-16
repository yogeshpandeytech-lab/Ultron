# app/core/reranker_model.py
import asyncio
import torch
from sentence_transformers import CrossEncoder
from app.schemas.chat import RetrievedChunk

class Reranker:
    def __init__(self, model_name: str = "BAAI/bge-reranker-v2-m3"):
        device = "cuda" if torch.cuda.is_available() else "cpu"
        self.model = CrossEncoder(model_name, device=device, max_length=1024)
        print(f"Reranker loaded on {device}")

    def _rerank_sync(self, query: str, chunks: list[RetrievedChunk]) -> list[RetrievedChunk]:
        pairs = [[query, c.text or ""] for c in chunks]
        scores = self.model.predict(pairs, batch_size=16, show_progress_bar=False)
        for chunk, score in zip(chunks, scores):
            chunk.score = float(score)
        return sorted(chunks, key=lambda c: c.score, reverse=True)

    async def rerank(self, query: str, chunks: list[RetrievedChunk], top_k: int) -> list[RetrievedChunk]:
        if not chunks:
            return []
        reranked = await asyncio.to_thread(self._rerank_sync, query, chunks)
        return reranked[:top_k]


_reranker: Reranker | None = None

def get_reranker() -> Reranker:
    global _reranker
    if _reranker is None:
        _reranker = Reranker()  # loads model once
    return _reranker