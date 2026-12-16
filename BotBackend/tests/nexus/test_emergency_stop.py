import asyncio
import time
import pytest

from app.nexus.application.orchestrator import NexusOrchestrator
from app.nexus.application.planner import NexusPlanner
from app.nexus.application.policy import NexusPolicyService
from app.nexus.application.registry import build_default_registry
from app.nexus.domain.actions import NexusAction
from app.nexus.domain.segmented_plan import SegmentedTaskPlan, TaskSegment
from app.nexus.infrastructure.transport import MockNexusTransport


class FakeLLM:
    async def generate(self, system_prompt: str, user_prompt: str) -> str:
        return '{"action": "app.open", "parameters": {"app": "notepad"}}'


class FakeRepository:
    def __init__(self):
        self.commands = {}
        self.results = {}
        self.confirmations = set()
        self.plans = {}

    async def save_command(self, command_id, command, *, created_at):
        self.commands[command_id] = command

    async def get_command(self, command_id):
        return self.commands.get(command_id)

    async def update_command(self, command_id, command):
        self.commands[command_id] = command

    async def save_result(self, command_id, result):
        self.results[command_id] = result

    async def create_confirmation(self, command_id):
        self.confirmations.add(command_id)

    async def is_confirmation_pending(self, command_id):
        return command_id in self.confirmations

    async def remove_confirmation(self, command_id):
        self.confirmations.discard(command_id)

    async def save_plan(self, plan_id, plan_data, ttl=None):
        self.plans[plan_id] = plan_data

    async def get_plan(self, plan_id, refresh_ttl=None):
        return self.plans.get(plan_id)

    async def delete_plan(self, plan_id):
        self.plans.pop(plan_id, None)

    async def drop_pending_commands_for_user(self, user_id):
        dropped = [cid for cid, cmd in list(self.commands.items()) if str(cmd.get("user_id")) == str(user_id)]
        for cid in dropped:
            self.commands.pop(cid, None)
            self.confirmations.discard(cid)
        return dropped


def create_test_orchestrator(repo=None, transport=None):
    registry = build_default_registry()
    planner = NexusPlanner(llm_generate=FakeLLM().generate, registry=registry)
    policy = NexusPolicyService(registry=registry)
    repository = repo or FakeRepository()
    trans = transport or MockNexusTransport()
    return NexusOrchestrator(
        planner=planner,
        policy=policy,
        repository=repository,
        transport=trans,
    )


@pytest.mark.asyncio
async def test_abort_during_running_plan():
    repo = FakeRepository()
    transport = MockNexusTransport()
    orchestrator = create_test_orchestrator(repo=repo, transport=transport)

    user_id = "user_running_1"
    plan = SegmentedTaskPlan(
        user_id=user_id,
        goal="Running automation task",
        segments=[
            TaskSegment(
                id="s1",
                segment_index=1,
                title="Step 1",
                description="Get system info",
                action=NexusAction(action="system.info", parameters={}),
                status="pending",
            ),
            TaskSegment(
                id="s2",
                segment_index=2,
                title="Step 2",
                description="Open notepad",
                action=NexusAction(action="app.open", parameters={"app": "notepad"}),
                status="pending",
            ),
        ],
        status="in_progress",
        created_at=time.time(),
    )
    orchestrator._active_plans[plan.plan_id] = plan
    await repo.save_plan(plan.plan_id, plan.model_dump())

    # Create a dummy running asyncio task
    async def dummy_work():
        await asyncio.sleep(10)

    work_task = asyncio.create_task(dummy_work())
    orchestrator.register_task(user_id, work_task)

    # Abort execution
    abort_event = await orchestrator.abort_task(user_id=user_id, plan_id=plan.plan_id)

    # 1. Returned event must be nexus.task.cancelled
    assert abort_event["type"] == "nexus.task.cancelled"
    assert abort_event["plan_id"] == plan.plan_id
    assert "emergency stop" in abort_event["facts_message"].lower()

    # 2. Plain serious message from declined_cancelled bank (no banter, roast 0)
    assert len(abort_event["message"]) > 0

    # 3. Running asyncio task is cancelled
    await asyncio.sleep(0.01)
    assert work_task.cancelled()

    # 4. Plan state is deleted in Redis/repo and active plans
    assert plan.plan_id not in orchestrator._active_plans
    assert await repo.get_plan(plan.plan_id) is None


@pytest.mark.asyncio
async def test_abort_during_waiting_plan():
    repo = FakeRepository()
    orchestrator = create_test_orchestrator(repo=repo)

    user_id = "user_waiting_1"
    plan = SegmentedTaskPlan(
        user_id=user_id,
        goal="Waiting for confirmation task",
        segments=[
            TaskSegment(
                id="s1",
                segment_index=1,
                title="Sensitive close",
                description="Close notepad process",
                action=NexusAction(action="app.close", parameters={"app": "notepad"}),
                status="waiting_confirmation",
            )
        ],
        status="waiting_confirmation",
        created_at=time.time(),
    )
    orchestrator._active_plans[plan.plan_id] = plan
    await repo.save_plan(plan.plan_id, plan.model_dump())

    # Store a command waiting for confirmation
    await repo.save_command("cmd_wait_1", {"user_id": user_id, "action": "app.close"}, created_at=time.time())
    await repo.create_confirmation("cmd_wait_1")

    # Abort while waiting
    res = await orchestrator.abort_task(user_id=user_id, plan_id=plan.plan_id)

    assert res["type"] == "nexus.task.cancelled"
    assert res["plan_id"] == plan.plan_id
    # Redis plan state deleted
    assert await repo.get_plan(plan.plan_id) is None
    # Pending command and confirmation dropped
    assert await repo.get_command("cmd_wait_1") is None
    assert not await repo.is_confirmation_pending("cmd_wait_1")


@pytest.mark.asyncio
async def test_commands_dispatched_after_abort_are_not_sent():
    repo = FakeRepository()
    transport = MockNexusTransport()
    orchestrator = create_test_orchestrator(repo=repo, transport=transport)

    user_id = "user_abort_drop"
    # Trigger abort for this user
    await orchestrator.abort_task(user_id=user_id)

    initial_events_count = len(transport.events)

    # Attempting to create/dispatch command after abort raises error
    act = NexusAction(action="app.open", parameters={"app": "calc"})
    with pytest.raises(RuntimeError) as exc_info:
        await orchestrator.create_command_for_action(user_id=user_id, action=act)

    assert "aborted" in str(exc_info.value).lower()
    # Ensure no command events were sent through transport
    assert len(transport.events) == initial_events_count


@pytest.mark.asyncio
async def test_abort_by_another_user_is_rejected():
    repo = FakeRepository()
    orchestrator = create_test_orchestrator(repo=repo)

    owner_id = "user_legit_owner"
    attacker_id = "user_malicious_attacker"

    plan = SegmentedTaskPlan(
        user_id=owner_id,
        goal="Owner's private automation",
        status="in_progress",
        created_at=time.time(),
    )
    orchestrator._active_plans[plan.plan_id] = plan
    await repo.save_plan(plan.plan_id, plan.model_dump())

    # Attacker tries to abort owner's plan
    with pytest.raises(ValueError) as exc_info:
        await orchestrator.abort_task(user_id=attacker_id, plan_id=plan.plan_id)

    assert "does not belong" in str(exc_info.value).lower()

    # Owner's plan is intact
    assert plan.plan_id in orchestrator._active_plans
    assert await repo.get_plan(plan.plan_id) is not None
