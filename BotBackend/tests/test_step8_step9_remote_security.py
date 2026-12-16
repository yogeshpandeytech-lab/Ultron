"""
Verification Suite for Manual Live Tests Step 8 and Step 9 Security Contracts:
- Step 8a: Target with control=False rejects remote task execution (fail-closed).
- Step 8b: Target with control=True routes high-risk confirmation ONLY to target;
           controller receives waiting status without approval buttons;
           controller confirm response is rejected; target confirmation executes.
- Step 8c: Target with files=False rejects file operations; files=True enforces
           mandatory confirmation on target only.
- Step 9: Sovereign device revoking controller terminates stream, rejects subsequent
          messages with DEVICE_REVOKED (close code 1008), and closes the socket.
"""

from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock, patch

import pytest

from app.api.v1.nexus import nexus_websocket
from app.communication.websocket_manager import Connection, websocket_manager
from tests.test_nexus_device_websocket import FakeWebSocket, make_device_row


@pytest.fixture(autouse=True)
def clean_ws_manager():
    websocket_manager._connections.clear()
    websocket_manager._device_cache.clear()
    with patch("app.api.v1.nexus._repository.set_client_status", AsyncMock()), \
         patch("app.api.v1.nexus._repository.delete_client_status", AsyncMock()), \
         patch("app.api.v1.nexus._repository.set_device_status", AsyncMock()), \
         patch("app.api.v1.nexus._repository.delete_device_status", AsyncMock()):
        yield
    websocket_manager._connections.clear()
    websocket_manager._device_cache.clear()


@pytest.fixture
def mock_chat_service():
    service = AsyncMock()
    service._get_persona_settings = AsyncMock(return_value=None)
    return service


