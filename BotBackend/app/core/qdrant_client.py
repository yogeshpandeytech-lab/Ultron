import logging
from qdrant_client import AsyncQdrantClient
from app.config import settings

logger = logging.getLogger(__name__)

_client: AsyncQdrantClient | None = None


def get_qdrant_client() -> AsyncQdrantClient:
    """
    Returns a singleton AsyncQdrantClient instance.
    Defaults to embedded local on-disk mode (path=data/qdrant).
    Uses remote network endpoint (url/api_key) only when QDRANT_URL is explicitly set and non-empty.
    """
    global _client
    if _client is None:
        try:
            if getattr(settings, "QDRANT_URL", None) and settings.QDRANT_URL.strip():
                api_key = settings.QDRANT_API_KEY if settings.QDRANT_API_KEY else None
                _client = AsyncQdrantClient(url=settings.QDRANT_URL, api_key=api_key, timeout=5.0)
                logger.info("Qdrant client initialized (network mode): %s", settings.QDRANT_URL)
            else:
                qdrant_path = getattr(settings, "QDRANT_PATH", "data/qdrant")
                _client = AsyncQdrantClient(path=qdrant_path)
                logger.info("Qdrant client initialized (embedded local mode): path=%s", qdrant_path)
        except Exception as exc:
            logger.critical("Failed to initialize Qdrant client", exc_info=True)
            raise RuntimeError(f"Qdrant client initialization failed: {exc}") from exc    
    return _client


async def close_qdrant_client() -> None:
    """Call this in lifespan shutdown to close the connection cleanly."""
    global _client
    if _client is not None:
        await _client.close()
        _client = None
        logger.info("Qdrant client closed")
