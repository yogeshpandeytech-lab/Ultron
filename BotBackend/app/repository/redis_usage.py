"""Redis-backed monthly usage counters — shared across all API workers."""
import redis.asyncio as redis

from app.config import settings


class RedisUsageStore:
    def __init__(self, client: redis.Redis | None = None) -> None:
        self._r = client or redis.from_url(settings.REDIS_URL, decode_responses=True)

    @staticmethod
    def _key(workspace_id: str, period: str) -> str:
        return f"usage:{workspace_id}:{period}"

    async def increment(self, workspace_id: str, period: str) -> int:
        k = self._key(workspace_id, period)
        n = await self._r.incr(k)
        if n == 1:
            await self._r.expire(k, 60 * 60 * 24 * 40)   # keep ~40 days
        return n

    async def current(self, workspace_id: str, period: str) -> int:
        v = await self._r.get(self._key(workspace_id, period))
        return int(v) if v else 0
