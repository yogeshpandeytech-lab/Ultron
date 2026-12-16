from __future__ import annotations

import json
import logging
from typing import Any

from app.config import settings
from app.core.redis_client import get_redis

logger = logging.getLogger(__name__)


class NexusRedisRepository:

    COMMAND_PREFIX = "nexus:command"
    RESULT_SUFFIX = "result"
    USER_COMMAND_PREFIX = "nexus:user"
    CONFIRMATION_PREFIX = "nexus:confirmation"
    CLIENT_PREFIX = "nexus:client"
    PLAN_PREFIX = "nexus:plan"
    ACTIVE_CLIENTS_KEY = "nexus:active_clients"

    def __init__(self) -> None:

        self.redis = get_redis()

    # ========================================================
    # KEYS
    # ========================================================

    @classmethod
    def command_key(
        cls,
        command_id: str,
    ) -> str:

        return (
            f"{cls.COMMAND_PREFIX}:{command_id}"
        )

    @classmethod
    def result_key(
        cls,
        command_id: str,
    ) -> str:

        return (
            f"{cls.COMMAND_PREFIX}:"
            f"{command_id}:"
            f"{cls.RESULT_SUFFIX}"
        )

    @classmethod
    def user_commands_key(
        cls,
        user_id: str,
    ) -> str:

        return (
            f"{cls.USER_COMMAND_PREFIX}:"
            f"{user_id}:commands"
        )

    @classmethod
    def confirmation_key(
        cls,
        command_id: str,
    ) -> str:

        return (
            f"{cls.CONFIRMATION_PREFIX}:"
            f"{command_id}"
        )

    @classmethod
    def plan_key(
        cls,
        plan_id: str,
    ) -> str:
        return f"{cls.PLAN_PREFIX}:{plan_id}"

    @classmethod
    def client_key(
        cls,
        user_id: str,
    ) -> str:

        return (
            f"{cls.CLIENT_PREFIX}:"
            f"{user_id}:status"
        )

    # ========================================================
    # COMMAND
    # ========================================================

    async def save_command(
        self,
        command_id: str,
        command: dict[str, Any],
        *,
        created_at: float,
    ) -> None:

        key = self.command_key(
            command_id
        )

        user_id = str(
            command["user_id"]
        )

        command_json = json.dumps(
            command,
            separators=(",", ":"),
        )

        pipeline = self.redis.pipeline()

        pipeline.set(
            key,
            command_json,
            ex=settings.NEXUS_COMMAND_TTL,
        )

        pipeline.zadd(
            self.user_commands_key(user_id),
            {
                command_id: created_at
            },
        )

        pipeline.expire(
            self.user_commands_key(user_id),
            settings.NEXUS_COMMAND_TTL,
        )

        await pipeline.execute()

    async def get_command(
        self,
        command_id: str,
    ) -> dict[str, Any] | None:

        raw = await self.redis.get(
            self.command_key(command_id)
        )

        if raw is None:
            return None

        try:
            return json.loads(raw)

        except json.JSONDecodeError:

            logger.error(
                "Invalid NEXUS command JSON",
                extra={
                    "command_id": command_id
                },
            )

            return None

    async def update_command(
        self,
        command_id: str,
        command: dict[str, Any],
    ) -> None:

        await self.redis.set(
            self.command_key(command_id),
            json.dumps(
                command,
                separators=(",", ":"),
            ),
            ex=settings.NEXUS_COMMAND_TTL,
        )

    # ========================================================
    # RESULT
    # ========================================================

    async def save_result(
        self,
        command_id: str,
        result: dict[str, Any],
    ) -> None:

        await self.redis.set(
            self.result_key(command_id),
            json.dumps(
                result,
                separators=(",", ":"),
            ),
            ex=settings.NEXUS_RESULT_TTL,
        )

    async def get_result(
        self,
        command_id: str,
    ) -> dict[str, Any] | None:

        raw = await self.redis.get(
            self.result_key(command_id)
        )

        if raw is None:
            return None

        try:
            return json.loads(raw)

        except json.JSONDecodeError:
            return None

    # ========================================================
    # CONFIRMATION
    # ========================================================

    async def create_confirmation(
        self,
        command_id: str,
    ) -> None:

        await self.redis.set(
            self.confirmation_key(command_id),
            "pending",
            ex=settings.NEXUS_CONFIRMATION_TTL,
        )

    async def is_confirmation_pending(
        self,
        command_id: str,
    ) -> bool:

        return bool(
            await self.redis.exists(
                self.confirmation_key(command_id)
            )
        )

    async def remove_confirmation(
        self,
        command_id: str,
    ) -> None:

        await self.redis.delete(
            self.confirmation_key(command_id)
        )

    # ========================================================
    # CLIENT STATUS
    # ========================================================

    async def set_client_status(
        self,
        user_id: str,
        status: dict[str, Any],
        ttl: int | None = None,
    ) -> None:

        ttl = ttl or settings.NEXUS_CLIENT_STATUS_TTL
        try:
            await self.redis.set(
                self.client_key(user_id),
                json.dumps(status),
                ex=ttl,
            )
            await self.redis.sadd(self.ACTIVE_CLIENTS_KEY, user_id)
            await self.redis.expire(self.ACTIVE_CLIENTS_KEY, ttl)
        except Exception as exc:
            logger.warning("Failed to set client status in Redis for user %s: %s", user_id, type(exc).__name__)

    async def get_client_status(
        self,
        user_id: str,
    ) -> dict[str, Any] | None:

        try:
            raw = await self.redis.get(
                self.client_key(user_id)
            )
        except Exception as exc:
            logger.warning("Failed to read client status in Redis for user %s: %s", user_id, type(exc).__name__)
            return None

        if raw is None:
            return None

        try:
            return json.loads(raw)

        except json.JSONDecodeError:
            return None

    async def delete_client_status(
        self,
        user_id: str,
    ) -> None:

        try:
            await self.redis.delete(
                self.client_key(user_id)
            )
        except Exception as exc:
            logger.warning("Failed to delete client status in Redis for user %s: %s", user_id, type(exc).__name__)

    # ========================================================
    # DEVICE PRESENCE (MULTI-DEVICE)
    # ========================================================

    DEVICE_PRESENCE_PREFIX = "presence:device"

    @classmethod
    def device_presence_key(cls, device_id: str) -> str:
        return f"{cls.DEVICE_PRESENCE_PREFIX}:{device_id}"

    async def set_device_status(
        self,
        device_id: str,
        status: dict[str, Any],
        ttl: int = 60,
    ) -> None:
        """Stores device online presence in Redis with TTL from heartbeats/messages."""
        try:
            await self.redis.set(
                self.device_presence_key(device_id),
                json.dumps(status),
                ex=ttl,
            )
        except Exception as exc:
            logger.warning("Failed to set device presence in Redis for %s: %s", device_id, exc)

    async def get_device_status(
        self,
        device_id: str,
    ) -> dict[str, Any] | None:
        try:
            raw = await self.redis.get(self.device_presence_key(device_id))
            if raw:
                return json.loads(raw)
        except Exception:
            pass
        return None

    async def delete_device_status(
        self,
        device_id: str,
    ) -> None:
        try:
            await self.redis.delete(self.device_presence_key(device_id))
        except Exception:
            pass

    # ========================================================
    # PLAN
    # ========================================================

    async def save_plan(
        self,
        plan_id: str,
        plan_data: dict[str, Any],
        ttl: int | None = None,
    ) -> None:
        effective_ttl = ttl or getattr(settings, "NEXUS_PLAN_TTL", 3600)
        await self.redis.set(
            self.plan_key(plan_id),
            json.dumps(plan_data, default=str),
            ex=effective_ttl,
        )

    async def get_plan(
        self,
        plan_id: str,
        refresh_ttl: int | None = None,
    ) -> dict[str, Any] | None:
        key = self.plan_key(plan_id)
        raw = await self.redis.get(key)
        if raw is None:
            return None
        effective_refresh = refresh_ttl or getattr(settings, "NEXUS_PLAN_TTL", 3600)
        try:
            await self.redis.expire(key, effective_refresh)
        except Exception as exc:
            logger.error("Failed to refresh plan TTL in redis: %s", type(exc).__name__)
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            logger.error("Failed to decode plan JSON for key %s: %s", key, type(exc).__name__)
            return None

    async def delete_plan(
        self,
        plan_id: str,
    ) -> None:
        key = self.plan_key(plan_id)
        await self.redis.delete(key)

    async def drop_pending_commands_for_user(
        self,
        user_id: str,
    ) -> list[str]:
        """Deletes all pending command keys and confirmations for user and clears the user's command set."""
        key = self.user_commands_key(user_id)
        cmd_ids = await self.redis.zrange(key, 0, -1)
        cleaned: list[str] = []
        if cmd_ids:
            for cid in cmd_ids:
                cid_str = cid.decode() if isinstance(cid, bytes) else str(cid)
                await self.delete_command(cid_str, user_id=user_id)
                cleaned.append(cid_str)
        await self.redis.delete(key)
        return cleaned

    # ========================================================
    # CLEANUP
    # ========================================================

    async def delete_command(
        self,
        command_id: str,
        user_id: str | None = None,
    ) -> None:

        pipeline = self.redis.pipeline()

        pipeline.delete(
            self.command_key(command_id)
        )

        pipeline.delete(
            self.result_key(command_id)
        )

        pipeline.delete(
            self.confirmation_key(command_id)
        )

        if user_id:
            pipeline.zrem(
                self.user_commands_key(user_id),
                command_id,
            )

        await pipeline.execute()