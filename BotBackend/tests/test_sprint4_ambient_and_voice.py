"""
Unit & API tests for Sprint 4 Backend (`ULT-111` & `ULT-112`):
- AmbientBriefingService: morning/evening once-per-day deduplication,
  PII masking (`mask_briefing_pii`), structured briefing cards, and
  `/api/v1/ambient/briefing`, `/trigger`, `/config` endpoints.
- NeuralVADGate: rejects silence and short transient noise bursts while
  accepting sustained speech frames without crashing when `silero_vad` is absent.
- TTS chunking & streaming: `chunk_text_for_tts` and `synthesize_streaming_chunks`.

Strictly hermetic: all state/DB files live under pytest `tmp_path`.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pytest
from httpx import ASGITransport, AsyncClient

from app.core.middleware.jwt_handler import get_current_user
from app.main import create_app
from app.providers.speech.local_first_tts import (
    LocalFirstTTSProvider,
    chunk_text_for_tts,
    synthesize_streaming_chunks,
)
from app.providers.speech.vad_gate import NeuralVADGate
from app.services.ambient_briefing_service import (
    AmbientBriefingService,
    get_ambient_briefing_service,
    mask_briefing_pii,
)
from app.services.organizer_service import OrganizerService


def _make_fake_router():
    class _Entry:
        def __init__(self, provider: str, model: str, is_local: bool = True):
            self.provider = provider
            self.model = model
            self.is_local = is_local
            self.timeout_seconds = 5.0

    class _Router:
        def get_chain(self, pipeline: str, *, include_disabled: bool = False):
            if pipeline == "chat":
                return [_Entry("ollama", "qwen2.5:7b")]
            if pipeline == "tts":
                return [_Entry("kokoro", "kokoro-82m")]
            return [_Entry("faster_whisper", "base")]

    return _Router()


def _make_fake_mcp():
    class _MCP:
        def list_servers_masked(self):
            return [{"id": "fs", "enabled": True}]

        def list_statuses(self):
            return {"fs": {"connected": True}}

    return _MCP()


# =============================================================================
# ULT-111: Ambient Briefing Service & PII Masking Tests
# =============================================================================


@pytest.mark.asyncio
async def test_ambient_once_per_day_deduplication(tmp_path: Path):
    organizer = OrganizerService(db_path=tmp_path / "organizer.db")
    organizer.create_task(title="Review PR", due_date="2026-12-12", recurrence="none")

    svc = AmbientBriefingService(
        state_path=tmp_path / "ambient_state.json",
        organizer_service=organizer,
        inbox_loader=lambda: {"notifications": [], "drafts": []},
        contacts_loader=lambda d, days: [],
        model_router=_make_fake_router(),
        mcp_manager=_make_fake_mcp(),
    )

    day1_morning = datetime(2026, 12, 12, 8, 5, tzinfo=timezone.utc)
    day1_evening = datetime(2026, 12, 12, 19, 5, tzinfo=timezone.utc)
    day2_morning = datetime(2026, 12, 13, 8, 5, tzinfo=timezone.utc)

    # First morning trigger succeeds
    triggered_1, briefing_1 = await svc.try_auto_trigger("morning", now=day1_morning)
    assert triggered_1 is True
    assert briefing_1 is not None
    assert briefing_1["window"] == "morning"
    assert any(c["kind"] == "tasks" for c in briefing_1["cards"])

    # Second morning trigger on same calendar date is deduplicated
    triggered_2, briefing_2 = await svc.try_auto_trigger("morning", now=day1_morning)
    assert triggered_2 is False
    assert briefing_2 is None

    # Evening window on same calendar date still triggers once
    triggered_eve, briefing_eve = await svc.try_auto_trigger("evening", now=day1_evening)
    assert triggered_eve is True
    assert briefing_eve is not None
    assert briefing_eve["window"] == "evening"

    triggered_eve_2, _ = await svc.try_auto_trigger("evening", now=day1_evening)
    assert triggered_eve_2 is False

    # Next calendar date allows morning trigger again
    triggered_next, briefing_next = await svc.try_auto_trigger("morning", now=day2_morning)
    assert triggered_next is True
    assert briefing_next is not None


def test_mask_briefing_pii_strips_emails_phones_and_secrets():
    raw = (
        "Call Alice at +1 (555) 234-5678 or +91 98765 43210, "
        "email alice.smith@example.com, OTP is 482910, "
        "key sk-test_abcdefghijklmnopqrstuv, date 2026-12-12."
    )
    masked = mask_briefing_pii(raw)

    assert "alice.smith@example.com" not in masked
    assert "[REDACTED_EMAIL]" in masked
    assert "234-5678" not in masked
    assert "98765 43210" not in masked
    assert "[REDACTED_PHONE]" in masked
    assert "482910" not in masked
    assert "sk-test_abcdefghijklmnopqrstuv" not in masked
    # Calendar dates must remain intact
    assert "2026-12-12" in masked


@pytest.mark.asyncio
async def test_build_briefing_masks_contact_and_inbox_pii(tmp_path: Path):
    organizer = OrganizerService(db_path=tmp_path / "organizer.db")
    svc = AmbientBriefingService(
        state_path=tmp_path / "ambient_state.json",
        organizer_service=organizer,
        inbox_loader=lambda: {
            "drafts": [
                {
                    "id": "d1",
                    "app": "Gmail",
                    "sender": "bob@company.com",
                    "status": "pending",
                }
            ]
        },
        contacts_loader=lambda d, days: [
            {
                "contact_name": "Jane +1-555-888-9999",
                "date_type": "birthday",
                "days_until": 1,
            }
        ],
        model_router=_make_fake_router(),
        mcp_manager=_make_fake_mcp(),
    )

    briefing = await svc.build_briefing(window="morning")
    serialized = str(briefing)
    assert "bob@company.com" not in serialized
    assert "555-888-9999" not in serialized
    assert "[REDACTED_EMAIL]" in serialized
    assert "[REDACTED_PHONE]" in serialized


# =============================================================================
# ULT-111: Ambient API Endpoints Tests
# =============================================================================


@pytest.mark.asyncio
async def test_ambient_api_endpoints_and_auth(tmp_path: Path):
    app = create_app()

    # 1. Unauthenticated access must fail with 401
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://127.0.0.1:8000",
    ) as anon_client:
        res = await anon_client.get("/api/v1/ambient/briefing")
        assert res.status_code == 401

    organizer = OrganizerService(db_path=tmp_path / "organizer.db")
    organizer.create_task(title="Ship Sprint 4", due_date="2026-12-12", recurrence="daily")

    test_svc = AmbientBriefingService(
        state_path=tmp_path / "ambient_state.json",
        organizer_service=organizer,
        inbox_loader=lambda: {"drafts": []},
        contacts_loader=lambda d, days: [],
        model_router=_make_fake_router(),
        mcp_manager=_make_fake_mcp(),
    )

    app.dependency_overrides[get_current_user] = lambda: {"UserId": "1", "role": "admin"}
    app.dependency_overrides[get_ambient_briefing_service] = lambda: test_svc

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://127.0.0.1:8000",
        ) as client:
            # GET /config
            cfg_res = await client.get("/api/v1/ambient/config")
            assert cfg_res.status_code == 200
            cfg = cfg_res.json()["config"]
            assert cfg["enabled"] is True
            assert cfg["morning_hour"] == 8
            assert cfg["evening_hour"] == 19
            assert cfg["push_enabled"] is True

            # PUT /config
            put_res = await client.put(
                "/api/v1/ambient/config",
                json={"morning_hour": 7, "evening_hour": 20, "push_enabled": False},
            )
            assert put_res.status_code == 200
            updated = put_res.json()["config"]
            assert updated["morning_hour"] == 7
            assert updated["evening_hour"] == 20
            assert updated["push_enabled"] is False

            # GET /briefing?window=morning
            brief_res = await client.get("/api/v1/ambient/briefing", params={"window": "morning"})
            assert brief_res.status_code == 200
            briefing = brief_res.json()["briefing"]
            assert briefing["window"] == "morning"
            assert isinstance(briefing["cards"], list)
            assert len(briefing["cards"]) >= 2

            # POST /trigger?window=evening&force=false (first trigger)
            trig_res = await client.post(
                "/api/v1/ambient/trigger",
                params={"window": "evening", "force": "false"},
            )
            assert trig_res.status_code == 200
            trig_body = trig_res.json()
            assert trig_body["triggered"] is True
            assert trig_body["briefing"]["window"] == "evening"

            # POST /trigger?window=evening&force=false (deduplicated)
            trig_res_2 = await client.post(
                "/api/v1/ambient/trigger",
                params={"window": "evening", "force": "false"},
            )
            assert trig_res_2.status_code == 200
            assert trig_res_2.json()["triggered"] is False
    finally:
        app.dependency_overrides.clear()


# =============================================================================
# ULT-112: NeuralVADGate & Sentence-Chunked TTS Streaming Tests
# =============================================================================


def test_neural_vad_gate_rejects_short_noise_and_accepts_speech():
    sr = 16000
    gate = NeuralVADGate(sample_rate=sr, use_silero=False)

    # 1. Pure silence (500ms) -> rejected
    silence = np.zeros(int(sr * 0.5), dtype=np.float32)
    res_silence = gate.evaluate(silence)
    assert res_silence.is_speech is False
    assert res_silence.backend == "numpy"

    # 2. Short transient noise burst (40ms loud spike inside 500ms silence) -> rejected
    burst = np.zeros(int(sr * 0.5), dtype=np.float32)
    t_burst = np.arange(int(sr * 0.04), dtype=np.float32) / sr
    burst[1000 : 1000 + t_burst.size] = 0.6 * np.sin(2 * np.pi * 300.0 * t_burst)
    res_burst = gate.evaluate(burst)
    assert res_burst.is_speech is False
    assert res_burst.speech_ms < 200.0

    # 3. Sustained speech-like harmonic signal (450ms at 220Hz) -> accepted
    t_speech = np.arange(int(sr * 0.45), dtype=np.float32) / sr
    speech = 0.25 * np.sin(2 * np.pi * 220.0 * t_speech) + 0.1 * np.sin(2 * np.pi * 440.0 * t_speech)
    pcm16_bytes = (np.clip(speech, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()
    res_speech = gate.evaluate(pcm16_bytes)
    assert res_speech.is_speech is True
    assert res_speech.speech_ms >= 200.0
    assert gate.filter_speech(pcm16_bytes) == pcm16_bytes
    assert gate.filter_speech(burst.astype(np.float32)) is None


def test_chunk_text_for_tts_splits_multi_sentence_cleanly():
    text = (
        "Good morning! Here is your daily briefing. "
        "You have three pending tasks in your organizer today. "
        "Your local Ollama model and MCP servers are online and ready."
    )
    chunks = chunk_text_for_tts(text, max_chars=80)
    assert len(chunks) >= 2
    assert all(len(c) <= 80 for c in chunks)
    assert " ".join(chunks) == text

    # Empty text returns empty list
    assert chunk_text_for_tts("   ") == []


@pytest.mark.asyncio
async def test_synthesize_streaming_chunks_yields_ordered_audio(monkeypatch):
    class _FakeLocalTTS:
        async def generate_speech(self, text: str, language: str | None = None) -> bytes:
            return f"audio:{text}".encode("utf-8")

    class _FakeEntry:
        provider = "kokoro"
        model = "kokoro-82m"
        is_local = True
        timeout_seconds = 5.0

    class _FakeRouter:
        def get_chain(self, pipeline: str):
            return [_FakeEntry()]

    monkeypatch.setattr(
        "app.providers.speech.local_first_tts.get_model_router_service",
        lambda: _FakeRouter(),
    )

    provider = LocalFirstTTSProvider(local_provider=_FakeLocalTTS(), fallback_provider=None)
    items = [
        item
        async for item in synthesize_streaming_chunks(
            "First sentence. Second sentence is shorter.",
            language="en",
            provider=provider,
            max_chars=35,
        )
    ]

    assert len(items) == 2
    assert items[0]["index"] == 0
    assert items[0]["total"] == 2
    assert items[0]["text"] == "First sentence."
    assert items[0]["audio"] == b"audio:First sentence."
    assert items[1]["index"] == 1
    assert items[1]["total"] == 2
    assert items[1]["text"] == "Second sentence is shorter."
    assert items[1]["audio"] == b"audio:Second sentence is shorter."
