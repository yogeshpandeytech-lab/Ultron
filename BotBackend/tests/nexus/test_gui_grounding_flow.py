"""Closed-loop GUI agent: accessibility-tree elements must reach the vision prompt and
a `target_id` decision must click the exact element centre."""
import pytest

from app.nexus.application.orchestrator import NexusOrchestrator
from app.nexus.application.planner import NexusPlanner
from app.nexus.application.policy import NexusPolicyService
from app.nexus.application.registry import build_default_registry
from app.nexus.domain.segmented_plan import SegmentedTaskPlan
from app.nexus.infrastructure.transport import MockNexusTransport


class Repo:
    def __init__(self):
        self.commands, self.confirmations = {}, set()

    async def save_command(self, command_id, command, *, created_at):
        self.commands[command_id] = command

    async def get_command(self, command_id):
        return self.commands.get(command_id)

    async def create_confirmation(self, command_id):
        self.confirmations.add(command_id)

    async def remove_confirmation(self, command_id):
        self.confirmations.discard(command_id)

    async def is_confirmation_pending(self, command_id):
        return command_id in self.confirmations


ELEMENTS = [
    {"id": 1, "name": "Address bar", "type": "Edit", "x": 300, "y": 60, "w": 900, "h": 40},
    {"id": 2, "name": "Save", "type": "Button", "x": 1500, "y": 900, "w": 100, "h": 50},
]


class FakeTransport(MockNexusTransport):
    def __init__(self):
        super().__init__()
        self.clicks = []

    async def request_screen(self, user_id, task_id=None, timeout=12.0):
        return {"image_base64": "AAAA", "physical_width": 1920, "physical_height": 1080,
                "ui_elements": ELEMENTS, "foreground": "Untitled - Notepad"}

    async def wait_for_command_result(self, command_id, timeout=15.0):
        return {"command_id": command_id, "success": True, "data": {},
                "screenshot": {"image_base64": "BBBB", "physical_width": 1920, "physical_height": 1080,
                               "ui_elements": ELEMENTS, "foreground": "Untitled - Notepad"}}


@pytest.mark.asyncio
async def test_target_id_click_uses_exact_element_centre_and_prompt_gets_elements():
    seen = []
    decisions = [
        # the vision point is deliberately 40px off; target_id must win
        {"thought": "click save", "action_type": "left_click", "target_label": "x", "target_id": 2,
         "x_norm": 760, "y_norm": 900},
        # the screen did not change after the click, so the first "done" is checked once more
        {"thought": "done", "goal_achieved": True, "action_type": "done"},
        {"thought": "done", "goal_achieved": True, "action_type": "done"},
    ]

    async def vision(**kwargs):
        seen.append(kwargs)
        return decisions.pop(0)

    registry = build_default_registry()
    transport = FakeTransport()
    orch = NexusOrchestrator(
        planner=NexusPlanner(llm_generate=None, registry=registry),
        policy=NexusPolicyService(registry=registry),
        repository=Repo(),
        transport=transport,
        vision_analyze=vision,
    )
    plan = SegmentedTaskPlan(user_id="7", goal="save the file", gui_goal="click Save", execution_mode="gui", created_at=0.0)
    result = await orch._execute_closed_loop_gui_agent(plan)

    assert result["type"] == "nexus.task.completed"
    assert len(seen) == 3 and not decisions  # click, unproven "done", confirmed "done"
    # elements and foreground window reached the vision call
    assert 'Button "Save"' in seen[0]["ui_elements_text"]
    assert seen[0]["foreground_window"] == "Untitled - Notepad"
    # second turn also had fresh elements (taken from the command's attached screenshot)
    assert 'Edit "Address bar"' in seen[1]["ui_elements_text"]
    # the click landed on the exact centre of element 2 -> (1550, 925)
    click = [s for s in plan.segments if s.action.action == "input.mouse_click"][0]
    assert (click.action.parameters["x"], click.action.parameters["y"]) == (1550, 925)
    assert click.title.endswith("Save")


