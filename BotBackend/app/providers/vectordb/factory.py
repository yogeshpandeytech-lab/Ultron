from app.config import settings
from app.providers.vectordb.base import VectorDB
from app.providers.vectordb.memory import MemoryVectorDB


def make_vectordb() -> VectorDB:
    match settings.VECTORDB_PROVIDER:
        case "memory":
            return MemoryVectorDB()
        case "qdrant":
            from app.providers.vectordb.qdrant import QdrantVectorDB
            return QdrantVectorDB()
        case other:
            raise ValueError(f"Unknown VECTORDB_PROVIDER: {other}")
