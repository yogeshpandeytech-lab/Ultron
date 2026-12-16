import redis.asyncio as redis

from app.config import settings


def _key(cache_hash: str) -> str:
    return f"gemini:cache:{cache_hash}"


def _token_count_key(cache_hash: str) -> str:
    return f"gemini:cache-token-count:{cache_hash}"


class RedisGeminiCacheStore:

    def __init__(self, client: redis.Redis | None = None):
        self._r = client or redis.from_url(
            settings.REDIS_URL,
            decode_responses=True,
        )

    async def get(self, cache_hash: str) -> str | None:
        return await self._r.get(_key(cache_hash))

    async def save(
        self,
        cache_hash: str,
        cache_id: str,
    ) -> None:

        await self._r.set(
            _key(cache_hash),
            cache_id,
            ex=settings.GEMINI_CACHE_TTL_SECONDS,
        )

    async def get_token_count(self, cache_hash: str) -> int | None:
        value = await self._r.get(_token_count_key(cache_hash))
        if value is None:
            return None

        try:
            token_count = int(value)
        except (TypeError, ValueError):
            return None

        return token_count if token_count >= 0 else None

    async def save_token_count(self, cache_hash: str, token_count: int) -> None:
        await self._r.set(
            _token_count_key(cache_hash),
            str(token_count),
            ex=settings.GEMINI_CACHE_TTL_SECONDS,
        )

    async def delete(self, cache_hash: str) -> None:
        await self._r.delete(_key(cache_hash), _token_count_key(cache_hash))
