"""
Automated live measurement of stream resume latency after sensitive shield unblock.
Measures time (seconds) from the end of a blocked state until the controller
receives the first relayed normal frame.
"""

from __future__ import annotations

import asyncio
import time
from unittest.mock import AsyncMock, patch

import pytest

from app.api.v1.nexus import nexus_websocket
from app.communication.websocket_manager import Connection, websocket_manager
from tests.test_nexus_device_websocket import FakeWebSocket, make_device_row


@pytest.fixture(autouse=True)
def clean_ws_manager():
    websocket_manager._connections.clear()
    websocket_manager._device_cache.clear()
    yield
    websocket_manager._connections.clear()
    websocket_manager._device_cache.clear()


@pytest.mark.asyncio
async def test_measure_resume_delay_after_unblock():
    """
    Test: Measure time from end of sensitive blocked state until controller receives first normal frame.
    """
    mock_chat_service = AsyncMock()
    dev_target = make_device_row(
        id=20,
        user_id=1,
        device_id="target-workstation",
        device_name="Target Workstation",
        role="target",
        paired_connection_id=10,
        permissions={"view_screen": True, "control": True, "files": True},
    )
    dev_ctrl = make_device_row(
        id=10,
        user_id=1,
        device_id="ctrl-browser",
        device_name="Browser Controller",
        role="controller",
        paired_connection_id=20,
        permissions={"view_screen": True, "control": True, "files": True},
    )

    ws_target = FakeWebSocket(query_params={"access_token": "valid"})
    ws_ctrl = FakeWebSocket(query_params={"access_token": "valid"})
    mock_db = AsyncMock()

    with patch("app.api.v1.nexus._authenticated_identity", return_value=("1", "admin")), \
         patch("app.api.v1.nexus.validate_websocket_handshake", return_value=True), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_device_id", AsyncMock(side_effect=lambda user_id, device_id: dev_target if device_id == "target-workstation" else dev_ctrl)), \
         patch("app.repository.sql.device_repo.DeviceRepository.get_by_id", AsyncMock(side_effect=lambda id: dev_target if id == 20 else dev_ctrl)):

        task_target = asyncio.create_task(nexus_websocket(ws_target, mock_chat_service, mock_db))
        task_ctrl = asyncio.create_task(nexus_websocket(ws_ctrl, mock_chat_service, mock_db))
        await asyncio.sleep(0.1)

        # Authenticate both devices
        ws_target.feed_text({"type": "nexus.device.auth", "device_id": "target-workstation", "device_secret": "secret-12345"})
        ws_ctrl.feed_text({"type": "nexus.device.auth", "device_id": "ctrl-browser", "device_secret": "secret-12345"})
        await asyncio.sleep(0.1)

        # Controller starts viewing
        ws_ctrl.feed_text({"type": "remote.view.start"})
        await asyncio.sleep(0.1)

        # 1. Target sends BLOCKED frame (Bitwarden)
        ws_target.feed_text({
            "type": "nexus.screen.frame",
            "data": "",
            "foreground": "*Bitwarden_Vault.txt - Notepad",
            "process_name": "Notepad.exe",
            "class_name": "Notepad",
            "blocked": "sensitive_window",
        })
        await asyncio.sleep(0.1)

        # Verify controller received blocked message
        blocked_msg = next((m for m in ws_ctrl.sent_messages if m.get("type") == "remote.view.blocked"), None)
        assert blocked_msg is not None, "Controller should have received remote.view.blocked"
        assert "sensitive" in blocked_msg["reason"].lower()

        # 2. Blocked state ends -> measure resume time until first relayed frame
        t_unblock_start = time.perf_counter()

        ws_target.feed_text({
            "type": "nexus.screen.frame",
            "data": "data:image/jpeg;base64,safe_jpeg_frame_data_xyz",
            "foreground": "Notepad - notes.txt",
            "process_name": "notepad.exe",
            "class_name": "Notepad",
            "blocked": None,
        })

        # Wait until first frame reaches controller
        first_frame = None
        for _ in range(50):  # poll up to 500ms
            first_frame = next((m for m in ws_ctrl.sent_messages if m.get("type") == "remote.screen.frame"), None)
            if first_frame:
                break
            await asyncio.sleep(0.01)

        t_first_relayed = time.perf_counter()
        elapsed_seconds = t_first_relayed - t_unblock_start

        assert first_frame is not None, "Controller must receive first relayed normal frame after unblock"
        assert first_frame["data"] == "data:image/jpeg;base64,safe_jpeg_frame_data_xyz"

        # Check resumed message sent to controller
        resumed_msg = next((m for m in ws_ctrl.sent_messages if m.get("type") == "remote.view.resumed"), None)
        assert resumed_msg is not None, "Controller must receive remote.view.resumed"

        print(f"\n=======================================================")
        print(f"MEASURED RESUME DELAY: {elapsed_seconds:.4f} seconds ({elapsed_seconds * 1000.0:.2f} ms)")
        print(f"=======================================================\n")

        ws_target.feed_disconnect()
        ws_ctrl.feed_disconnect()
        try:
            await asyncio.wait_for(task_target, timeout=1.0)
            await asyncio.wait_for(task_ctrl, timeout=1.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            pass
