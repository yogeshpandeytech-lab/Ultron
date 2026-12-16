import logging
from urllib.parse import urlparse

import redis.asyncio as redis
from app.config import settings  # adjust import to your actual settings module

logger = logging.getLogger(__name__)
_redis_pool: redis.Redis | None = None


def _safe_redis_target(url: str) -> str:
    parsed = urlparse(url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 6379
    db = parsed.path or "/0"
    return f"{parsed.scheme or 'redis'}://{host}:{port}{db}"


def get_redis() -> redis.Redis:
    global _redis_pool
    if _redis_pool is None:
        _redis_pool = redis.from_url(
            settings.REDIS_URL,          # e.g. "redis://localhost:6379/0"
            decode_responses=True,       # so you get str back, not bytes
            max_connections=20,
            socket_connect_timeout=5.0,
            socket_timeout=5.0,
        )
        logger.info(
            "Redis connection pool created",
            extra={"target": _safe_redis_target(settings.REDIS_URL), "max_connections": 20},
        )
    return _redis_pool