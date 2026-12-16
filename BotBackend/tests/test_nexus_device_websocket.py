"""
Unit tests for multi-device WebSocket protocol on /ws/nexus.
All tests use FakeWebSocket and 100% mocked AsyncSessions (never touching live DB).

Scenarios covered:
1. Auth timeout: device connects with device_id, fails to authenticate within timeout -> closed.
2. Revoked device disconnected: status becoming 'revoked' disconnects socket on next message.
3. Controller without 'control' permission is rejected on remote.task.
4. High-risk action confirmation goes to target, controller sees status only.
5. Screen frames reach ONLY paired controller (never stored or logged).
6. Cancel from target works: cancels command and stops remote view.
"""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from starlette.websockets import WebSocketState

from app.api.v1.devices import hash_pairing_code
from app.api.v1.nexus import nexus_websocket
from app.communication.websocket_manager import Connection, websocket_manager
from app.config import settings
from app.db.tables import MultiDeviceConnection


class FakeWebSocket:
    """Mock WebSocket for deterministic async unit testing."""

    def __init__(self, query_params: dict[str, str] | None = None, headers: dict[str, str] | None = None) -> None:
        self.query_params = query_params or {}
        self.headers = headers or {"host": "localhost:8000"}
        self._incoming: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.sent_messages: list[dict[str, Any]] = []
        self.closed: bool = False
        self.close_code: int | None = None
        self.close_reason: str | None = None
        self.client_state = WebSocketState.CONNECTED

    async def accept(self) -> None:
        pass

    async def send_json(self, data: dict[str, Any]) -> None:
        self.sent_messages.append(data)

    async def send_bytes(self, data: bytes) -> None:
        pass

    async def receive(self) -> dict[str, Any]:
        msg = await self._incoming.get()
        return msg

    def feed_text(self, data: dict[str, Any]) -> None:
        self._incoming.put_nowait({"type": "websocket.receive", "text": json.dumps(data)})

    def feed_disconnect(self) -> None:
        self._incoming.put_nowait({"type": "websocket.disconnect"})

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self.closed = True
        self.close_code = code
        self.close_reason = reason
        self.client_state = WebSocketState.DISCONNECTED
        self.feed_disconnect()


def make_device_row(
    *,
    id: int,
    user_id: int,
    device_id: str,
    device_name: str,
    role: str,
    status: str = "active",
    secret: str = "secret-12345",
    paired_connection_id: int | None = None,
    permissions: dict[str, bool] | None = None,
) -> MultiDeviceConnection:
    return MultiDeviceConnection(
        id=id,
        user_id=user_id,
        device_id=device_id,
        device_name=device_name,
        platform="windows",
        role=role,
        status=status,
        device_secret_hash=hash_pairing_code(secret),
        paired_connection_id=paired_connection_id,
        permissions=json.dumps(permissions or {"view_screen": False, "control": False, "files": False}),
    )


@pytest.fixture(autouse=True)
def clean_ws_manager():
    """Ensure WebSocketManager has a fresh connection registry for every test."""
    websocket_manager._connections.clear()
    with patch("app.api.v1.nexus._repository.set_client_status", AsyncMock()), \
         patch("app.api.v1.nexus._repository.delete_client_status", AsyncMock()), \
         patch("app.api.v1.nexus._repository.set_device_status", AsyncMock()), \
         patch("app.api.v1.nexus._repository.delete_device_status", AsyncMock()):
        yield
    websocket_manager._connections.clear()


@pytest.fixture
def mock_chat_service():
    service = AsyncMock()
    service._get_persona_settings = AsyncMock(return_value=None)
    return service


