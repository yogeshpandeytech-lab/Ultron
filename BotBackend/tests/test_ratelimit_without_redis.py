"""While Redis is down the rate limiter still stops a flood, by counting in memory."""
import asyncio

import pytest

from app.core import ratelimit
from app.core.exceptions import RateLimitedError


class _DeadRedis:
    async def incr(self, key):
        raise ConnectionError("redis down")


def test_limits_requests_while_redis_is_down(monkeypatch):
    monkeypatch.setattr(ratelimit, "get_redis", lambda: _DeadRedis())
    ratelimit._memory_windows.clear()

    async def call():
        await ratelimit.check_rate_limit(key="test:ip", limit=3, window_seconds=60)

    for _ in range(3):
        asyncio.run(call())
    with pytest.raises(RateLimitedError):
        asyncio.run(call())
