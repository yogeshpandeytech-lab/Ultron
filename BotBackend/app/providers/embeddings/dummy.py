"""Deterministic toy embeddings — good enough to make search rank sanely in dev."""
import hashlib
import math

from app.providers.embeddings.base import Embedder


class DummyEmbedder(Embedder):
    DIM = 64

    async def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for t in texts:
            vec = [0.0] * self.DIM
            for token in t.lower().split():
                h = int(hashlib.md5(token.encode()).hexdigest(), 16)
                vec[h % self.DIM] += 1.0
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            out.append([v / norm for v in vec])
        return out
