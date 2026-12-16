from app.providers.embeddings.bge_m3 import BGEM3EmbeddingProvider
import logging 

logger = logging.getLogger(__name__)

_embedder: BGEM3EmbeddingProvider | None = None


def get_embedder() -> BGEM3EmbeddingProvider:
    global _embedder
    if _embedder is None:
        _embedder = BGEM3EmbeddingProvider()   # loads model once
        logger.info("Embedding model initialized", extra={"model": "BGEM3"})
    return _embedder