@pytest.mark.asyncio
async def test_without_elements_behaviour_is_unchanged():
    class Bare(FakeTransport):
        async def request_screen(self, user_id, task_id=None, timeout=12.0):
            return {"image_base64": "AAAA", "physical_width": 1000, "physical_height": 1000}

        async def wait_for_command_result(self, command_id, timeout=15.0):
            return {"success": True, "data": {}}

    calls = []

    async def vision(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            return {"action_type": "left_click", "target_label": "t", "x_norm": 250, "y_norm": 750}
        return {"goal_achieved": True, "action_type": "done"}

    registry = build_default_registry()
    orch = NexusOrchestrator(planner=NexusPlanner(llm_generate=None, registry=registry),
                             policy=NexusPolicyService(registry=registry), repository=Repo(),
                             transport=Bare(), vision_analyze=vision)
    plan = SegmentedTaskPlan(user_id="7", goal="g", gui_goal="g", execution_mode="gui", created_at=0.0)
    await orch._execute_closed_loop_gui_agent(plan)
    assert "ui_elements_text" not in calls[0]
    click = [s for s in plan.segments if s.action.action == "input.mouse_click"][0]
    assert (click.action.parameters["x"], click.action.parameters["y"]) == (250, 750)


# ---------------------------------------------------------------------------
# Operator confirmation for sensitive steps (app.close, file.*, shell_exec)
# ---------------------------------------------------------------------------
from app.nexus.domain.actions import NexusAction
from app.nexus.domain.segmented_plan import TaskSegment


class RecordingTransport(MockNexusTransport):
    async def wait_for_command_result(self, command_id, timeout=15.0):
        return {"command_id": command_id, "success": True, "data": "closed"}


def _confirm_orchestrator():
    registry = build_default_registry()
    transport = RecordingTransport()
    orch = NexusOrchestrator(planner=NexusPlanner(llm_generate=None, registry=registry),
                             policy=NexusPolicyService(registry=registry), repository=Repo(),
                             transport=transport, vision_analyze=None)
    action = orch.policy.validate(NexusAction(action="app.close", parameters={"app": "notepad"}))
    plan = SegmentedTaskPlan(user_id="7", goal="close notepad", created_at=0.0,
                             segments=[TaskSegment(segment_index=1, title="Close Notepad", description="",
                                                   action=action)])
    orch._active_plans[plan.plan_id] = plan
    return orch, plan, transport


@pytest.mark.asyncio
async def test_sensitive_step_pauses_then_runs_after_approval():
    orch, plan, transport = _confirm_orchestrator()
    paused = await orch._execute_plan_segments(plan)
    assert paused["type"] == "nexus.task.waiting_confirmation" and paused["risk"] == "sensitive"
    assert not [e for e in transport.events if e["event"]["type"] == "nexus.command.requested"]

    done = await orch.confirm_task_segment(user_id="7", plan_id=plan.plan_id,
                                           segment_id=paused["segment_id"], approved=True)
    assert done["type"] == "nexus.task.completed"
    sent = [e["event"] for e in transport.events if e["event"]["type"] == "nexus.command.requested"]
    assert len(sent) == 1 and sent[0]["action"] == "app.close"


@pytest.mark.asyncio
async def test_denied_step_cancels_and_never_dispatches():
    orch, plan, transport = _confirm_orchestrator()
    paused = await orch._execute_plan_segments(plan)
    out = await orch.confirm_task_segment(user_id="7", plan_id=plan.plan_id,
                                          segment_id=paused["segment_id"], approved=False)
    assert out["type"] == "nexus.task.cancelled" and plan.status == "cancelled"
    assert not [e for e in transport.events if e["event"]["type"] == "nexus.command.requested"]


@pytest.mark.asyncio
async def test_other_users_cannot_confirm():
    orch, plan, _ = _confirm_orchestrator()
    paused = await orch._execute_plan_segments(plan)
    with pytest.raises(ValueError):
        await orch.confirm_task_segment(user_id="999", plan_id=plan.plan_id,
                                        segment_id=paused["segment_id"], approved=True)
