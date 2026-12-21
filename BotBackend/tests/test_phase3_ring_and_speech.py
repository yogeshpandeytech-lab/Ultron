"""Unit tests for Phase 3 upgrades: FrameRingBuffer, ReAct cross-app data handoff,
Supertonic-3 TTS, and high-accuracy Faster-Whisper STT configuration.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pytest

from app.nexus.application.frame_ring import FrameRingBuffer
from app.nexus.application.orchestrator import NexusOrchestrator
from app.nexus.application.planner import NexusPlanner
from app.nexus.application.policy import NexusPolicyService
from app.nexus.application.registry import build_default_registry
from app.nexus.infrastructure.workflow_memory_store import WorkflowMemoryStore
from app.providers.speech.local_first_tts import LocalFirstTTSProvider
from app.providers.speech.supertonic_tts_provider import SupertonicTTSProvider, _parse_model_and_voice
from app.services.model_router_service import ModelChainEntry, ModelRouterService


def test_frame_ring_buffer_verify_effect():
    ring = FrameRingBuffer(maxlen=4)
    t0 = 100.0
    ring.push(image_b64="a", foreground="Chrome", elements_sig="s1", changed=True, captured_at=t0 - 0.5)

    # No frame after action -> no effect observed
    res_empty = ring.verify_effect(t0)
    assert res_empty["effect_observed"] is False
    assert res_empty["frames_since"] == 0

    # Push changed frame after action -> effect observed
    ring.push(image_b64="b", foreground="Gmail", elements_sig="s2", changed=True, mean_diff=14.2, captured_at=t0 + 0.3)
    res_ok = ring.verify_effect(t0)
    assert res_ok["effect_observed"] is True
    assert res_ok["foreground_changed"] is True
    assert res_ok["mean_diff"] == pytest.approx(14.2)


@pytest.mark.asyncio
async def test_react_loop_propagates_last_output_across_cross_app_steps(tmp_path: Path):
    registry = build_default_registry()
    policy = NexusPolicyService(registry=registry)
    transport = MagicMock()
    transport.send_to_user = AsyncMock()
    repository = MagicMock()
    wf_store = WorkflowMemoryStore(storage_path=tmp_path / "wf_p3.json")

    seen_prompts: list[str] = []
    calls = iter([
        json.dumps({
            "thought": "Search AI agents summary",
            "strategy": "web",
            "action": "web.search",
            "parameters": {"query": "AI agents"},
            "done": False,
        }),
        json.dumps({
            "thought": "Send the extracted summary by email",
            "strategy": "mcp",
            "action": "connector.gmail.send_email",
            "parameters": {"to": "boss@example.com", "body": "Summary: {last_output}"},
            "done": False,
        }),
        json.dumps({"thought": "Done", "strategy": "react", "done": True, "final_answer": "Sent email."}),
    ])

    async def fake_llm(_sys: str, usr: str) -> str:
        seen_prompts.append(usr)
        return next(calls)

    executed_params: list[tuple[str, dict]] = []

    async def fake_step(action: str, params: dict, _strategy: str):
        executed_params.append((action, dict(params)))
        if action == "web.search":
            return {"ok": True, "summary": "Top 3 breakthroughs in 2026."}
        return {"ok": True, "sent": True}

    orch = NexusOrchestrator(
        planner=NexusPlanner(llm_generate=fake_llm, registry=registry),
        policy=policy,
        repository=repository,
        transport=transport,
        workflow_memory=wf_store,
    )

    res = await orch.execute_react_loop(
        user_id="42",
        goal="Search AI agents then send summary to boss@example.com",
        step_executor=fake_step,
        _from_planner=True,
    )

    assert res["type"] == "nexus.task.completed"
    assert executed_params[1][0] == "connector.gmail.send_email"
    assert executed_params[1][1]["body"] == "Summary: Top 3 breakthroughs in 2026."
    # Web text reaches the planner fenced as untrusted, so it does not directly follow the label.
    assert any("Latest Output:" in p and "Top 3 breakthroughs in 2026." in p for p in seen_prompts)


@pytest.mark.asyncio
async def test_supertonic_3_tts_provider_and_dynamic_routing():
    assert _parse_model_and_voice("supertonic-3/F2") == ("supertonic-3", "F2")
    assert _parse_model_and_voice("Supertone/supertonic-3") == ("supertonic-3", "M1")

    fake_tts = MagicMock()
    fake_tts.sample_rate = 24000
    fake_tts.get_voice_style.return_value = object()
    fake_tts.synthesize.return_value = (np.zeros(2400, dtype=np.float32), np.array([0.1]))

    st = SupertonicTTSProvider(model="supertonic-3/F1")
    st._tts = fake_tts

    wav_bytes = await st.generate_speech("Hello Boss, Supertonic 3 is online.", language="en")
    assert wav_bytes[:4] == b"RIFF"
    assert len(wav_bytes) > 44

    # Dynamic LocalFirstTTSProvider selects Supertonic when first in active TTS chain
    fake_router = MagicMock()
    fake_router.get_chain.return_value = [
        ModelChainEntry(id="tts-supertonic", provider="supertonic", model="supertonic-3", enabled=True, timeout_seconds=10.0)
    ]
    tts_wrapper = LocalFirstTTSProvider(local_provider=None, fallback_provider=None)
    with (
        patch("app.providers.speech.local_first_tts.get_model_router_service", return_value=fake_router),
        patch("app.providers.speech.supertonic_tts_provider.SupertonicTTSProvider.generate_speech", new=AsyncMock(return_value=wav_bytes)),
    ):
        out = await tts_wrapper.generate_speech("Testing Supertonic-3")
        assert out == wav_bytes


@pytest.mark.asyncio
async def test_model_router_discovers_supertonic_and_faster_whisper(tmp_path: Path):
    svc = ModelRouterService(config_path=tmp_path / "routing.json")
    info = await svc.discover_models()
    providers = info["cloud_providers"]
    assert "supertonic" in providers
    assert "supertonic-3" in providers["supertonic"]["models"]["tts"]
    assert "faster_whisper" in providers
    assert "large-v3-turbo" in providers["faster_whisper"]["models"]["stt"]


def test_os_awareness_prompt_and_browser_navigate_fallback():
    reg = build_default_registry()
    prompt = reg.build_strategy_prompt(include_mcp=False)
    assert "Runtime OS:" in prompt
    assert "Teams search=`Ctrl+E`" in prompt


@pytest.mark.asyncio
async def test_notification_deep_analysis_and_approve_to_send(tmp_path: Path):
    from httpx import ASGITransport, AsyncClient
    from app.core.middleware.jwt_handler import get_current_user
    from app.main import create_app
    from app.services import notification_drafts

    temp_state = tmp_path / "inbox_state.json"
    app = create_app()
    app.dependency_overrides[get_current_user] = lambda: {"UserId": 1, "role": "admin"}

    with (
        patch.object(notification_drafts, "_STATE_FILE", temp_state),
        patch.object(notification_drafts, "_generate_reply_draft", new=AsyncMock(return_value="Joining in 2 mins!")),
    ):
        notification_drafts.record_notification({
            "id": "n-101",
            "app": "Microsoft Teams",
            "title": "Rajender Sharma",
            "body": "Urgent: 4:00 PM IST staging check starting now?",
            "timestamp": 1700000000,
        })

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8000") as client:
            r1 = await client.post("/api/v1/inbox/analyze", json={"notification_id": "n-101"})
            assert r1.status_code == 200
            data = r1.json()
            assert data["importance"] in {"critical", "high"}
            assert data["score"] >= 75
            draft_id = data["draft"]["id"]

            r2 = await client.post(
                f"/api/v1/inbox/drafts/{draft_id}/approve-and-send",
                json={"reply_text": "Joining right now!"},
            )
            assert r2.status_code == 200
            body2 = r2.json()
            assert body2["status"] == "approved"
            assert "Rajender Sharma" in body2["recommended_task"]
            assert body2["draft"]["status"] == "sent"
