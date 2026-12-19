from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from typing import Any
from uuid import uuid4
import logging

from app.communication.websocket_manager import websocket_manager

logger = logging.getLogger(__name__)


class NexusTransport(ABC):

    @abstractmethod
    async def send_to_user(
        self,
        user_id: str,
        event: dict[str, Any],
    ) -> None:
        raise NotImplementedError

    @abstractmethod
    async def request_screen(
        self,
        user_id: str,
        task_id: str | None = None,
        timeout: float = 12.0,
    ) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def resolve_screen(
        self,
        request_id: str,
        screen_data: dict[str, Any],
    ) -> bool:
        raise NotImplementedError

    @abstractmethod
    async def wait_for_command_result(
        self,
        command_id: str,
        timeout: float = 15.0,
    ) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def resolve_command_result(
        self,
        command_id: str,
        result_data: dict[str, Any],
    ) -> bool:
        raise NotImplementedError

    def cancel_pending(self, user_id: str | None = None) -> None:
        pass


class MockNexusTransport(NexusTransport):

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def cancel_pending(self, user_id: str | None = None) -> None:
        pass

    async def send_to_user(
        self,
        user_id: str,
        event: dict[str, Any],
    ) -> None:
        self.events.append(
            {
                "user_id": user_id,
                "event": event,
            }
        )

    async def request_screen(
        self,
        user_id: str,
        task_id: str | None = None,
        timeout: float = 12.0,
    ) -> dict[str, Any]:
        return {
            "image_base64": "mock_b64",
            "physical_width": 1920,
            "physical_height": 1080,
            "scale_factor": 1.0,
        }

    def resolve_screen(self, request_id: str, screen_data: dict[str, Any]) -> bool:
        return True

    async def wait_for_command_result(self, command_id: str, timeout: float = 15.0) -> dict[str, Any]:
        return {"command_id": command_id, "success": True, "data": "mock_success"}

    def resolve_command_result(self, command_id: str, result_data: dict[str, Any]) -> bool:
        return True


class WebSocketNexusTransport(NexusTransport):
    """Deliver NEXUS events through the shared WebSocket manager with async correlation."""

    def __init__(self) -> None:
        self._pending_screens: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._pending_commands: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._pending_owner: dict[str, str] = {}  # request/command id -> user id

    async def send_to_user(
        self,
        user_id: str,
        event: dict[str, Any],
    ) -> None:
        logger.info(
            "NEXUS dispatch attempt",
            extra={"user_id": user_id, "event_type": event.get("type")},
        )
        try:
            event_type = str(event.get("type") or "")
            if event_type == "nexus.command.requested":
                command = event.get("command")
                command_id = event.get("command_id") or (command.get("id") if isinstance(command, dict) else None)
                if command_id:
                    self._pending_owner[str(command_id)] = str(user_id)
            if event_type in {"nexus.command.requested", "nexus.screen.request"}:
                sent = await websocket_manager.send_to_primary_client(
                    user_id,
                    event,
                    channel="nexus",
                    prefer_platform="desktop",
                )
                if not sent:
                    await websocket_manager.send_to_user(user_id, event, channel="nexus")
            else:
                await websocket_manager.send_to_user(user_id, event, channel="nexus")
        except Exception:
            logger.exception(
                "Failed to dispatch NEXUS command",
                extra={"user_id": user_id},
            )
            raise

    async def request_screen(
        self,
        user_id: str,
        task_id: str | None = None,
        timeout: float = 12.0,
    ) -> dict[str, Any]:
        request_id = str(uuid4())
        loop = asyncio.get_running_loop()
        future: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending_screens[request_id] = future
        self._pending_owner[request_id] = str(user_id)

        try:
            await self.send_to_user(
                user_id,
                {
                    "type": "nexus.screen.request",
                    "request_id": request_id,
                    "task_id": task_id,
                },
            )
            return await asyncio.wait_for(future, timeout=timeout)
        finally:
            self._pending_screens.pop(request_id, None)
            self._pending_owner.pop(request_id, None)

    def resolve_screen(
        self,
        request_id: str,
        screen_data: dict[str, Any],
    ) -> bool:
        future = self._pending_screens.get(request_id)
        if future and not future.done():
            future.set_result(screen_data)
            return True
        return False

    async def wait_for_command_result(
        self,
        command_id: str,
        timeout: float = 15.0,
    ) -> dict[str, Any]:
        loop = asyncio.get_running_loop()
        future: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending_commands[command_id] = future

        try:
            return await asyncio.wait_for(future, timeout=timeout)
        finally:
            self._pending_commands.pop(command_id, None)
            self._pending_owner.pop(command_id, None)

    def resolve_command_result(
        self,
        command_id: str,
        result_data: dict[str, Any],
    ) -> bool:
        future = self._pending_commands.get(command_id)
        if future and not future.done():
            future.set_result(result_data)
            return True
        return False

    def cancel_pending(self, user_id: str | None = None) -> None:
        """Cancel pending screen requests and command waits, for one user or (no id) for everyone."""
        for pending in (self._pending_screens, self._pending_commands):
            for key, fut in list(pending.items()):
                owner = self._pending_owner.get(key)
                if user_id is not None and owner is not None and owner != str(user_id):
                    continue
                pending.pop(key, None)
                self._pending_owner.pop(key, None)
                if not fut.done():
                    fut.cancel()
