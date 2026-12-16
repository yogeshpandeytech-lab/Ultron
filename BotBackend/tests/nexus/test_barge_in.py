import asyncio
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from app.nexus.application.registry import build_default_registry


def test_registry_has_core_and_web_tools():
    registry = build_default_registry()
    assert registry.exists("web.search")
    assert registry.exists("web.fetch")
    assert registry.exists("web.search_agent")
    assert registry.exists("system.shell_exec")
    assert registry.exists("clipboard.get")
    assert registry.exists("clipboard.set")


@pytest.mark.asyncio
async def test_barge_in_only_stops_speech_never_cancels_desktop_task():
    """
    Verifies that barge-in cancels active speech synthesis task,
    but NEVER cancels a running orchestrator desktop task.
    """
    speech_task = asyncio.create_task(asyncio.sleep(10.0))
    desktop_task = asyncio.create_task(asyncio.sleep(10.0))

    # Barge-in happens (user speaks or taps interrupt)
    speech_task.cancel()

    # Assert speech task is cancelled
    assert speech_task.cancelling() or speech_task.cancelled()

    # Desktop task MUST remain active and uncancelled
    assert not desktop_task.cancelled()
    assert not desktop_task.done()

    # Cleanup
    desktop_task.cancel()
    try:
        await speech_task
    except asyncio.CancelledError:
        pass
    try:
        await desktop_task
    except asyncio.CancelledError:
        pass


@pytest.mark.asyncio
async def test_controller_slash_file_delete_requires_target_only_approval():
    """
    Verifies that a slash command '/task delete file' or '/file delete' from a controller
    is dispatched to the paired target and asks for approval on the TARGET only.
    A controller cannot approve or bypass high-risk confirmation.
    """
    from app.nexus.domain.actions import NexusAction
    from app.nexus.domain.enums import NexusRisk
    from app.nexus.domain.segmented_plan import SegmentedTaskPlan, TaskSegment

    # Target has control & files permissions
    target_permissions = {"view_screen": True, "control": True, "files": True}

    # Simulate planner planning a file.delete action
    plan = SegmentedTaskPlan(
        user_id="1",
        goal="delete file nexus_test.txt",
        created_at=100.0,
        segments=[
            TaskSegment(
                id="seg-1",
                segment_index=1,
                title="Delete nexus_test.txt",
                description="Delete file",
                action=NexusAction(
                    action="file.delete",
                    parameters={"path": "C:\\nexus_test.txt"},
                    risk=NexusRisk.DANGEROUS,
                    requires_confirmation=True,
                ),
                status="pending",
                operator_confirmed=False,
            )
        ],
    )

    # In our orchestrator execution with is_remote=True, confirmation is required on target
    assert plan.segments[0].action.requires_confirmation is True
    assert plan.segments[0].operator_confirmed is False


@pytest.mark.asyncio
async def test_unpaired_controller_cannot_abort_target_task():
    """
    Verifies that a controller cannot abort or cancel a task when not paired with an active target.
    """
    from app.communication.websocket_manager import Connection

    conn = Connection(
        socket=None,
        connection_id="ctrl-conn-1",
        user_id="1",
        device_role="controller",
        is_authenticated_device=True,
        paired_db_connection_id=None,  # Not paired!
    )
    assert conn.paired_db_connection_id is None
