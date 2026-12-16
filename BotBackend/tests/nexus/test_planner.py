import pytest

from app.nexus.application.planner import (
    NexusPlanner,
)
from app.nexus.application.registry import (
    build_default_registry,
)


class FakeLLM:

    def __init__(
        self,
        response: str,
    ):
        self.response = response

    async def generate(
        self,
        system_prompt: str,
        user_prompt: str,
    ) -> str:

        return self.response


@pytest.mark.asyncio
async def test_planner_creates_open_app_action():

    fake_llm = FakeLLM(
        """
        {
            "action": "app.open",
            "parameters": {
                "app": "chrome"
            }
        }
        """
    )

    planner = NexusPlanner(
        llm_generate=fake_llm.generate,
        registry=build_default_registry(),
    )

    action = await planner.plan(
        "open chrome"
    )

    assert action is not None

    assert action.action == "app.open"

    assert action.parameters["app"] == (
        "chrome"
    )


@pytest.mark.asyncio
async def test_planner_can_return_no_action():

    fake_llm = FakeLLM(
        """
        {
            "action": null,
            "parameters": {}
        }
        """
    )

    planner = NexusPlanner(
        llm_generate=fake_llm.generate,
        registry=build_default_registry(),
    )

    action = await planner.plan(
        "hello nexus"
    )

    assert action is None