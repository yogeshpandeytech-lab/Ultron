"""A task may only be reported as done when something really ran, and sensitive steps must wait for approval."""

from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.nexus.application.orchestrator import NexusOrchestrator
from app.nexus.application.planner import NexusPlanner
from app.nexus.application.policy import NexusPolicyService
from app.nexus.application.registry import build_default_registry
from app.nexus.infrastructure.workflow_memory_store import WorkflowMemoryStore
from app.utils.llm_output import extract_json_object, is_reasoning_leak, strip_reasoning


def _build(tmp_path, replies, *, result=None, timeout=False):
    registry = build_default_registry()
    queue = list(replies)

    async def llm(_system, _user):
        return queue.pop(0) if queue else "no more replies"

    transport = MagicMock()
    transport.send_to_user = AsyncMock()
    transport.wait_for_command_result = AsyncMock(
        side_effect=asyncio.TimeoutError() if timeout else None,
        return_value=result or {"success": True, "data": {"output": "ok"}},
    )
    repo = MagicMock()
    for name in ("save_command", "update_status", "save_plan", "get_plan", "delete_plan", "save", "get"):
        setattr(repo, name, AsyncMock(return_value=None))
    orch = NexusOrchestrator(
        planner=NexusPlanner(llm_generate=llm, registry=registry),
        policy=NexusPolicyService(registry=registry),
        repository=repo,
        transport=transport,
        workflow_memory=WorkflowMemoryStore(storage_path=tmp_path / "wf.json"),
    )
    orch.create_command_for_action = AsyncMock(return_value=MagicMock(id="c1"))
    return orch, registry


def test_reasoning_is_not_an_answer() -> None:
    assert is_reasoning_leak("Here's a thinking process:\n1. Analyze")
    assert not is_reasoning_leak("Here's a good process for making tea")
    assert strip_reasoning("plan...</think>Hello") == "Hello"
    text = 'Schema {"action": "x"} then:\n```json\n{"action": "app.open", "parameters": {"name": "a{b"}}\n```'
    assert extract_json_object(text, required_key="action")["action"] == "app.open"
    assert extract_json_object("nothing here") is None


@pytest.mark.asyncio
async def test_unreadable_model_reply_is_not_success(tmp_path) -> None:
    orch, _ = _build(tmp_path, ["I will do it now!"] * 5)
    res = await orch.execute_react_loop(user_id="1", goal="export the data and tidy it", _from_planner=True)
    assert res["type"] == "nexus.task.failed"


@pytest.mark.asyncio
async def test_done_without_any_action_is_not_success(tmp_path) -> None:
    done = json.dumps({"done": True, "final_answer": "All done"})
    orch, _ = _build(tmp_path, [done] * 5)
    res = await orch.execute_react_loop(user_id="1", goal="export the data and tidy it", _from_planner=True)
    assert res["type"] == "nexus.task.failed"


@pytest.mark.asyncio
@pytest.mark.parametrize("approved", [True, False])
async def test_email_step_waits_for_approval(tmp_path, approved) -> None:
    email = {"action": "email.send", "parameters": {"to": "a@example.com", "subject": "s", "body": "b"}, "done": False}
    orch, registry = _build(tmp_path, [json.dumps(email), json.dumps({"done": True, "final_answer": "Sent"})])
    handler = AsyncMock(return_value={"ok": True, "sent": True})
    registry.register_handler("email.send", handler)

    wait = await orch.execute_react_loop(user_id="1", goal="write and email the report", _from_planner=True)
    assert wait["type"] == "nexus.task.waiting_confirmation"
    handler.assert_not_called()

    res = await orch.confirm_task_segment(
        user_id="1", plan_id=wait["plan_id"], segment_id=wait["segment_id"], approved=approved
    )
    assert handler.await_count == (1 if approved else 0)
    assert (res["type"] == "nexus.task.completed") is approved


@pytest.mark.asyncio
async def test_silent_desktop_is_reported_as_failure(tmp_path) -> None:
    orch, _ = _build(tmp_path, [], timeout=True)
    res = await orch.plan_and_execute_task(user_id="1", query="open notepad")
    assert res["type"] == "nexus.task.failed"


def test_volume_level_is_never_read_as_mute() -> None:
    from app.nexus.domain.actions import NexusAction

    policy = NexusPolicyService(registry=build_default_registry())
    out = policy.validate(NexusAction(action="system.volume", parameters={"level": "50%"}))
    assert out.parameters["action"] == "set" and out.parameters["level"] == 50


def test_goal_parts_need_a_step_that_can_do_them() -> None:
    from app.nexus.application.orchestrator import _missing_evidence

    opened = [{"action": "app.open"}, {"action": "browser.open_url"}]
    assert _missing_evidence("send a birthday greeting to Ravi on Teams", opened) == "sending"
    assert _missing_evidence("open notepad and type hello", opened) == "typing or writing"
    assert _missing_evidence("open notepad and type hello", [*opened, {"action": "input.type_text"}]) is None
    failed = [{"action": "email.send", "no_op_or_failed": True}]
    assert _missing_evidence("email the report", failed) == "sending"
    assert _missing_evidence("open chrome and play a song", opened) is None
