import pytest

from app.nexus.application.orchestrator import (
    NexusOrchestrator,
)
from app.nexus.application.planner import (
    NexusPlanner,
)
from app.nexus.application.policy import (
    NexusPolicyService,
)
from app.nexus.application.registry import (
    build_default_registry,
)
from app.nexus.domain.events import (
    NexusCommandResult,
)
from app.nexus.infrastructure.transport import (
    MockNexusTransport,
)


class FakeLLM:

    async def generate(
        self,
        system_prompt: str,
        user_prompt: str,
    ) -> str:

        return """
        {
            "action": "app.open",
            "parameters": {
                "app": "chrome"
            }
        }
        """


class FakeRepository:

    def __init__(self):

        self.commands = {}

        self.results = {}

        self.confirmations = set()

    async def save_command(
        self,
        command_id,
        command,
        *,
        created_at,
    ):

        self.commands[
            command_id
        ] = command

    async def get_command(
        self,
        command_id,
    ):

        return self.commands.get(
            command_id
        )

    async def update_command(
        self,
        command_id,
        command,
    ):

        self.commands[
            command_id
        ] = command

    async def save_result(
        self,
        command_id,
        result,
    ):

        self.results[
            command_id
        ] = result

    async def create_confirmation(
        self,
        command_id,
    ):

        self.confirmations.add(
            command_id
        )

    async def is_confirmation_pending(
        self,
        command_id,
    ):

        return (
            command_id
            in self.confirmations
        )

    async def remove_confirmation(
        self,
        command_id,
    ):

        self.confirmations.discard(
            command_id
        )


@pytest.mark.asyncio
async def test_orchestrator_creates_command():

    registry = build_default_registry()

    planner = NexusPlanner(
        llm_generate=FakeLLM().generate,
        registry=registry,
    )

    policy = NexusPolicyService(
        registry=registry,
    )

    repository = FakeRepository()

    transport = MockNexusTransport()

    orchestrator = NexusOrchestrator(
        planner=planner,
        policy=policy,
        repository=repository,
        transport=transport,
    )

    command = (
        await orchestrator.create_command(
            user_id="user-123",
            query="open chrome",
        )
    )

    assert command is not None

    assert command.user_id == (
        "user-123"
    )

    assert command.action.action == (
        "app.open"
    )

    assert (
        command.action.parameters["app"]
        == "chrome"
    )

    assert len(transport.events) == 1

    event = transport.events[0]

    assert event["user_id"] == (
        "user-123"
    )

    assert (
        event["event"]["type"]
        == "nexus.command.requested"
    )


@pytest.mark.asyncio
async def test_result_requires_correct_user():

    registry = build_default_registry()

    planner = NexusPlanner(
        llm_generate=FakeLLM().generate,
        registry=registry,
    )

    policy = NexusPolicyService(
        registry=registry,
    )

    repository = FakeRepository()

    transport = MockNexusTransport()

    orchestrator = NexusOrchestrator(
        planner=planner,
        policy=policy,
        repository=repository,
        transport=transport,
    )

    command = (
        await orchestrator.create_command(
            user_id="user-123",
            query="open chrome",
        )
    )

    assert command is not None

    result = NexusCommandResult(
        command_id=command.id,
        success=True,
        data={
            "message": "Chrome opened"
        },
    )

    with pytest.raises(
        PermissionError
    ):

        await orchestrator.handle_result(
            authenticated_user_id="another-user",
            result=result,
        )