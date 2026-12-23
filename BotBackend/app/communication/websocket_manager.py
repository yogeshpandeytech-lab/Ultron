from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from fastapi import WebSocket

logger = logging.getLogger(__name__)


@dataclass
class Connection:
    """Represents an active WebSocket connection, including multi-device pairing state."""
    socket: WebSocket
    connection_id: str = field(default_factory=lambda: str(uuid4()))
    user_id: str | None = None
    channel: str = "unknown"
    platform: str = "unknown"
    # Multi-device session attributes
    device_id: str | None = None
    device_name: str | None = None
    device_role: str | None = None  # "controller" or "target"
    db_connection_id: int | None = None
    paired_db_connection_id: int | None = None
    paired_device_id: str | None = None
    permissions: dict[str, bool] = field(default_factory=lambda: {"view_screen": False, "control": False, "files": False})
    is_authenticated_device: bool = False
    is_viewing: bool = False
    is_view_blocked: bool = False
    last_frame_timestamp: float = 0.0
    remote_msg_timestamps: list[float] = field(default_factory=list)


class WebSocketManager:
    """Owns WebSocket registration, lifecycle metadata, and safe delivery."""

    def __init__(self) -> None:
        self._connections: dict[str, Connection] = {}
        # In-memory per-connection cache for device status & permissions (2s TTL)
        self._device_cache: dict[int, dict[str, Any]] = {}

    @property
    def active_connections(self) -> list[WebSocket]:
        return [connection.socket for connection in self._connections.values()]

    async def connect(
        self,
        websocket: WebSocket,
        *,
        user_id: str | None = None,
        channel: str = "unknown",
        platform: str = "unknown",
        device_id: str | None = None,
        device_name: str | None = None,
        device_role: str | None = None,
        db_connection_id: int | None = None,
    ) -> Connection:
        await websocket.accept()
        connection = Connection(
            socket=websocket,
            user_id=user_id,
            channel=channel,
            platform=platform,
            device_id=device_id,
            device_name=device_name,
            device_role=device_role,
            db_connection_id=db_connection_id,
        )
        self._connections[connection.connection_id] = connection
        logger.info(
            "WebSocket connected",
            extra={
                "connection_id": connection.connection_id,
                "user_id": user_id,
                "channel": channel,
                "device_id": device_id,
            },
        )
        return connection

    def disconnect(self, connection: Connection | WebSocket) -> None:
        connection_id = (
            connection.connection_id
            if isinstance(connection, Connection)
            else next(
                (
                    connection_id
                    for connection_id, registered in self._connections.items()
                    if registered.socket is connection
                ),
                None,
            )
        )
        if connection_id is None:
            return

        registered = self._connections.pop(connection_id, None)
        if registered:
            logger.info(
                "WebSocket disconnected",
                extra={
                    "connection_id": connection_id,
                    "user_id": registered.user_id,
                    "channel": registered.channel,
                    "device_id": registered.device_id,
                },
            )

    def get_connection(self, websocket: WebSocket) -> Connection:
        for connection in self._connections.values():
            if connection.socket is websocket:
                return connection
        raise RuntimeError("WebSocket is not registered")

    def get_device_connection(self, device_id: str) -> Connection | None:
        """Finds live WebSocket connection for a given hardware device_id."""
        for conn in reversed(list(self._connections.values())):
            if conn.device_id == device_id and conn.is_authenticated_device:
                return conn
        return None

    def get_connection_by_db_id(self, db_id: int) -> Connection | None:
        """Finds live WebSocket connection matching database connection id (freshest first)."""
        for conn in reversed(list(self._connections.values())):
            if conn.db_connection_id == db_id:
                return conn
        return None

    def get_cached_device(self, db_id: int) -> dict[str, Any] | None:
        """Retrieves cached device status and permissions if within 2-second TTL."""
        cached = self._device_cache.get(db_id)
        if not cached:
            return None
        if time.time() - cached.get("cached_at", 0.0) < 2.0:
            return cached
        self._device_cache.pop(db_id, None)
        return None

    def set_cached_device(self, db_id: int, data: dict[str, Any]) -> None:
        """Caches device status and permissions with timestamp."""
        payload = dict(data)
        payload["cached_at"] = time.time()
        self._device_cache[db_id] = payload

    def invalidate_device_cache(self, db_id: int | None = None) -> None:
        """Immediately invalidates device cache upon revocation or permission change."""
        if db_id is None:
            self._device_cache.clear()
        else:
            self._device_cache.pop(db_id, None)

    async def close_device_sockets(
        self,
        *,
        db_id: int | None = None,
        device_id: str | None = None,
        code: int = 1008,
        reason: str = "Device revoked",
    ) -> None:
        """Immediately closes all live WebSocket sessions matching device_id or db_connection_id."""
        if db_id is not None:
            self.invalidate_device_cache(db_id)
        to_close = []
        for conn in tuple(self._connections.values()):
            if (db_id is not None and conn.db_connection_id == db_id) or (
                device_id is not None and conn.device_id == device_id
            ):
                to_close.append(conn)

        for conn in to_close:
            try:
                await conn.socket.send_json({
                    "type": "nexus.error",
                    "error_code": "DEVICE_REVOKED",
                    "message": reason,
                })
                await conn.socket.close(code=code, reason=reason)
            except Exception as exc:
                logger.warning("Error closing revoked device socket %s: %s", conn.connection_id, exc)
            finally:
                self.disconnect(conn)

    async def send_to_device(self, device_id: str, message: dict) -> bool:
        """Dispatches JSON payload directly to a registered hardware device."""
        conn = self.get_device_connection(device_id)
        if not conn:
            return False
        try:
            await self.send_json(conn, message)
            return True
        except Exception as exc:
            logger.warning("Failed to send message to device %s: %s", device_id, exc)
            self.disconnect(conn)
            return False

    async def send_json(self, connection: Connection, message: dict) -> None:
        await connection.socket.send_json(message)

    async def send_bytes(self, connection: Connection, payload: bytes) -> None:
        await connection.socket.send_bytes(payload)

    async def send_bytes_to_user(self, user_id: str, payload: bytes, *, channel: str = "nexus") -> None:
        """Audio etc. to every open connection of this user on this channel."""
        for connection in tuple(self._connections.values()):
            if connection.user_id == user_id and connection.channel == channel:
                try:
                    await self.send_bytes(connection, payload)
                except Exception as exc:
                    logger.warning("Failed to send bytes to user %s: %s", user_id, exc)

    def connected_user_ids(self, *, channel: str = "nexus") -> list[str]:
        """Users that have at least one open connection on this channel (their app is open)."""
        return sorted({c.user_id for c in self._connections.values() if c.channel == channel and c.user_id})

    async def send_to_user(
        self,
        user_id: str,
        message: dict,
        *,
        channel: str = "nexus",
    ) -> None:
        for connection in tuple(self._connections.values()):
            if connection.user_id == user_id and connection.channel == channel:
                try:
                    await self.send_json(connection, message)
                except Exception as exc:
                    logger.warning(
                        "Failed to send message to user %s on connection %s: %s",
                        user_id,
                        connection.connection_id,
                        exc,
                    )
                    self.disconnect(connection)

    async def send_to_primary_client(
        self,
        user_id: str,
        message: dict,
        *,
        channel: str = "nexus",
        prefer_platform: str = "desktop",
    ) -> bool:
        """
        Delivers a desktop action/screen request to ONE preferred client (newest 'desktop'
        connection first, else newest connection on channel) so browser tabs or multiple
        windows never duplicate OS execution.
        """
        candidates = [
            conn
            for conn in reversed(list(self._connections.values()))
            if conn.user_id == user_id and conn.channel == channel
        ]
        if not candidates:
            return False

        preferred = [c for c in candidates if (c.platform or "").lower() == prefer_platform.lower()]
        ordered = preferred if preferred else candidates
        for conn in ordered:
            try:
                await self.send_json(conn, message)
                return True
            except Exception as exc:
                logger.warning(
                    "Failed to send message to primary client %s on %s: %s",
                    user_id,
                    conn.connection_id,
                    exc,
                )
                self.disconnect(conn)
        return False

    def count(self, *, channel: str | None = None) -> int:
        if channel is None:
            return len(self._connections)
        return sum(
            registered.channel == channel
            for registered in self._connections.values()
        )


websocket_manager = WebSocketManager()
