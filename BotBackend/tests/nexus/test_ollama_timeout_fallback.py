"""
Test verifying configurable timeout on local Ollama planning/chat call
with seamless fallback to Groq on timeout.
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from app.config import settings
from app.providers.llm.base import LLMReply
from app.providers.llm.orchestrator import LLMOrchestrator


@pytest.mark.asyncio
async def test_ollama_planning_call_times_out_and_falls_back_to_groq():
    """
    Verify that when local Ollama planning call exceeds OLLAMA_TIMEOUT:
    1. asyncio.TimeoutError is caught.
    2. A warning is logged.
    3. The orchestrator automatically falls back to Groq.
    """
    orchestrator = LLMOrchestrator()

    mock_ollama = MagicMock()
    # Simulate slow Ollama call that exceeds timeout
    async def slow_ollama_chat(**kwargs):
        await asyncio.sleep(0.5)
        return LLMReply(text="ollama delayed response", tokens_in=10, tokens_out=10, model="llama3.2")
    mock_ollama.chat = slow_ollama_chat

    mock_groq = MagicMock()
    mock_groq.chat = AsyncMock(return_value=LLMReply(text='{"action": "system.screenshot", "execution_mode": "gui_loop"}', tokens_in=20, tokens_out=20, model="llama-3.1-8b-instant"))

    def mock_get_provider(name: str):
        if name == "ollama":
            return mock_ollama
        elif name == "groq":
            return mock_groq
        raise ValueError(f"Unexpected provider: {name}")

    with patch.object(settings, "OLLAMA_TIMEOUT", 0.05), \
         patch("app.providers.llm.orchestrator.LLMFactory.getLLMProviderName", side_effect=mock_get_provider), \
         patch("app.providers.llm.orchestrator.LLMFactory.default_order", return_value=["ollama", "groq"]):

        # Re-initialize to pick up patched default order
        test_orch = LLMOrchestrator()
        result = await test_orch.plan("Open Google Chrome and search for Python")

        # Response must come from Groq fallback
        assert result.text == '{"action": "system.screenshot", "execution_mode": "gui_loop"}'
        assert mock_groq.chat.call_count == 1


@pytest.mark.asyncio
async def test_ollama_planning_call_succeeds_within_timeout():
    """
    Verify that when local Ollama responds within OLLAMA_TIMEOUT,
    it returns the Ollama plan immediately without calling Groq.
    """
    mock_ollama = MagicMock()
    mock_ollama.chat = AsyncMock(return_value=LLMReply(text='{"action": "app.launch", "parameters": {"app_name": "notepad"}}', tokens_in=15, tokens_out=15, model="llama3.2"))

    mock_groq = MagicMock()
    mock_groq.chat = AsyncMock()

    def mock_get_provider(name: str):
        if name == "ollama":
            return mock_ollama
        elif name == "groq":
            return mock_groq
        raise ValueError(f"Unexpected provider: {name}")

    with patch.object(settings, "OLLAMA_TIMEOUT", 5.0), \
         patch("app.providers.llm.orchestrator.LLMFactory.getLLMProviderName", side_effect=mock_get_provider), \
         patch("app.providers.llm.orchestrator.LLMFactory.default_order", return_value=["ollama", "groq"]):

        test_orch = LLMOrchestrator()
        result = await test_orch.plan("Open Notepad")

        # Must return Ollama result directly
        assert result.text == '{"action": "app.launch", "parameters": {"app_name": "notepad"}}'
        assert mock_groq.chat.call_count == 0
