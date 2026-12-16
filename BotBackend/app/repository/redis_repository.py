import json
import logging

from app.config import settings
from app.core.redis_client import get_redis

logger = logging.getLogger(__name__)

HISTORY_KEY_PREFIX = "chat_history"
CHAT_HISTORY_TTL = settings.CHAT_HISTORY_TTL
LEAD_CAPTURED_KEY_PREFIX = "lead_captured"
LEAD_CAPTURED_TTL = settings.LEAD_CAPTURED_TTL
SUMMARY_KEY_PREFIX = "chat_summary"
ANGER_KEY_PREFIX = "anger_count"
FEATURE_CACHE_PREFIX = "agent_feature_is_active"
AGENT_FEATURE_ISACTIVE_CACHE_TTL_SECONDS = settings.AGENT_FEATURE_ISACTIVE_CACHE_TTL_SECONDS  # 12 hours


class RedisRepository:
    """
    Redis-backed store for per-visitor conversation turns.
    Each element is a JSON string: {"role": "user"|"assistant", "content": "..."}
    """

    def __init__(self):
        self.redis = get_redis()
        self.client = self.redis

    def _key(self, user_id: str) -> str:
        return f"{HISTORY_KEY_PREFIX}:{user_id}"

    def _summary_key(self, user_id: str) -> str:
        return f"{SUMMARY_KEY_PREFIX}:{user_id}"

    #add a turn to the history of the visitor in redis
    async def add_turns(self, user_id: str, turns: list[dict]) -> None:
        key = self._key(user_id)
        pipe = self.redis.pipeline()
        for turn in turns:
            pipe.rpush(key, json.dumps(turn))

        pipe.expire(key, CHAT_HISTORY_TTL)
        await pipe.execute()

    #get the history of the visitor from redis
    async def get_history(self, user_id: str) -> list[dict]:
        key = self._key(user_id)
        try:
            raw_turns = await self.redis.lrange(key, 0, -1)
        except Exception as e:
            logger.warning(f"Failed to fetch history for visitor={user_id}: {e}")
            return []

        history = []
        for raw in raw_turns:
            try:
                history.append(json.loads(raw))
            except json.JSONDecodeError:
                continue
        logger.debug("Fetched conversation history", extra={"conversation_id": user_id})
        return history

    async def clear_history(self, user_id: str) -> None:
        await self.redis.delete(self._key(user_id))
        await self.redis.delete(self._summary_key(user_id))

    async def get_turn_count(self, user_id: str) -> int:
        key = self._key(user_id)
        length = await self.redis.llen(key)
        return length // 2

    async def trim_to_latest_turns(self, user_id: str, keep_turns: int) -> None:
        key = self._key(user_id)
        await self.redis.ltrim(key, -(keep_turns * 2), -1)
        logger.debug(
            "Trimmed conversation history",
            extra={"conversation_id": user_id, "keep_turns": keep_turns},
        )

    async def get_summary(self, user_id: str) -> str:
        try:
            summary = await self.redis.get(self._summary_key(user_id))
        except Exception as e:
            logger.warning(f"Failed to fetch summary for visitor={user_id}: {e}")
            return ""
        return summary or ""

    async def save_summary(self, user_id: str, summary: str) -> None:
        await self.redis.set(self._summary_key(user_id), summary, ex=CHAT_HISTORY_TTL)
        logger.debug("Conversation summary saved", extra={"conversation_id": user_id})


    async def is_lead_captured(self, user_id: str) -> bool:
        key = f"{LEAD_CAPTURED_KEY_PREFIX}:{user_id}"
        exists = await self.redis.exists(key)
        return bool(exists)

    async def save_lead(self, user_id: str, lead: dict) -> None:
        key = f"{LEAD_CAPTURED_KEY_PREFIX}:{user_id}"
        await self.redis.set(key, json.dumps(lead), ex=LEAD_CAPTURED_TTL)
        logger.debug("Conversation lead saved", extra={"conversation_id": user_id})


    def agent_feature_key(self, feature_name: str) -> str:
        return f"{FEATURE_CACHE_PREFIX}:{feature_name}"

    async def get_isAgent_feature_active(self, feature_name: str) -> bool | None:
        key = self.agent_feature_key(feature_name)
        try:
            cached = await self.redis.get(key)
        except Exception as e:
            logger.warning(f"Failed to fetch feature cache for feature={feature_name}: {e}")
            return None
        
        if cached is None:
            return None
        return cached == "1"

    async def set_isAgent_feature_active(self, feature_name: str, is_active: bool) -> None:
        key = self.agent_feature_key(feature_name)
        await self.redis.set(
            key,
            "1" if is_active else "0",
            ex=AGENT_FEATURE_ISACTIVE_CACHE_TTL_SECONDS,
        )
        logger.debug(
            "Feature cache updated",
            extra={"feature_name": feature_name, "is_active": is_active},
        )


    async def track_anger_count(self, user_id: str, time_window_seconds: int = 60) -> int:
        """
        User ka anger count Redis mein save karta hai. 60 seconds baad auto-reset ho jayega.
        """
        key = f"{ANGER_KEY_PREFIX}:{user_id}"
        try:
            count = await self.redis.incr(key)
            ttl = await self.redis.ttl(key)
            if ttl < 0:
                await self.redis.expire(key, time_window_seconds)
            return count
        except Exception as e:
            logger.error(f"Failed to track anger count for visitor={user_id}: {e}")
            return 0    