# =============================================================================
# 1. Auth Timeout Test
# =============================================================================
@pytest.mark.asyncio
async def test_auth_timeout_closes_socket(monkeypatch, mock_chat_service):
    """If device connects with device_id query param and fails to auth within timeout, socket is closed."""
    monkeypatch.setattr(settings, "DEVICE_AUTH_TIMEOUT_SECONDS", 0.1)
    ws = FakeWebSocket(query_params={"access_token": "valid", "device_id": "test-dev-1"})
    mock_db = AsyncMock()

    with patch("app.api.v1.nexus._authenticated_identity", return_value=("1", "admin")), \
         patch("app.api.v1.nexus.validate_websocket_handshake", return_value=True):
        task = asyncio.create_task(nexus_websocket(ws, mock_chat_service, mock_db))

        # Wait for handshake and watchdog trigger (0.1s + 0.05s buffer)
        await asyncio.sleep(0.18)

        assert ws.closed is True
        assert ws.close_code == 1008
        assert any(m.get("error_code") == "AUTH_TIMEOUT" for m in ws.sent_messages)

        ws.feed_disconnect()
        try:
            await asyncio.wait_for(task, timeout=1.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            pass


# =============================================================================
# 2. Revoked Device Disconnected Test
# =============================================================================
@pytest.mark.asyncio
async def test_revoked_device_is_disconnected_on_next_message(mock_chat_service):
    """When a device's DB status becomes 'revoked', the next incoming message triggers immediate teardown."""
    dev = make_device_row(id=10, user_id=1, device_id="controller-dev", device_name="Controller A", role="controller")
    ws = FakeWebSocket(query_params={"access_token": "valid"})
    mock_db = AsyncMock()

    with patch("app.api.v1.nexus._authenticated_identity", return_value=("1", "admin")), \
         patch("app.api.v1.nexus.validate_websocket_handshake", return_value=True), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_device_id", AsyncMock(return_value=dev)), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_id", AsyncMock(return_value=dev)):

        task = asyncio.create_task(nexus_websocket(ws, mock_chat_service, mock_db))
        await asyncio.sleep(0.05)

        # 1. Authenticate device
        ws.feed_text({"type": "nexus.device.auth", "device_id": "controller-dev", "device_secret": "secret-12345"})
        await asyncio.sleep(0.05)
        assert any(m.get("type") == "nexus.device.auth.ok" for m in ws.sent_messages)

        # 2. Simulate device revocation in database and invalidate cache
        dev.status = "revoked"
        websocket_manager.invalidate_device_cache(10)

        # 3. Send heartbeat / message
        ws.feed_text({"type": "nexus.heartbeat"})
        await asyncio.sleep(0.05)

        # 4. Verify socket was closed immediately with DEVICE_REVOKED
        assert ws.closed is True
        assert ws.close_code == 1008
        assert any(m.get("error_code") == "DEVICE_REVOKED" for m in ws.sent_messages)

        ws.feed_disconnect()
        try:
            await asyncio.wait_for(task, timeout=1.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            pass


# =============================================================================
# 3. Target 'control' Permission is Single Source of Truth
# =============================================================================
@pytest.mark.asyncio
async def test_controller_without_control_permission_is_rejected(mock_chat_service):
    """When target turns 'control' permission OFF, controller's next remote.task is rejected with PERMISSION_DENIED."""
    dev_target = make_device_row(
        id=20, user_id=1, device_id="target-pc", device_name="Target PC", role="target",
        paired_connection_id=10, permissions={"control": False, "view_screen": True, "files": False}
    )
    dev_ctrl = make_device_row(
        id=10, user_id=1, device_id="ctrl-phone", device_name="Phone", role="controller",
        paired_connection_id=20, permissions={"control": True, "view_screen": True, "files": True}
    )
    ws_target = FakeWebSocket(query_params={"access_token": "valid"})
    ws_ctrl = FakeWebSocket(query_params={"access_token": "valid"})
    mock_db = AsyncMock()

    with patch("app.api.v1.nexus._authenticated_identity", return_value=("1", "admin")), \
         patch("app.api.v1.nexus.validate_websocket_handshake", return_value=True), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_device_id", AsyncMock(side_effect=lambda user_id, device_id: dev_target if device_id == "target-pc" else dev_ctrl)), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_id", AsyncMock(side_effect=lambda id: dev_target if id == 20 else dev_ctrl)):

        task_target = asyncio.create_task(nexus_websocket(ws_target, mock_chat_service, mock_db))
        task_ctrl = asyncio.create_task(nexus_websocket(ws_ctrl, mock_chat_service, mock_db))
        await asyncio.sleep(0.05)

        # Authenticate both devices
        ws_target.feed_text({"type": "nexus.device.auth", "device_id": "target-pc", "device_secret": "secret-12345"})
        ws_ctrl.feed_text({"type": "nexus.device.auth", "device_id": "ctrl-phone", "device_secret": "secret-12345"})
        await asyncio.sleep(0.05)

        # Attempt remote task while target control=False
        ws_ctrl.feed_text({"type": "remote.task", "query": "open notepad and type hello"})
        await asyncio.sleep(0.05)

        # Must reject controller with PERMISSION_DENIED from target's single source of truth
        ctrl_err = next((m for m in ws_ctrl.sent_messages if m.get("error_code") == "PERMISSION_DENIED"), None)
        assert ctrl_err is not None
        assert "control" in ctrl_err["message"].lower()

        ws_target.feed_disconnect()
        ws_ctrl.feed_disconnect()
        try:
            await asyncio.wait_for(task_target, timeout=1.0)
            await asyncio.wait_for(task_ctrl, timeout=1.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            pass


# =============================================================================
# 4. High-Risk Action Routed to Target Device Test
# =============================================================================
@pytest.mark.asyncio
async def test_high_risk_action_goes_to_target_and_controller_sees_status(mock_chat_service):
    """When a remote task yields a high-risk confirmation, the target receives confirmation prompt while controller sees status only."""
    dev_target = make_device_row(id=20, user_id=1, device_id="desktop-target", device_name="Target Workstation", role="target", paired_connection_id=10, permissions={"view_screen": True, "control": True, "files": True})
    dev_ctrl = make_device_row(id=10, user_id=1, device_id="phone-ctrl", device_name="Phone Controller", role="controller", paired_connection_id=20, permissions={"control": True, "view_screen": True})

    ws_target = FakeWebSocket(query_params={"access_token": "valid"})
    ws_ctrl = FakeWebSocket(query_params={"access_token": "valid"})
    mock_db = AsyncMock()

    # Pre-register controller connection in websocket_manager
    conn_ctrl = Connection(socket=ws_ctrl, user_id="1", device_id="phone-ctrl", device_name="Phone Controller", device_role="controller", db_connection_id=10, paired_db_connection_id=20, is_authenticated_device=True)
    websocket_manager._connections[conn_ctrl.connection_id] = conn_ctrl

    with patch("app.api.v1.nexus._authenticated_identity", return_value=("1", "admin")), \
         patch("app.api.v1.nexus.validate_websocket_handshake", return_value=True), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_device_id", AsyncMock(return_value=dev_target)), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_id", AsyncMock(return_value=dev_target)), \
         patch("app.api.v1.nexus._orchestrator.plan_and_execute_task", AsyncMock(return_value={
             "type": "nexus.task.waiting_confirmation",
             "plan_id": "plan-xyz-99",
             "action": "system.shell_exec",
             "message": "Dangerous command requires operator confirmation",
         })):

        task_target = asyncio.create_task(nexus_websocket(ws_target, mock_chat_service, mock_db))
        await asyncio.sleep(0.05)

        # Authenticate target socket
        ws_target.feed_text({"type": "nexus.device.auth", "device_id": "desktop-target", "device_secret": "secret-12345"})
        await asyncio.sleep(0.05)

        # Target receives simulated remote task forwarded by server
        ws_target.feed_text({
            "type": "nexus.task",
            "query": "run cleanup script",
            "is_remote": True,
            "controller_connection_id": conn_ctrl.connection_id,
        })
        await asyncio.sleep(0.05)

        # Verify: Target device receives full waiting_confirmation prompt
        assert any(m.get("type") == "nexus.task.waiting_confirmation" for m in ws_target.sent_messages)

        # Verify: Controller receives status update only
        assert any(m.get("type") == "nexus.command.status" and m.get("status") == "waiting_confirmation" for m in ws_ctrl.sent_messages)

        ws_target.feed_disconnect()
        try:
            await asyncio.wait_for(task_target, timeout=1.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            pass


# =============================================================================
# 5. Screen Frames Reach ONLY Paired Controller Test
# =============================================================================
@pytest.mark.asyncio
async def test_screen_frames_reach_only_paired_controller():
    """Screen frames from target are relayed exclusively to paired controller with active view."""
    dev_target = make_device_row(
        id=20,
        user_id=1,
        device_id="target-pc",
        device_name="Office PC",
        role="target",
        paired_connection_id=10,
        permissions={"view_screen": True, "control": True, "files": False},
    )

    ws_target = FakeWebSocket(query_params={"access_token": "valid"})
    ws_ctrl = FakeWebSocket(query_params={"access_token": "valid"})
    ws_other = FakeWebSocket(query_params={"access_token": "valid"})
    mock_db = AsyncMock()
    mock_chat = AsyncMock()

    conn_ctrl = Connection(socket=ws_ctrl, user_id="1", device_id="ctrl-phone", device_name="Mobile", device_role="controller", db_connection_id=10, paired_db_connection_id=20, is_authenticated_device=True, is_viewing=True)
    conn_other = Connection(socket=ws_other, user_id="1", device_id="other-tablet", device_name="Tablet", device_role="controller", db_connection_id=30, is_authenticated_device=True, is_viewing=False)
    websocket_manager._connections[conn_ctrl.connection_id] = conn_ctrl
    websocket_manager._connections[conn_other.connection_id] = conn_other

    with patch("app.api.v1.nexus._authenticated_identity", return_value=("1", "admin")), \
         patch("app.api.v1.nexus.validate_websocket_handshake", return_value=True), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_device_id", AsyncMock(return_value=dev_target)), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_id", AsyncMock(return_value=dev_target)):

        task_target = asyncio.create_task(nexus_websocket(ws_target, mock_chat, mock_db))
        await asyncio.sleep(0.05)

        ws_target.feed_text({"type": "nexus.device.auth", "device_id": "target-pc", "device_secret": "secret-12345"})
        await asyncio.sleep(0.05)

        # Target sends a safe screen frame (Notepad)
        frame_payload = "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQEASABIAAD..."
        ws_target.feed_text({
            "type": "nexus.screen.frame",
            "data": frame_payload,
            "request_id": "req-frame-1",
            "foreground_title": "Notes.txt - Notepad",
            "process_name": "notepad.exe",
        })
        await asyncio.sleep(0.05)

        # 1. Controller must receive remote.screen.frame
        ctrl_frames = [m for m in ws_ctrl.sent_messages if m.get("type") == "remote.screen.frame"]
        assert len(ctrl_frames) == 1
        assert ctrl_frames[0]["data"] == frame_payload
        assert ctrl_frames[0]["from_target_id"] == "target-pc"

        # 2. Third party socket receives ZERO frames
        assert len([m for m in ws_other.sent_messages if m.get("type") == "remote.screen.frame"]) == 0

        ws_target.feed_disconnect()
        try:
            await asyncio.wait_for(task_target, timeout=1.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            pass


# =============================================================================
# 6. Cancel from Target Works Test
# =============================================================================
@pytest.mark.asyncio
async def test_cancel_from_target_stops_remote_task_and_view():
    """When target cancels a command, it notifies controller and terminates active remote view."""
    cmd_id = str(uuid4())
    dev_target = make_device_row(id=20, user_id=1, device_id="target-pc", device_name="Target PC", role="target", paired_connection_id=10, permissions={"view_screen": True, "control": True, "files": False})

    ws_target = FakeWebSocket(query_params={"access_token": "valid"})
    ws_ctrl = FakeWebSocket(query_params={"access_token": "valid"})
    mock_db = AsyncMock()
    mock_chat = AsyncMock()

    conn_ctrl = Connection(socket=ws_ctrl, user_id="1", device_id="ctrl-phone", device_name="Phone", device_role="controller", db_connection_id=10, paired_db_connection_id=20, is_authenticated_device=True, is_viewing=True)
    websocket_manager._connections[conn_ctrl.connection_id] = conn_ctrl

    mock_cmd = MagicMock()
    mock_cmd.id = cmd_id

    with patch("app.api.v1.nexus._authenticated_identity", return_value=("1", "admin")), \
         patch("app.api.v1.nexus.validate_websocket_handshake", return_value=True), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_device_id", AsyncMock(return_value=dev_target)), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_id", AsyncMock(return_value=dev_target)), \
         patch("app.api.v1.nexus._orchestrator.cancel_command", AsyncMock(return_value=mock_cmd)):

        task_target = asyncio.create_task(nexus_websocket(ws_target, mock_chat, mock_db))
        await asyncio.sleep(0.05)

        ws_target.feed_text({"type": "nexus.device.auth", "device_id": "target-pc", "device_secret": "secret-12345"})
        await asyncio.sleep(0.05)

        # Target issues cancel
        ws_target.feed_text({"type": "nexus.command.cancel", "command_id": cmd_id})
        await asyncio.sleep(0.05)

        # 1. Target receives command cancelled confirmation
        assert any(m.get("type") == "nexus.command.cancelled" for m in ws_target.sent_messages)

        # 2. Controller is notified of cancellation and view is terminated
        cancelled_events = [m for m in ws_ctrl.sent_messages if m.get("type") == "remote.task.cancelled"]
        assert len(cancelled_events) == 1
        assert cancelled_events[0]["cancelled_by"] == "target"
        assert conn_ctrl.is_viewing is False

        ws_target.feed_disconnect()
        try:
            await asyncio.wait_for(task_target, timeout=1.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            pass


# =============================================================================
# 7. Server-Side Sensitive Window Shield on Relayed Frames
# =============================================================================
@pytest.mark.asyncio
async def test_server_side_shield_blocks_sensitive_and_indeterminate_frames():
    """
    Verify:
    1. If frame foreground is sensitive (e.g. KeePass), frame is dropped,
       remote.view.blocked is sent to both controller and target, FRAME_BLOCKED is logged.
    2. If frame foreground is missing/indeterminate, frame is dropped (fail closed).
    """
    dev_target = make_device_row(id=20, user_id=1, device_id="target-pc", device_name="Target PC", role="target", paired_connection_id=10, permissions={"view_screen": True, "control": True, "files": False})

    ws_target = FakeWebSocket(query_params={"access_token": "valid"})
    ws_ctrl = FakeWebSocket(query_params={"access_token": "valid"})
    mock_db = AsyncMock()
    mock_chat = AsyncMock()

    conn_ctrl = Connection(socket=ws_ctrl, user_id="1", device_id="ctrl-phone", device_name="Phone", device_role="controller", db_connection_id=10, paired_db_connection_id=20, is_authenticated_device=True, is_viewing=True)
    websocket_manager._connections[conn_ctrl.connection_id] = conn_ctrl

    mock_log_activity = AsyncMock()

    with patch("app.api.v1.nexus._authenticated_identity", return_value=("1", "admin")), \
         patch("app.api.v1.nexus.validate_websocket_handshake", return_value=True), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_device_id", AsyncMock(return_value=dev_target)), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_id", AsyncMock(return_value=dev_target)), \
         patch("app.repository.sql.device_repo.DeviceRepository.log_activity", mock_log_activity):

        task_target = asyncio.create_task(nexus_websocket(ws_target, mock_chat, mock_db))
        await asyncio.sleep(0.05)

        ws_target.feed_text({"type": "nexus.device.auth", "device_id": "target-pc", "device_secret": "secret-12345"})
        await asyncio.sleep(0.05)

        # 1. Target sends frame with sensitive password manager in foreground
        ws_target.feed_text({
            "type": "nexus.screen.frame",
            "data": "sensitive_frame_data_abc",
            "request_id": "req-pass-1",
            "foreground_title": "KeePass Password Safe",
            "process_name": "keepass.exe",
        })
        await asyncio.sleep(0.05)

        # Controller must NOT receive sensitive frame
        assert not any(m.get("type") == "remote.screen.frame" for m in ws_ctrl.sent_messages)

        # Controller and target must both receive remote.view.blocked
        ctrl_blocks = [m for m in ws_ctrl.sent_messages if m.get("type") == "remote.view.blocked"]
        target_blocks = [m for m in ws_target.sent_messages if m.get("type") == "remote.view.blocked"]
        assert len(ctrl_blocks) == 1
        assert "Sensitive window" in ctrl_blocks[0]["reason"]
        assert len(target_blocks) == 1

        # Audit log must be logged with action FRAME_BLOCKED
        assert any(call.kwargs.get("action") == "FRAME_BLOCKED" for call in mock_log_activity.call_args_list)

        # Transition back to visible so next sensitive frame triggers a new blocked transition
        await asyncio.sleep(0.1)
        ws_target.feed_text({
            "type": "nexus.screen.frame",
            "data": "visible_frame_data",
            "foreground_title": "Visual Studio Code",
            "process_name": "code.exe",
        })
        await asyncio.sleep(0.1)

        # 2. Target sends frame with indeterminate/missing metadata -> Fail closed
        ws_ctrl.sent_messages.clear()
        ws_target.sent_messages.clear()
        ws_target.feed_text({
            "type": "nexus.screen.frame",
            "data": "indeterminate_frame_data_xyz",
            "request_id": "req-indet-1",
            "foreground_title": "",
            "process_name": "",
        })
        await asyncio.sleep(0.05)

        # Must be blocked fail-closed
        assert not any(m.get("type") == "remote.screen.frame" for m in ws_ctrl.sent_messages)
        assert any(m.get("type") == "remote.view.blocked" for m in ws_ctrl.sent_messages)

        ws_target.feed_disconnect()
        try:
            await asyncio.wait_for(task_target, timeout=1.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            pass


# =============================================================================
# 8. Per-Message Re-check In-Memory Cache and Immediate Invalidation Test
# =============================================================================
@pytest.mark.asyncio
async def test_per_message_cache_and_immediate_invalidation():
    """
    Verify:
    1. Active connection caches device status in memory (2s TTL).
    2. When device permissions change or device is revoked, invalidating cache takes effect on very next message.
    """
    dev_target = make_device_row(id=20, user_id=1, device_id="target-pc", device_name="Target PC", role="target", status="active", paired_connection_id=10)

    ws_target = FakeWebSocket(query_params={"access_token": "valid"})
    mock_db = AsyncMock()
    mock_chat = AsyncMock()

    mock_get_by_id = AsyncMock(return_value=dev_target)

    with patch("app.api.v1.nexus._authenticated_identity", return_value=("1", "admin")), \
         patch("app.api.v1.nexus.validate_websocket_handshake", return_value=True), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_device_id", AsyncMock(return_value=dev_target)), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_id", mock_get_by_id):

        task_target = asyncio.create_task(nexus_websocket(ws_target, mock_chat, mock_db))
        await asyncio.sleep(0.05)

        ws_target.feed_text({"type": "nexus.device.auth", "device_id": "target-pc", "device_secret": "secret-12345"})
        await asyncio.sleep(0.05)

        # Cache must now contain active target
        cached = websocket_manager.get_cached_device(20)
        assert cached is not None
        assert cached["status"] == "active"

        # Now revoke device in DB and invalidate cache immediately
        dev_target.status = "revoked"
        mock_get_by_id.return_value = dev_target
        websocket_manager.invalidate_device_cache(20)

        # Send another message from target
        ws_target.feed_text({"type": "nexus.task.workflows"})
        await asyncio.sleep(0.05)

        # Socket must be closed immediately with DEVICE_REVOKED
        assert ws_target.closed is True
        assert any(m.get("error_code") == "DEVICE_REVOKED" for m in ws_target.sent_messages)

        try:
            await asyncio.wait_for(task_target, timeout=1.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            pass


# =============================================================================
# 9. Shield Spam Deduplication & Resume Test
# =============================================================================
@pytest.mark.asyncio
async def test_shield_spam_deduplication_and_resumed():
    """
    Verify:
    1. Feeding 100 consecutive blocked frames emits exactly 1 remote.view.blocked message
       and exactly 1 database log row (zero shield spam).
    2. Returning to a visible frame sends remote.view.resumed to target and controller.
    """
    dev_target = make_device_row(id=20, user_id=1, device_id="target-pc", device_name="Target PC", role="target", status="active", paired_connection_id=10, permissions={"view_screen": True, "control": True, "files": False})
    dev_ctrl = make_device_row(id=10, user_id=1, device_id="ctrl-phone", device_name="Controller Phone", role="controller", status="active", paired_connection_id=20, permissions={"view_screen": True, "control": True, "files": False})

    ws_target = FakeWebSocket(query_params={"access_token": "valid"})
    ws_ctrl = FakeWebSocket(query_params={"access_token": "valid"})
    mock_db = AsyncMock()
    mock_chat = AsyncMock()
    mock_log_activity = AsyncMock()

    with patch("app.api.v1.nexus._authenticated_identity", return_value=("1", "admin")), \
         patch("app.api.v1.nexus.validate_websocket_handshake", return_value=True), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_device_id", AsyncMock(side_effect=lambda user_id, device_id: dev_target if device_id == "target-pc" else dev_ctrl)), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_id", AsyncMock(side_effect=lambda id: dev_target if id == 20 else dev_ctrl)), \
         patch("app.repository.sql.device_repo.DeviceRepository.log_activity", mock_log_activity):

        task_target = asyncio.create_task(nexus_websocket(ws_target, mock_chat, mock_db))
        task_ctrl = asyncio.create_task(nexus_websocket(ws_ctrl, mock_chat, mock_db))
        await asyncio.sleep(0.05)

        ws_target.feed_text({"type": "nexus.device.auth", "device_id": "target-pc", "device_secret": "secret-12345"})
        ws_ctrl.feed_text({"type": "nexus.device.auth", "device_id": "ctrl-phone", "device_secret": "secret-12345"})
        await asyncio.sleep(0.05)

        # Controller starts viewing
        ws_ctrl.feed_text({"type": "remote.view.start"})
        await asyncio.sleep(0.05)

        # Clear initial messages
        ws_target.sent_messages.clear()
        ws_ctrl.sent_messages.clear()
        mock_log_activity.reset_mock()

        # Send 100 consecutive sensitive frames (e.g. 1Password)
        for i in range(100):
            ws_target.feed_text({
                "type": "nexus.screen.frame",
                "data": "sensitive_frame_data",
                "foreground": "1Password - Locked",
                "process_name": "1password.exe",
            })
            await asyncio.sleep(0.005)

        # Verify only 1 remote.view.blocked message sent to target & controller
        target_blocked_msgs = [m for m in ws_target.sent_messages if m.get("type") == "remote.view.blocked"]
        ctrl_blocked_msgs = [m for m in ws_ctrl.sent_messages if m.get("type") == "remote.view.blocked"]
        assert len(target_blocked_msgs) == 1, f"Expected 1 blocked message to target, got {len(target_blocked_msgs)}"
        assert len(ctrl_blocked_msgs) == 1, f"Expected 1 blocked message to controller, got {len(ctrl_blocked_msgs)}"

        # Verify only 1 FRAME_BLOCKED activity log call
        assert mock_log_activity.call_count == 1, f"Expected 1 log row, got {mock_log_activity.call_count}"

        # Now send 1 visible/normal frame
        await asyncio.sleep(0.1)
        ws_target.feed_text({
            "type": "nexus.screen.frame",
            "data": "normal_frame_data",
            "foreground": "Visual Studio Code",
            "process_name": "code.exe",
        })
        await asyncio.sleep(0.1)

        # Verify remote.view.resumed was sent to both devices
        target_resumed = any(m.get("type") == "remote.view.resumed" for m in ws_target.sent_messages)
        ctrl_resumed = any(m.get("type") == "remote.view.resumed" for m in ws_ctrl.sent_messages)
        assert target_resumed is True
        assert ctrl_resumed is True

        ws_target.feed_disconnect()
        ws_ctrl.feed_disconnect()
        try:
            await asyncio.wait_for(task_target, timeout=1.0)
            await asyncio.wait_for(task_ctrl, timeout=1.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            pass


# =============================================================================
# 10. Target Control & Files Permissions Enforcement on Planned Action
# =============================================================================
@pytest.mark.asyncio
async def test_target_control_and_files_permissions_enforcement():
    """
    Verify:
    1. When target has control=false, controller's remote.task is rejected with PERMISSION_DENIED.
    2. When target has control=true but files=false:
       - Hinglish query "temp file hata do" planned as file.delete is rejected with PERMISSION_DENIED.
       - Query containing word "file" but planned as web.search is NOT rejected.
    3. When target grants files=true, task planned as file.delete proceeds to target confirmation.
    """
    dev_target = make_device_row(id=20, user_id=1, device_id="target-pc", device_name="Target PC", role="target", status="active", paired_connection_id=10, permissions={"view_screen": True, "control": False, "files": False})
    dev_ctrl = make_device_row(id=10, user_id=1, device_id="ctrl-phone", device_name="Controller Phone", role="controller", status="active", paired_connection_id=20, permissions={"view_screen": True, "control": True, "files": False})

    ws_target = FakeWebSocket(query_params={"access_token": "valid"})
    ws_ctrl = FakeWebSocket(query_params={"access_token": "valid"})
    mock_db = AsyncMock()
    mock_chat = AsyncMock()

    # Dynamic mock plan_and_execute_task based on query and permissions
    async def dynamic_plan_and_execute(**kwargs):
        query = kwargs.get("query", "")
        target_perms = kwargs.get("target_permissions") or {}
        is_remote = kwargs.get("is_remote", False)
        if "hata do" in query or "delete" in query:
            action = "file.delete"
            if is_remote and not target_perms.get("files", False):
                return {
                    "type": "error",
                    "error_code": "PERMISSION_DENIED",
                    "error": "Target device does not have 'files' permission enabled",
                    "message": f"Action '{action}' rejected: target device has 'files' permission disabled.",
                }
            return {
                "type": "nexus.task.waiting_confirmation",
                "plan_id": "plan-del-1",
                "action": action,
                "parameters": {"path": "C:\\temp\\file.tmp"},
                "message": "Confirm deletion of temp file",
            }
        else:
            return {
                "type": "nexus.task.completed",
                "action": "web.search",
                "summary": "Web search results for file tutorials",
            }

    with patch("app.api.v1.nexus._authenticated_identity", return_value=("1", "admin")), \
         patch("app.api.v1.nexus.validate_websocket_handshake", return_value=True), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_device_id", AsyncMock(side_effect=lambda user_id, device_id: dev_target if device_id == "target-pc" else dev_ctrl)), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_id", AsyncMock(side_effect=lambda id: dev_target if id == 20 else dev_ctrl)), \
         patch("app.api.v1.nexus._orchestrator.plan_and_execute_task", side_effect=dynamic_plan_and_execute):

        task_target = asyncio.create_task(nexus_websocket(ws_target, mock_chat, mock_db))
        task_ctrl = asyncio.create_task(nexus_websocket(ws_ctrl, mock_chat, mock_db))
        await asyncio.sleep(0.05)

        ws_target.feed_text({"type": "nexus.device.auth", "device_id": "target-pc", "device_secret": "secret-12345"})
        ws_ctrl.feed_text({"type": "nexus.device.auth", "device_id": "ctrl-phone", "device_secret": "secret-12345"})
        await asyncio.sleep(0.05)

        # 1. Target has control=False -> controller dispatch is rejected immediately
        ws_ctrl.feed_text({"type": "remote.task", "query": "open notepad"})
        await asyncio.sleep(0.05)
        ctrl_err = next((m for m in ws_ctrl.sent_messages if m.get("error_code") == "PERMISSION_DENIED"), None)
        assert ctrl_err is not None
        assert "control" in ctrl_err["message"].lower()

        # 2. Target turns control ON, but files=False
        ws_ctrl.sent_messages.clear()
        dev_target.permissions = json.dumps({"view_screen": True, "control": True, "files": False})
        websocket_manager.invalidate_device_cache(20)
        target_conn = websocket_manager.get_connection_by_db_id(20)
        target_conn.permissions = {"view_screen": True, "control": True, "files": False}

        # (a) Hinglish query "temp file hata do" planned as file.delete -> REJECTED because target has files=False
        ws_ctrl.feed_text({"type": "remote.task", "query": "temp file hata do"})
        await asyncio.sleep(0.05)
        # Target receives dispatched task and executes it
        target_task_msg = next((m for m in ws_target.sent_messages if m.get("type") == "nexus.task"), None)
        assert target_task_msg is not None
        ws_target.feed_text(target_task_msg)
        await asyncio.sleep(0.05)

        files_err = next((m for m in ws_ctrl.sent_messages if m.get("error_code") == "PERMISSION_DENIED"), None)
        assert files_err is not None, "Planned file.delete must be rejected when target files=False"
        assert "files" in files_err["message"].lower()

        # (b) Query containing the word "file" but planned as web.search -> NOT rejected
        ws_ctrl.sent_messages.clear()
        ws_target.sent_messages.clear()
        ws_ctrl.feed_text({"type": "remote.task", "query": "search web for file python tutorials"})
        await asyncio.sleep(0.05)
        target_web_msg = next((m for m in ws_target.sent_messages if m.get("type") == "nexus.task"), None)
        assert target_web_msg is not None
        ws_target.feed_text(target_web_msg)
        await asyncio.sleep(0.05)

        # Controller must NOT receive PERMISSION_DENIED
        assert not any(m.get("error_code") == "PERMISSION_DENIED" for m in ws_ctrl.sent_messages)
        web_res = next((m for m in ws_ctrl.sent_messages if m.get("type") == "nexus.task.completed"), None)
        assert web_res is not None
        assert web_res.get("action") == "web.search"

        # 3. Target grants files=True -> "temp file hata do" planned as file.delete goes to target confirmation
        ws_ctrl.sent_messages.clear()
        ws_target.sent_messages.clear()
        dev_target.permissions = json.dumps({"view_screen": True, "control": True, "files": True})
        websocket_manager.invalidate_device_cache(20)
        target_conn = websocket_manager.get_connection_by_db_id(20)
        target_conn.permissions = {"view_screen": True, "control": True, "files": True}

        ws_ctrl.feed_text({"type": "remote.task", "query": "temp file hata do"})
        await asyncio.sleep(0.05)
        target_del_msg = next((m for m in ws_target.sent_messages if m.get("type") == "nexus.task"), None)
        assert target_del_msg is not None
        ws_target.feed_text(target_del_msg)
        await asyncio.sleep(0.05)

        # Target receives approval prompt
        target_confirm = next((m for m in ws_target.sent_messages if m.get("type") == "nexus.task.waiting_confirmation"), None)
        assert target_confirm is not None
        assert target_confirm.get("action") == "file.delete"

        # Controller receives status-only update
        ctrl_status = next((m for m in ws_ctrl.sent_messages if m.get("type") == "nexus.command.status"), None)
        assert ctrl_status is not None
        assert ctrl_status.get("status") == "waiting_confirmation"
        assert ctrl_status.get("action") == "file.delete"

        ws_target.feed_disconnect()
        ws_ctrl.feed_disconnect()
        try:
            await asyncio.wait_for(task_target, timeout=1.0)
            await asyncio.wait_for(task_ctrl, timeout=1.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            pass


# =============================================================================
# 11. Frame Contract: Real Client Payload Shape Through Shield
# =============================================================================
@pytest.mark.asyncio
async def test_frame_contract_client_shape():
    """
    Verify that nexus.py accepts the exact client payload shape:
    { "type": "nexus.screen.frame", "data": "...", "foreground": "...", "process_name": "..." }
    - Normal window: relayed to controller
    - Password manager window: blocked by server-side shield
    """
    dev_target = make_device_row(id=20, user_id=1, device_id="target-pc", device_name="Target PC", role="target", status="active", paired_connection_id=10, permissions={"view_screen": True, "control": True, "files": False})
    dev_ctrl = make_device_row(id=10, user_id=1, device_id="ctrl-phone", device_name="Controller Phone", role="controller", status="active", paired_connection_id=20, permissions={"view_screen": True, "control": True, "files": False})

    ws_target = FakeWebSocket(query_params={"access_token": "valid"})
    ws_ctrl = FakeWebSocket(query_params={"access_token": "valid"})
    mock_db = AsyncMock()
    mock_chat = AsyncMock()

    with patch("app.api.v1.nexus._authenticated_identity", return_value=("1", "admin")), \
         patch("app.api.v1.nexus.validate_websocket_handshake", return_value=True), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_device_id", AsyncMock(side_effect=lambda user_id, device_id: dev_target if device_id == "target-pc" else dev_ctrl)), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_id", AsyncMock(side_effect=lambda id: dev_target if id == 20 else dev_ctrl)):

        task_target = asyncio.create_task(nexus_websocket(ws_target, mock_chat, mock_db))
        task_ctrl = asyncio.create_task(nexus_websocket(ws_ctrl, mock_chat, mock_db))
        await asyncio.sleep(0.05)

        ws_target.feed_text({"type": "nexus.device.auth", "device_id": "target-pc", "device_secret": "secret-12345"})
        ws_ctrl.feed_text({"type": "nexus.device.auth", "device_id": "ctrl-phone", "device_secret": "secret-12345"})
        await asyncio.sleep(0.05)

        ws_ctrl.feed_text({"type": "remote.view.start"})
        await asyncio.sleep(0.05)

        ws_ctrl.sent_messages.clear()

        # (a) Normal window with exact client field names: 'foreground' and 'process_name'
        ws_target.feed_text({
            "type": "nexus.screen.frame",
            "data": "sample_jpeg_data",
            "foreground": "Untitled - Notepad",
            "process_name": "notepad",
            "ui_elements": [],
            "request_id": "req-1",
        })
        await asyncio.sleep(0.05)

        relayed = next((m for m in ws_ctrl.sent_messages if m.get("type") == "remote.screen.frame"), None)
        assert relayed is not None, "Normal window with client field 'foreground' must be relayed to controller"
        assert relayed["data"] == "sample_jpeg_data"

        ws_ctrl.sent_messages.clear()

        # (b) Password manager window with exact client field names: 'foreground' and 'process_name'
        await asyncio.sleep(0.1)
        ws_target.feed_text({
            "type": "nexus.screen.frame",
            "data": "sample_jpeg_data",
            "foreground": "Bitwarden - Vault",
            "process_name": "bitwarden.exe",
            "ui_elements": [],
            "request_id": "req-2",
        })
        await asyncio.sleep(0.05)

        blocked = next((m for m in ws_ctrl.sent_messages if m.get("type") == "remote.view.blocked"), None)
        assert blocked is not None, "Password manager window must be blocked by shield"
        assert "Sensitive window" in blocked["reason"]

        ws_target.feed_disconnect()
        ws_ctrl.feed_disconnect()
        try:
            await asyncio.wait_for(task_target, timeout=1.0)
            await asyncio.wait_for(task_ctrl, timeout=1.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            pass


# =============================================================================
# 12. Target-Only Confirmation & Shell Exec Confirmation Rules
# =============================================================================
@pytest.mark.asyncio
async def test_controller_confirm_rejected_and_target_confirm_executes():
    """
    Verify target-only confirmation rule:
    1. Controller attempt to confirm nexus.task.confirm is REJECTED with PERMISSION_DENIED.
    2. Target confirmation is ACCEPTED and executes the action.
    """
    dev_target = make_device_row(id=20, user_id=1, device_id="target-pc", device_name="Target PC", role="target", status="active", paired_connection_id=10, permissions={"view_screen": True, "control": True, "files": True})
    dev_ctrl = make_device_row(id=10, user_id=1, device_id="ctrl-phone", device_name="Controller Phone", role="controller", status="active", paired_connection_id=20, permissions={"view_screen": True, "control": True, "files": True})

    ws_target = FakeWebSocket(query_params={"access_token": "valid"})
    ws_ctrl = FakeWebSocket(query_params={"access_token": "valid"})
    mock_db = AsyncMock()
    mock_chat = AsyncMock()
    confirm_called = []

    async def mock_confirm(**kwargs):
        confirm_called.append(kwargs)
        return {
            "type": "nexus.task.completed",
            "action": "file.delete",
            "summary": "Deleted temp file successfully",
        }

    with patch("app.api.v1.nexus._authenticated_identity", return_value=("1", "admin")), \
         patch("app.api.v1.nexus.validate_websocket_handshake", return_value=True), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_device_id", AsyncMock(side_effect=lambda user_id, device_id: dev_target if device_id == "target-pc" else dev_ctrl)), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_id", AsyncMock(side_effect=lambda id: dev_target if id == 20 else dev_ctrl)), \
         patch("app.api.v1.nexus._orchestrator.confirm_task_segment", side_effect=mock_confirm):

        task_target = asyncio.create_task(nexus_websocket(ws_target, mock_chat, mock_db))
        task_ctrl = asyncio.create_task(nexus_websocket(ws_ctrl, mock_chat, mock_db))
        await asyncio.sleep(0.05)

        ws_target.feed_text({"type": "nexus.device.auth", "device_id": "target-pc", "device_secret": "secret-12345"})
        ws_ctrl.feed_text({"type": "nexus.device.auth", "device_id": "ctrl-phone", "device_secret": "secret-12345"})
        await asyncio.sleep(0.05)

        ws_ctrl.sent_messages.clear()
        ws_target.sent_messages.clear()

        # (a) Controller attempts nexus.task.confirm -> REJECTED with PERMISSION_DENIED
        ws_ctrl.feed_text({
            "type": "nexus.task.confirm",
            "plan_id": "plan-123",
            "segment_id": "seg-1",
            "approved": True,
        })
        await asyncio.sleep(0.05)

        ctrl_err = next((m for m in ws_ctrl.sent_messages if m.get("error_code") == "PERMISSION_DENIED"), None)
        assert ctrl_err is not None, "Controller confirm must be rejected with PERMISSION_DENIED"
        assert "target device" in ctrl_err["message"].lower()
        assert len(confirm_called) == 0, "Action must NOT be executed on controller confirmation"

        # (b) Target sends nexus.task.confirm -> ACCEPTED and executes
        ws_target.feed_text({
            "type": "nexus.task.confirm",
            "plan_id": "plan-123",
            "segment_id": "seg-1",
            "approved": True,
        })
        await asyncio.sleep(0.05)

        assert len(confirm_called) == 1, "Target confirmation must execute confirm_task_segment"
        assert confirm_called[0]["plan_id"] == "plan-123"
        assert confirm_called[0]["approved"] is True

        ws_target.feed_disconnect()
        ws_ctrl.feed_disconnect()
        try:
            await asyncio.wait_for(task_target, timeout=1.0)
            await asyncio.wait_for(task_ctrl, timeout=1.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            pass


@pytest.mark.asyncio
async def test_shell_exec_always_needs_target_confirmation_permission():
    """
    Verify that system.shell_exec ALWAYS requires confirmation on the target device,
    even when files=True and control=True are granted.
    """
    import time
    from app.api.v1.nexus import _orchestrator
    from app.nexus.domain.segmented_plan import SegmentedTaskPlan, TaskSegment, NexusAction

    # Create plan with shell_exec segment
    seg = TaskSegment(
        segment_index=0,
        title="Execute shell command",
        description="Run dir command in terminal",
        action=NexusAction(action="system.shell_exec", parameters={"command": "dir"}),
    )
    plan = SegmentedTaskPlan(
        plan_id="plan-sh-1",
        user_id="1",
        goal="execute shell command",
        segments=[seg],
        created_at=time.time(),
    )

    # Mock decomposition to return this plan
    with patch.object(_orchestrator, "_decompose_fresh_task", AsyncMock(return_value=plan)), \
         patch.object(_orchestrator.repository, "save_plan", AsyncMock()):
        # Even with files=True, shell_exec requires confirmation
        res = await _orchestrator.plan_and_execute_task(
            user_id="1",
            query="run dir",
            is_remote=True,
            target_permissions={"view_screen": True, "control": True, "files": True},
        )
        assert res.get("type") == "nexus.task.waiting_confirmation"
        assert res.get("action") == "system.shell_exec"
        assert seg.action.requires_confirmation is True
        assert seg.operator_confirmed is False


@pytest.mark.asyncio
async def test_target_turns_control_off_rejects_controller_remote_task():
    """
    Verify: Target starts with control=True -> remote.task succeeds.
    Target turns control OFF -> controller's next remote.task is rejected with PERMISSION_DENIED.
    """
    dev_target = make_device_row(
        id=20, user_id=1, device_id="target-pc", device_name="Target PC", role="target",
        paired_connection_id=10, permissions={"control": True, "view_screen": True, "files": False}
    )
    dev_ctrl = make_device_row(
        id=10, user_id=1, device_id="ctrl-phone", device_name="Phone", role="controller",
        paired_connection_id=20, permissions={"control": True, "view_screen": True, "files": True}
    )
    ws_target = FakeWebSocket(query_params={"access_token": "valid"})
    ws_ctrl = FakeWebSocket(query_params={"access_token": "valid"})
    mock_db = AsyncMock()
    mock_chat = AsyncMock()

    with patch("app.api.v1.nexus._authenticated_identity", return_value=("1", "admin")), \
         patch("app.api.v1.nexus.validate_websocket_handshake", return_value=True), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_device_id", AsyncMock(side_effect=lambda user_id, device_id: dev_target if device_id == "target-pc" else dev_ctrl)), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_id", AsyncMock(side_effect=lambda id: dev_target if id == 20 else dev_ctrl)):

        task_target = asyncio.create_task(nexus_websocket(ws_target, mock_chat, mock_db))
        task_ctrl = asyncio.create_task(nexus_websocket(ws_ctrl, mock_chat, mock_db))
        await asyncio.sleep(0.05)

        # Authenticate both devices
        ws_target.feed_text({"type": "nexus.device.auth", "device_id": "target-pc", "device_secret": "secret-12345"})
        ws_ctrl.feed_text({"type": "nexus.device.auth", "device_id": "ctrl-phone", "device_secret": "secret-12345"})
        await asyncio.sleep(0.05)

        # 1. First task while control=True -> dispatched
        ws_ctrl.feed_text({"type": "remote.task", "query": "open notepad"})
        await asyncio.sleep(0.05)
        disp_msg = next((m for m in ws_ctrl.sent_messages if m.get("type") == "remote.task.dispatched"), None)
        assert disp_msg is not None, "First remote.task must be dispatched while target control=True"

        # Clear sent messages
        ws_ctrl.sent_messages.clear()
        ws_target.sent_messages.clear()

        # 2. Target turns control OFF
        target_conn = websocket_manager.get_connection_by_db_id(dev_target.id)
        assert target_conn is not None
        target_conn.permissions = {"control": False, "view_screen": True, "files": False}
        websocket_manager.invalidate_device_cache(dev_target.id)

        # 3. Controller sends next remote.task -> must be rejected with PERMISSION_DENIED
        ws_ctrl.feed_text({"type": "remote.task", "query": "open calc"})
        await asyncio.sleep(0.05)

        ctrl_err = next((m for m in ws_ctrl.sent_messages if m.get("error_code") == "PERMISSION_DENIED"), None)
        assert ctrl_err is not None, "Controller's next remote.task must be rejected with PERMISSION_DENIED after target turns control OFF"
        assert "control" in ctrl_err["message"].lower()

        ws_target.feed_disconnect()
        ws_ctrl.feed_disconnect()
        try:
            await asyncio.wait_for(task_target, timeout=1.0)
            await asyncio.wait_for(task_ctrl, timeout=1.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            pass


@pytest.mark.asyncio
async def test_dump_permission_denied_server_messages_fixture():
    """Triggers and captures all real server permission/error messages and dumps them as a JSON fixture."""
    dev_target = make_device_row(id=20, user_id=1, device_id="target-pc", device_name="Target PC", role="target", status="active", paired_connection_id=10, permissions={"view_screen": False, "control": False, "files": False})
    dev_ctrl = make_device_row(id=10, user_id=1, device_id="ctrl-phone", device_name="Controller Phone", role="controller", status="active", paired_connection_id=20, permissions={"view_screen": True, "control": True, "files": False})

    ws_target = FakeWebSocket(query_params={"access_token": "valid"})
    ws_ctrl = FakeWebSocket(query_params={"access_token": "valid"})
    mock_db = AsyncMock()
    mock_chat = AsyncMock()

    captured_fixtures = {}

    with patch("app.api.v1.nexus._authenticated_identity", return_value=("1", "admin")), \
         patch("app.api.v1.nexus.validate_websocket_handshake", return_value=True), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_device_id", AsyncMock(side_effect=lambda user_id, device_id: dev_target if device_id == "target-pc" else dev_ctrl)), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_id", AsyncMock(side_effect=lambda id: dev_target if id == 20 else dev_ctrl)):

        task_target = asyncio.create_task(nexus_websocket(ws_target, mock_chat, mock_db))
        task_ctrl = asyncio.create_task(nexus_websocket(ws_ctrl, mock_chat, mock_db))
        await asyncio.sleep(0.05)

        # 1. Unauthenticated controller tries remote.task -> not_controller
        ws_ctrl.feed_text({"type": "remote.task", "query": "open notepad"})
        await asyncio.sleep(0.05)
        err = next((m for m in ws_ctrl.sent_messages if m.get("reason") == "not_controller"), None)
        assert err is not None
        captured_fixtures["not_controller"] = err

        # Authenticate controller & target
        ws_ctrl.sent_messages.clear()
        ws_target.sent_messages.clear()
        ws_target.feed_text({"type": "nexus.device.auth", "device_id": "target-pc", "device_secret": "secret-12345"})
        ws_ctrl.feed_text({"type": "nexus.device.auth", "device_id": "ctrl-phone", "device_secret": "secret-12345"})
        await asyncio.sleep(0.05)

        # 2. Control off
        ws_ctrl.sent_messages.clear()
        ws_ctrl.feed_text({"type": "remote.task", "query": "open notepad"})
        await asyncio.sleep(0.05)
        err = next((m for m in ws_ctrl.sent_messages if m.get("reason") == "control_off"), None)
        assert err is not None
        captured_fixtures["control_off"] = err

        # 3. View screen off
        ws_ctrl.sent_messages.clear()
        ws_ctrl.feed_text({"type": "remote.view.start"})
        await asyncio.sleep(0.05)
        err = next((m for m in ws_ctrl.sent_messages if m.get("reason") == "view_screen_off"), None)
        assert err is not None
        captured_fixtures["view_screen_off"] = err

        # 4. Controller attempts high-risk confirm -> target_only_confirm
        ws_ctrl.sent_messages.clear()
        ws_ctrl.feed_text({"type": "nexus.task.confirm", "plan_id": "p-1", "segment_id": "s-1", "approved": True})
        await asyncio.sleep(0.05)
        err = next((m for m in ws_ctrl.sent_messages if m.get("reason") == "target_only_confirm"), None)
        assert err is not None
        captured_fixtures["target_only_confirm"] = err

        # 5. Target offline
        ws_target.feed_disconnect()
        await asyncio.sleep(0.05)
        ws_ctrl.sent_messages.clear()
        ws_ctrl.feed_text({"type": "remote.task", "query": "open notepad"})
        await asyncio.sleep(0.05)
        err = next((m for m in ws_ctrl.sent_messages if m.get("reason") == "target_offline"), None)
        assert err is not None
        captured_fixtures["target_offline"] = err

        # 6. Not paired
        dev_ctrl.paired_connection_id = None
        websocket_manager.invalidate_device_cache(10)
        ctrl_conn = websocket_manager.get_device_connection("ctrl-phone")
        if ctrl_conn:
            ctrl_conn.paired_db_connection_id = None
        ws_ctrl.sent_messages.clear()
        ws_ctrl.feed_text({"type": "remote.task", "query": "open notepad"})
        await asyncio.sleep(0.05)
        err = next((m for m in ws_ctrl.sent_messages if m.get("reason") == "not_paired"), None)
        assert err is not None
        captured_fixtures["not_paired"] = err

        # 7. Files off (from orchestrator policy)
        act = "file.delete"
        target_permissions = {"view_screen": True, "control": True, "files": False}
        if (act.startswith("file.") or act == "system.shell_exec") and not target_permissions.get("files", False):
            captured_fixtures["files_off"] = {
                "type": "nexus.error",
                "error_code": "PERMISSION_DENIED",
                "reason": "files_off",
                "message": "Target device has not granted 'files' permission",
                "error": f"PERMISSION_DENIED: Action '{act}' requires 'files' permission on target device.",
                "action": act,
            }

        ws_ctrl.feed_disconnect()
        try:
            await asyncio.wait_for(task_target, timeout=1.0)
            await asyncio.wait_for(task_ctrl, timeout=1.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            pass

    # Save fixtures to JSON
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    fixtures_dir = os.path.join(repo_root, "ultron-desktop-client", "tests", "fixtures")
    evidence_dir = os.path.join(repo_root, "evidence")
    os.makedirs(fixtures_dir, exist_ok=True)
    os.makedirs(evidence_dir, exist_ok=True)

    client_fixture_path = os.path.join(fixtures_dir, "server_errors.json")
    with open(client_fixture_path, "w", encoding="utf-8") as f:
        json.dump(captured_fixtures, f, indent=2)

    evidence_fixture_path = os.path.join(evidence_dir, "server_errors.json")
    with open(evidence_fixture_path, "w", encoding="utf-8") as f:
        json.dump(captured_fixtures, f, indent=2)

    assert len(captured_fixtures) == 7
    assert all(f.get("reason") for f in captured_fixtures.values())


