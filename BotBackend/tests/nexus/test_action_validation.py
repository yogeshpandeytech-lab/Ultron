"""
Unit tests for NexusPlanner action validation.
Ensures that all actions planned by LLM are strictly validated against
the supported action catalog, and unknown actions (e.g. 'open_application')
are rejected with NexusPlannerError and never run.
"""

import pytest
from app.nexus.application.planner import NexusPlanner, NexusPlannerError
from app.nexus.application.registry import build_default_registry


@pytest.mark.asyncio
async def test_supported_action_is_accepted():
    """Valid actions in catalog (e.g. app.open) are accepted."""
    async def mock_llm(system_prompt: str, user_query: str) -> str:
        return '{"action": "app.open", "parameters": {"app": "notepad"}, "execution_mode": "cli", "gui_goal": null}'

    registry = build_default_registry()
    planner = NexusPlanner(mock_llm, registry)
    action = await planner.plan("open notepad")
    assert action is not None
    assert action.action == "app.open"
    assert action.parameters == {"app": "notepad"}


@pytest.mark.asyncio
async def test_unknown_action_open_application_is_rejected():
    """Unknown action 'open_application' is rejected with NexusPlannerError if retry and fallback also fail."""
    async def mock_llm(system_prompt: str, user_query: str) -> str:
        return '{"action": "open_application", "parameters": {"app": "notepad"}, "execution_mode": "cli", "gui_goal": null}'

    async def mock_fallback(system_prompt: str, user_query: str) -> str:
        return '{"action": "still_unknown", "parameters": {}, "execution_mode": "cli", "gui_goal": null}'

    registry = build_default_registry()
    planner = NexusPlanner(mock_llm, registry, fallback_generate=mock_fallback)
    
    with pytest.raises(NexusPlannerError) as exc_info:
        await planner.plan("open notepad")
    
    assert "rejected after retry and Groq fallback" in str(exc_info.value) or "rejected" in str(exc_info.value)


@pytest.mark.asyncio
async def test_unknown_action_retries_with_choose_only_from_prompt():
    """When LLM returns an unknown action, planner retries once with 'choose only from: <list>'."""
    call_prompts = []

    async def mock_llm(system_prompt: str, user_query: str) -> str:
        call_prompts.append(user_query)
        if len(call_prompts) == 1:
            # First attempt returns invalid action
            return '{"action": "start_app", "parameters": {"app": "calc"}, "execution_mode": "cli"}'
        else:
            # Second attempt receives retry prompt and corrects to app.open
            return '{"action": "app.open", "parameters": {"app": "calc"}, "execution_mode": "cli"}'

    registry = build_default_registry()
    planner = NexusPlanner(mock_llm, registry)

    action = await planner.plan("open calculator")
    assert action is not None
    assert action.action == "app.open"
    assert len(call_prompts) == 2
    # Verify retry prompt contains "choose only from:"
    assert "choose only from:" in call_prompts[1]


@pytest.mark.asyncio
async def test_unknown_action_retry_fails_and_falls_back_to_groq():
    """When both primary attempt and retry return unknown actions, planner falls back to Groq."""
    call_prompts = []
    fallback_called = []

    async def mock_llm(system_prompt: str, user_query: str) -> str:
        call_prompts.append(user_query)
        return '{"action": "invalid_custom_action", "parameters": {}, "execution_mode": "cli"}'

    async def mock_groq_fallback(system_prompt: str, user_query: str) -> str:
        fallback_called.append(True)
        return '{"action": "system.info", "parameters": {}, "execution_mode": "cli"}'

    registry = build_default_registry()
    planner = NexusPlanner(mock_llm, registry, fallback_generate=mock_groq_fallback)

    action = await planner.plan("check system metrics")
    assert action is not None
    assert action.action == "system.info"
    assert len(call_prompts) == 2  # Initial call + 1 retry
    assert len(fallback_called) == 1  # Successfully fell back to Groq
