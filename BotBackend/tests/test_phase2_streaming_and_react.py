"""Unit tests for Phase 2 Freefall-inspired capabilities and multi-step ReAct upgrades."""

from __future__ import annotations

import base64
import io
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from PIL import Image, ImageDraw
import pytest

from app.nexus.application.change_gate import ScreenChangeGate, compute_elements_signature
from app.nexus.application.orchestrator import NexusOrchestrator
from app.nexus.application.planner import NexusPlanner
from app.nexus.application.policy import NexusPolicyService
from app.nexus.application.registry import build_default_registry
from app.nexus.application.stream_guard import StreamChunk, StreamGuard
from app.nexus.infrastructure.workflow_memory_store import WorkflowMemoryStore


def _png_bytes(width: int = 192, height: int = 120, bg: tuple[int, int, int] = (20, 24, 34), draw_fn=None) -> bytes:
    img = Image.new("RGB", (width, height), bg)
    if draw_fn is not None:
        draw_fn(ImageDraw.Draw(img))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.mark.asyncio
async def test_stream_guard_dedupe_reorder_and_retry_diverge():
    executed: list[str] = []

    async def on_line(line: str) -> bool:
        executed.append(line)
        return True

    guard = StreamGuard(on_line=on_line)

    # Out-of-order arrival: chunk at offset 12 arrives before offset 0
    await guard.accept(StreamChunk(attempt=1, offset=12, text="click 100 200\n"))
    assert executed == []

    # Duplicate / overlapping chunk at offset 0 releases both lines in order
    await guard.accept(StreamChunk(attempt=1, offset=0, text='open "Calc"\n'))
    assert executed == ['open "Calc"', "click 100 200"]

    # Re-sending already covered offset is ignored
    await guard.accept(StreamChunk(attempt=1, offset=0, text='open "Calc"\n'))
    assert executed == ['open "Calc"', "click 100 200"]
    assert guard.stats.chunks_deduped >= 1

    # Attempt 2 matching previously executed prefix fast-forwards without re-executing mutations
    await guard.accept(StreamChunk(attempt=2, offset=0, text='open "Calc"\nclick 100 200\n'))
    await guard.accept(StreamChunk(attempt=2, offset=26, text='done "All good"\n'))
    assert executed == ['open "Calc"', "click 100 200", 'done "All good"']
    assert guard.stats.lines_fast_forwarded == 2

    # Attempt 3 diverging AFTER mutating action sets diverged=True and halts
    guard2 = StreamGuard(on_line=on_line)
    executed.clear()
    await guard2.accept(StreamChunk(attempt=1, offset=0, text="click 50 50\n"))
    await guard2.accept(StreamChunk(attempt=2, offset=0, text="click 99 99\ntype \"oops\"\n"))
    assert guard2.stopped is True
    assert guard2.stats.diverged is True
    assert executed == ["click 50 50"]


def test_screen_change_gate_unchanged_and_busy_roi_suppression():
    gate = ScreenChangeGate(threshold=1.5, heartbeat_s=2.0)

    base_png = _png_bytes(draw_fn=lambda d: d.rectangle([20, 20, 140, 95], fill=(60, 90, 140)))
    d1 = gate.evaluate(base_png, foreground="YouTube - Google Chrome", elements_sig="sig-a", now=10.0)
    assert d1.send is True
    assert d1.reason == "initial"

    # Unchanged frame before heartbeat is dropped
    d2 = gate.evaluate(base_png, foreground="YouTube - Google Chrome", elements_sig="sig-a", now=10.5)
    assert d2.send is False
    assert d2.reason == "unchanged"

    # Unchanged frame AFTER heartbeat is forwarded
    d3 = gate.evaluate(base_png, foreground="YouTube - Google Chrome", elements_sig="sig-a", now=13.0)
    assert d3.send is True
    assert d3.reason == "heartbeat"

    # Localized busy corner animation (top-right 42x34 badge/player flicker < 25% cells, mean_diff > threshold)
    flicker_a = _png_bytes(
        draw_fn=lambda d: (
            d.rectangle([20, 20, 140, 95], fill=(60, 90, 140)),
            d.rectangle([148, 2, 190, 36], fill=(255, 255, 255)),
        )
    )
    flicker_b = _png_bytes(
        draw_fn=lambda d: (
            d.rectangle([20, 20, 140, 95], fill=(60, 90, 140)),
            d.rectangle([148, 2, 190, 36], fill=(10, 14, 22)),
        )
    )
    flicker_c = _png_bytes(
        draw_fn=lambda d: (
            d.rectangle([20, 20, 140, 95], fill=(60, 90, 140)),
            d.rectangle([148, 2, 190, 36], fill=(130, 140, 150)),
        )
    )
    d_enter = gate.evaluate(flicker_a, foreground="YouTube - Google Chrome", elements_sig="sig-a", now=14.0)
    assert d_enter.send is True
    # Second & third frames changing inside the exact same localized corner without UI change are suppressed
    d_busy_b = gate.evaluate(flicker_b, foreground="YouTube - Google Chrome", elements_sig="sig-a", now=14.3)
    assert d_busy_b.send is False
    assert d_busy_b.busy_suppressed is True
    assert d_busy_b.reason == "busy_roi_suppressed"
    d_busy = gate.evaluate(flicker_c, foreground="YouTube - Google Chrome", elements_sig="sig-a", now=14.6)
    assert d_busy.send is False
    assert d_busy.busy_suppressed is True
    assert d_busy.reason == "busy_roi_suppressed"

    # Major visual/UI element transition breaks suppression immediately
    d_ui = gate.evaluate(flicker_b, foreground="Gmail - Compose", elements_sig="sig-b", now=14.9)
    assert d_ui.send is True
    assert d_ui.ui_changed is True

    # compute_elements_signature produces stable non-empty hash
    sig = compute_elements_signature([{"id": 1, "type": "button", "name": "Send", "x": 10, "y": 20, "w": 60, "h": 24}])
    assert len(sig) == 24


