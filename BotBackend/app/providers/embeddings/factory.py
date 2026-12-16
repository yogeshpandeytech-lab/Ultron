from app.config import settings
from app.providers.embeddings.base import Embedder
from app.providers.embeddings.dummy import DummyEmbedder
from app.providers.embeddings.bge_m3 import BGEM3EmbeddingProvider
from functools import lru_cache


@lru_cache(maxsize=1)
def make_embedder() -> Embedder:
    match settings.EMBEDDING_PROVIDER:
        case "dummy":
            return DummyEmbedder()
        case "bge_m3":
            return make_bge_m3_embedder()
        case other:
            raise ValueError(f"Unknown EMBEDDING_PROVIDER: {other}")


@lru_cache(maxsize=1)
def make_bge_m3_embedder() -> BGEM3EmbeddingProvider:
    """Process-wide singleton — loading BGE-M3 weights is expensive and must
    happen once, not on every DocumentService construction."""
    return BGEM3EmbeddingProvider()