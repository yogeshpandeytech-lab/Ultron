"""
Test proving that when Sensitive Window Shield blocks a screen,
generate_vision and cloud vision providers make exactly 0 calls.
"""

import time
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from app.nexus.application.orchestrator import NexusOrchestrator
from app.nexus.domain.segmented_plan import SegmentedTaskPlan
from app.providers.llm.orchestrator import LLMOrchestrator


@pytest.mark.asyncio
async def test_orchestrator_shield_block_triggers_zero_vision_and_cloud_calls():
    """
    Verify that when the Sensitive Window Shield detects a sensitive window
    (or receives blocked='sensitive_window' from desktop capture client),
    execution is paused immediately for operator privacy and 0 vision/cloud calls are made.
    """
    mock_transport = AsyncMock()
    mock_policy = MagicMock()
    mock_planner = MagicMock()
    mock_repo = AsyncMock()
    mock_vision_analyze = AsyncMock()

    # Desktop client reports sensitive window shield active
    mock_transport.request_screen.return_value = {
        "blocked": "sensitive_window",
        "foreground": "Bitwarden - Master Vault",
        "process_name": "bitwarden",
        "image_base64": "",
        "ui_elements": [],
        "physical_width": 1920,
        "physical_height": 1080,
    }

    orchestrator = NexusOrchestrator(
        planner=mock_planner,
        policy=mock_policy,
        repository=mock_repo,
        transport=mock_transport,
        vision_analyze=mock_vision_analyze,
    )

    plan = SegmentedTaskPlan(
        user_id="360",
        goal="Copy credentials securely",
        summary="Test privacy shield",
        segments=[],
        status="in_progress",
        created_at=time.time(),
    )

    with patch("app.providers.llm.gemini_query_provider.GeminiQueryProvider") as mock_gemini_cls, \
         patch("app.providers.llm.groq_query_provider.GroqQueryProvider") as mock_groq_cls:

        mock_gemini = MagicMock()
        mock_gemini.generate_vision = AsyncMock()
        mock_gemini_cls.return_value = mock_gemini

        mock_groq = MagicMock()
        mock_groq_cls.return_value = mock_groq

        result = await orchestrator._execute_closed_loop_gui_agent(plan=plan)

        # 1. Execution must pause with clarification
        assert result.get("type") == "nexus.task.clarification"
        assert plan.status == "waiting_clarification"

        # 2. Critical Invariant: 0 calls to vision reasoning or cloud providers
        assert mock_vision_analyze.call_count == 0
        assert mock_gemini.generate_vision.call_count == 0
        assert mock_groq.client.chat.completions.create.call_count == 0


@pytest.mark.asyncio
async def test_generate_vision_with_shielded_or_empty_frame_makes_zero_cloud_calls():
    """
    Verify that calling generate_vision directly with a shielded frame
    bypasses all local and cloud vision providers, returning empty string with 0 calls.
    """
    orchestrator = LLMOrchestrator()

    with patch("app.providers.llm.ollama.OllamaLLM") as mock_ollama_cls, \
         patch("app.providers.llm.gemini_query_provider.GeminiQueryProvider") as mock_gemini_cls, \
         patch("app.providers.llm.groq_query_provider.GroqQueryProvider") as mock_groq_cls:

        mock_ollama = MagicMock()
        mock_ollama.generate_vision = AsyncMock()
        mock_ollama_cls.return_value = mock_ollama

        mock_gemini = MagicMock()
        mock_gemini.generate_vision = AsyncMock()
        mock_gemini_cls.return_value = mock_gemini

        mock_groq = MagicMock()
        mock_groq_cls.return_value = mock_groq

        # Test shielded values
        for blocked_val in ["", "   ", "blocked", "sensitive_window", "BLOCKED"]:
            res = await orchestrator.generate_vision(
                query="Find login button",
                image_base64=blocked_val,
            )
            assert res == ""

        # Zero calls to any vision provider!
        assert mock_ollama.generate_vision.call_count == 0
        assert mock_gemini.generate_vision.call_count == 0
        assert mock_groq.client.chat.completions.create.call_count == 0