@pytest.mark.asyncio
async def test_compound_cross_app_goal_auto_routes_to_react_with_background_mode(tmp_path: Path):
    registry = build_default_registry()
    policy = NexusPolicyService(registry=registry)
    transport = MagicMock()
    transport.send_to_user = AsyncMock()
    repository = MagicMock()
    repository.save_plan = AsyncMock()
    wf_store = WorkflowMemoryStore(storage_path=tmp_path / "wf.json")

    captured_prompts: list[tuple[str, str]] = []
    calls = iter([
        json.dumps({
            "thought": "Search YouTube topic first",
            "strategy": "web",
            "action": "web.search",
            "parameters": {"query": "AI agents 2026"},
            "done": False,
        }),
        json.dumps({
            "thought": "Finished search and ready to summarize",
            "strategy": "background",
            "done": True,
            "final_answer": "Summarized AI agents from web search.",
        }),
    ])

    async def fake_llm(sys_p: str, usr_p: str) -> str:
        captured_prompts.append((sys_p, usr_p))
        return next(calls)

    planner = NexusPlanner(llm_generate=fake_llm, registry=registry)
    orch = NexusOrchestrator(
        planner=planner,
        policy=policy,
        repository=repository,
        transport=transport,
        workflow_memory=wf_store,
    )

    assert orch.is_compound_cross_app_goal(
        "Open YouTube and search AI agents then copy the summary and send email via Gmail"
    ) is True
    assert orch.is_compound_cross_app_goal("open calculator") is False

    res = await orch.plan_and_execute_task(
        user_id="42",
        query="Open YouTube and search AI agents then copy the summary and send email via Gmail",
        provided_params={"background_mode": True},
    )

    # Only the search ran: copying and emailing never happened, so this must not be reported as done.
    assert res["type"] != "nexus.task.completed"
    assert res["background_mode"] is True
    assert res["step_count"] == 1
    assert any("ZERO-CURSOR BACKGROUND MODE" in sp for sp, _ in captured_prompts)


@pytest.mark.asyncio
async def test_execute_streamed_actions_uses_stream_guard(tmp_path: Path):
    registry = build_default_registry()
    policy = NexusPolicyService(registry=registry)
    transport = MagicMock()
    transport.send_to_user = AsyncMock()
    repository = MagicMock()
    planner = NexusPlanner(llm_generate=AsyncMock(return_value="{}"), registry=registry)
    orch = NexusOrchestrator(
        planner=planner,
        policy=policy,
        repository=repository,
        transport=transport,
        workflow_memory=WorkflowMemoryStore(storage_path=tmp_path / "wf_stream.json"),
    )

    ran: list[tuple[str, dict]] = []

    async def fake_exec(action: str, params: dict, _strategy: str):
        ran.append((action, params))
        return {"ok": True}

    chunk1 = '{"action": "web.search", "parameters": {"query": "ultron"}}\n'
    chunk2 = 'open "notepad"\n'
    out = await orch.execute_streamed_actions(
        user_id="42",
        chunks=[
            StreamChunk(attempt=1, offset=0, text=chunk1),
            StreamChunk(attempt=1, offset=len(chunk1), text=chunk2),
        ],
        step_executor=fake_exec,
    )

    assert out["diverged"] is False
    assert out["lines_executed"] == 2
    assert [a for a, _ in ran] == ["web.search", "app.open"]


@pytest.mark.asyncio
async def test_handle_audio_uses_early_transcriber_before_full_stt():
    from app.api.v1 import nexus as nexus_api

    sent_json: list[dict] = []

    async def fake_send_json(_conn, payload):
        sent_json.append(payload)

    async def fake_early_stt(_pcm: bytes) -> str:
        return "open calculator"

    early = nexus_api.EarlyTranscriber(transcribe_fn=fake_early_stt, rate=16000)
    early._valid = True
    import asyncio
    early._task = asyncio.create_task(fake_early_stt(b"pcm"))

    mock_chat = MagicMock()
    mock_chat.handle_message = AsyncMock()
    mock_chat._get_persona_settings = AsyncMock(return_value=None)

    with (
        patch.object(nexus_api._stt_provider, "transcribe", new=AsyncMock(side_effect=AssertionError("Should not run final STT when EarlyTranscriber hit"))),
        patch.object(nexus_api._orchestrator, "plan_and_execute_task", new=AsyncMock(return_value={"type": "nexus.task.completed", "summary": "Opened calculator."})),
        patch.object(nexus_api._tts_provider, "generate_speech", new=AsyncMock(return_value=b"RIFFok")),
        patch.object(nexus_api.websocket_manager, "send_json", side_effect=fake_send_json),
        patch.object(nexus_api.websocket_manager, "send_bytes", new=AsyncMock()),
    ):
        await nexus_api._handle_audio(
            connection=SimpleNamespace(user_id="42", device_id=None),
            audio_bytes=b"WEBM" * 200,
            user_id="42",
            conversation_id="conv-early",
            chat_service=mock_chat,
            db=MagicMock(),
            silent_mode=True,
            early_transcriber=early,
        )

    assert any(m.get("type") == "nexus.voice.transcript" and m.get("text") == "open calculator" for m in sent_json)
    assert early.stats.used == 1