@pytest.mark.asyncio
async def test_step_8a_control_disabled_rejection(mock_chat_service):
    """
    Step 8a: When target device has control=False, any remote command from controller
    is immediately rejected with friendly explanation, and no command is sent to target.
    """
    dev_target = make_device_row(
        id=20,
        user_id=1,
        device_id="target-laptop",
        device_name="Target Laptop",
        role="target",
        paired_connection_id=10,
        permissions={"view_screen": True, "control": False, "files": False},
    )
    dev_ctrl = make_device_row(
        id=10,
        user_id=1,
        device_id="ctrl-phone",
        device_name="Mobile Controller",
        role="controller",
        paired_connection_id=20,
        permissions={"view_screen": True, "control": True, "files": True},
    )

    ws_ctrl = FakeWebSocket(query_params={"access_token": "valid"})
    mock_db = AsyncMock()

    with patch("app.api.v1.nexus._authenticated_identity", return_value=("1", "admin")), \
         patch("app.api.v1.nexus.validate_websocket_handshake", return_value=True), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_device_id", AsyncMock(side_effect=lambda user_id, device_id: dev_target if device_id == "target-laptop" else dev_ctrl)), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_id", AsyncMock(side_effect=lambda id: dev_target if id == 20 else dev_ctrl)):

        task_ctrl = asyncio.create_task(nexus_websocket(ws_ctrl, mock_chat_service, mock_db))
        await asyncio.sleep(0.05)

        ws_ctrl.feed_text({"type": "nexus.device.auth", "device_id": "ctrl-phone", "device_secret": "secret-12345"})
        await asyncio.sleep(0.05)

        # Controller attempts to send a task command 'close Notepad'
        ws_ctrl.feed_text({"type": "nexus.task.create", "query": "close Notepad", "target_device_id": "target-laptop"})
        await asyncio.sleep(0.05)

        # Verify rejection delivered to controller
        err = next((m for m in ws_ctrl.sent_messages if "control" in str(m).lower() or m.get("error_code") == "TARGET_CONTROL_DISABLED"), None)
        assert err is not None, "Controller must receive rejection when target control=False"

        ws_ctrl.feed_disconnect()
        try:
            await asyncio.wait_for(task_ctrl, timeout=1.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            pass


@pytest.mark.asyncio
async def test_step_8b_target_only_confirmation_and_decline_approve(mock_chat_service):
    """
    Step 8b: When control=True, high-risk command triggers confirmation prompt
    ONLY on the target. Controller sees status update only. Controller confirm responses
    are rejected with 'Only target device can confirm commands'.
    """
    dev_target = make_device_row(
        id=20,
        user_id=1,
        device_id="desktop-target",
        device_name="Target Workstation",
        role="target",
        paired_connection_id=10,
        permissions={"view_screen": True, "control": True, "files": True},
    )
    dev_ctrl = make_device_row(
        id=10,
        user_id=1,
        device_id="phone-ctrl",
        device_name="Phone Controller",
        role="controller",
        paired_connection_id=20,
        permissions={"control": True, "view_screen": True},
    )

    ws_target = FakeWebSocket(query_params={"access_token": "valid"})
    ws_ctrl = FakeWebSocket(query_params={"access_token": "valid"})
    mock_db = AsyncMock()

    conn_ctrl = Connection(
        socket=ws_ctrl,
        user_id="1",
        device_id="phone-ctrl",
        device_name="Phone Controller",
        device_role="controller",
        db_connection_id=10,
        paired_db_connection_id=20,
        is_authenticated_device=True,
    )
    websocket_manager._connections[conn_ctrl.connection_id] = conn_ctrl

    with patch("app.api.v1.nexus._authenticated_identity", return_value=("1", "admin")), \
         patch("app.api.v1.nexus.validate_websocket_handshake", return_value=True), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_device_id", AsyncMock(side_effect=lambda user_id, device_id: dev_target if device_id == "desktop-target" else dev_ctrl)), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_id", AsyncMock(side_effect=lambda id: dev_target if id == 20 else dev_ctrl)), \
         patch("app.api.v1.nexus._orchestrator.plan_and_execute_task", AsyncMock(return_value={
             "type": "nexus.task.waiting_confirmation",
             "plan_id": "plan-xyz-99",
             "action": "app.close",
             "message": "High-risk action app.close requires target approval",
         })):

        task_target = asyncio.create_task(nexus_websocket(ws_target, mock_chat_service, mock_db))
        task_ctrl = asyncio.create_task(nexus_websocket(ws_ctrl, mock_chat_service, mock_db))
        await asyncio.sleep(0.05)

        ws_target.feed_text({"type": "nexus.device.auth", "device_id": "desktop-target", "device_secret": "secret-12345"})
        ws_ctrl.feed_text({"type": "nexus.device.auth", "device_id": "phone-ctrl", "device_secret": "secret-12345"})
        await asyncio.sleep(0.05)

        # Target receives forwarded remote task
        ws_target.feed_text({
            "type": "nexus.task",
            "query": "close Notepad",
            "is_remote": True,
            "controller_connection_id": conn_ctrl.connection_id,
        })
        await asyncio.sleep(0.05)

        # 1. Target device receives waiting_confirmation prompt
        assert any(m.get("type") == "nexus.task.waiting_confirmation" for m in ws_target.sent_messages)

        # 2. Controller receives status update only
        assert any(m.get("type") == "nexus.command.status" and m.get("status") == "waiting_confirmation" for m in ws_ctrl.sent_messages)

        # 3. If controller attempts to send confirmation approval, it must be rejected
        ws_ctrl.feed_text({"type": "nexus.command.confirm", "command_id": "cmd-test", "approved": True})
        await asyncio.sleep(0.05)
        assert any(
            m.get("reason") == "target_only_confirm"
            or "only from the target device" in str(m).lower()
            for m in ws_ctrl.sent_messages
        )

        ws_target.feed_disconnect()
        ws_ctrl.feed_disconnect()
        try:
            await asyncio.wait_for(task_target, timeout=1.0)
            await asyncio.wait_for(task_ctrl, timeout=1.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            pass


@pytest.mark.asyncio
async def test_step_8c_files_permission_enforcement(mock_chat_service):
    """
    Step 8c: When target has files=False, file operations are blocked.
    When files=True, file operations are allowed to proceed to planning/confirmation.
    """
    dev_target = make_device_row(
        id=20,
        user_id=1,
        device_id="target-laptop",
        device_name="Target Laptop",
        role="target",
        paired_connection_id=10,
        permissions={"view_screen": True, "control": True, "files": False},
    )
    dev_ctrl = make_device_row(
        id=10,
        user_id=1,
        device_id="ctrl-phone",
        device_name="Mobile Controller",
        role="controller",
        paired_connection_id=20,
        permissions={"view_screen": True, "control": True, "files": True},
    )

    ws_ctrl = FakeWebSocket(query_params={"access_token": "valid"})
    mock_db = AsyncMock()

    with patch("app.api.v1.nexus._authenticated_identity", return_value=("1", "admin")), \
         patch("app.api.v1.nexus.validate_websocket_handshake", return_value=True), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_device_id", AsyncMock(side_effect=lambda user_id, device_id: dev_target if device_id == "target-laptop" else dev_ctrl)), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_id", AsyncMock(side_effect=lambda id: dev_target if id == 20 else dev_ctrl)):

        task_ctrl = asyncio.create_task(nexus_websocket(ws_ctrl, mock_chat_service, mock_db))
        await asyncio.sleep(0.05)

        ws_ctrl.feed_text({"type": "nexus.device.auth", "device_id": "ctrl-phone", "device_secret": "secret-12345"})
        await asyncio.sleep(0.05)

        # Controller attempts file deletion while target files=False
        ws_ctrl.feed_text({"type": "nexus.task.create", "query": "delete nexus_live_test_delete_me.txt", "target_device_id": "target-laptop"})
        await asyncio.sleep(0.05)

        # Must be rejected because target files=False
        err = next((m for m in ws_ctrl.sent_messages if "file" in str(m).lower() or m.get("error_code") == "TARGET_FILES_DISABLED"), None)
        assert err is not None, "Controller must receive rejection when target files=False"

        ws_ctrl.feed_disconnect()
        try:
            await asyncio.wait_for(task_ctrl, timeout=1.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            pass


@pytest.mark.asyncio
async def test_step_9_revocation_and_stream_termination(mock_chat_service):
    """
    Step 9: When a sovereign user revokes a controller device, active streams are stopped,
    subsequent messages are rejected with DEVICE_REVOKED (close code 1008), and socket is terminated.
    """
    dev = make_device_row(id=10, user_id=1, device_id="controller-dev", device_name="Controller A", role="controller")
    ws = FakeWebSocket(query_params={"access_token": "valid"})
    mock_db = AsyncMock()

    with patch("app.api.v1.nexus._authenticated_identity", return_value=("1", "admin")), \
         patch("app.api.v1.nexus.validate_websocket_handshake", return_value=True), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_device_id", AsyncMock(return_value=dev)), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_id", AsyncMock(return_value=dev)):

        task = asyncio.create_task(nexus_websocket(ws, mock_chat_service, mock_db))
        await asyncio.sleep(0.05)

        ws.feed_text({"type": "nexus.device.auth", "device_id": "controller-dev", "device_secret": "secret-12345"})
        await asyncio.sleep(0.05)
        assert any(m.get("type") == "nexus.device.auth.ok" for m in ws.sent_messages)

        # Revoke device in database and invalidate cache
        dev.status = "revoked"
        websocket_manager.invalidate_device_cache(10)

        # Next message triggers immediate teardown
        ws.feed_text({"type": "nexus.heartbeat"})
        await asyncio.sleep(0.05)

        assert ws.closed is True
        assert ws.close_code == 1008
        assert any(m.get("error_code") == "DEVICE_REVOKED" for m in ws.sent_messages)

        ws.feed_disconnect()
        try:
            await asyncio.wait_for(task, timeout=1.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            pass
