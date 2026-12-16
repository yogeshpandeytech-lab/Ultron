"""Unit tests for dynamic STT/TTS Deepgram & ElevenLabs orchestration + 1-click MCP OAuth."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from app.core.middleware.jwt_handler import get_current_user
from app.main import create_app
from app.providers.speech.fast_stt_provider import FastHybridSTTProvider
from app.providers.speech.local_first_tts import LocalFirstTTSProvider
from app.services.env_manager import EnvManager
from app.services.mcp_manager import MCPManager, MCPServerConfig, get_mcp_manager
from app.services.model_router_service import ModelChainEntry, ModelRouterService


@pytest.mark.asyncio
async def test_stt_and_tts_dynamic_routing_for_elevenlabs_and_deepgram(tmp_path: Path):
    svc = ModelRouterService(
        config_path=tmp_path / "routing.json",
        env_manager=EnvManager(env_path=tmp_path / ".env"),
    )
    svc.update_config({
        "stt": [
            {"id": "s1", "provider": "elevenlabs", "model": "scribe_v1", "enabled": True, "api_key_env": "ELEVENLABS_API_KEY"},
            {"id": "s2", "provider": "deepgram", "model": "nova-3", "enabled": True, "api_key_env": "DEEPGRAM_API_KEY"},
        ],
        "tts": [
            {"id": "t1", "provider": "elevenlabs", "model": "eleven_flash_v2_5", "enabled": True, "api_key_env": "ELEVENLABS_API_KEY"},
            {"id": "t2", "provider": "deepgram", "model": "aura-2-thalia-en", "enabled": True, "api_key_env": "DEEPGRAM_API_KEY"},
        ],
    })

    # Discover returns STT + TTS catalogs including Deepgram & ElevenLabs
    disc = await svc.discover_models()
    assert "elevenlabs" in disc["cloud_providers"]
    assert "deepgram" in disc["cloud_providers"]
    assert "nova-3" in disc["cloud_providers"]["deepgram"]["models"]["stt"]
    assert "aura-2-thalia-en" in disc["cloud_providers"]["deepgram"]["models"]["tts"]
    assert "eleven_multilingual_v2" in disc["cloud_providers"]["elevenlabs"]["models"]["tts"]
    assert "scribe_v1" in disc["cloud_providers"]["elevenlabs"]["models"]["stt"]

    stt = FastHybridSTTProvider()
    with (
        patch("app.providers.speech.fast_stt_provider.get_model_router_service", return_value=svc),
        patch("app.providers.speech.fast_stt_provider.resolve_env_secret", return_value="el_test_key"),
        patch("app.providers.speech.fast_stt_provider.ElevenLabsProvider.transcribe", new=AsyncMock(return_value={"transcript": "hello elevenlabs", "language": "en"})),
    ):
        stt_out = await stt.transcribe(b"RIFFdata", "clip.wav")
        assert stt_out["transcript"] == "hello elevenlabs"

    tts = LocalFirstTTSProvider()
    with (
        patch("app.providers.speech.local_first_tts.get_model_router_service", return_value=svc),
        patch("app.providers.speech.local_first_tts.resolve_env_secret", return_value="el_test_key"),
        patch("app.providers.speech.elevenlabs_provider.ElevenLabsProvider.generate_speech", new=AsyncMock(return_value=b"ID3audio")),
    ):
        audio = await tts.generate_speech("Hello boss")
        assert audio == b"ID3audio"

    # Failover from ElevenLabs to Deepgram Aura TTS
    with (
        patch("app.providers.speech.local_first_tts.get_model_router_service", return_value=svc),
        patch("app.providers.speech.local_first_tts.resolve_env_secret", return_value="dg_test_key"),
        patch("app.providers.speech.elevenlabs_provider.ElevenLabsProvider.generate_speech", new=AsyncMock(side_effect=RuntimeError("boom"))),
        patch("app.providers.speech.deepgram_provider.DeepgramTTSProvider.generate_speech", new=AsyncMock(return_value=b"DGaudio")),
    ):
        audio2 = await tts.generate_speech("Fallback to Aura")
        assert audio2 == b"DGaudio"


@pytest.mark.asyncio
async def test_mcp_oauth_pkce_discovery_callback_and_bearer_authorize(tmp_path: Path):
    mgr = MCPManager(storage_path=tmp_path / "mcp_oauth.json")
    mgr.save_servers([
        MCPServerConfig(
            id="notion-mcp",
            name="Notion",
            transport="streamable_http",
            enabled=True,
            url="https://mcp.notion.com/mcp",
        ),
        MCPServerConfig(
            id="github-remote",
            name="GitHub",
            transport="streamable_http",
            enabled=False,
            url="https://api.githubcopilot.com/mcp/",
        ),
    ])

    app = create_app()
    app.dependency_overrides[get_mcp_manager] = lambda: mgr
    app.dependency_overrides[get_current_user] = lambda: {"user_id": "1", "role": "admin", "email": "owner@local"}

    # Mock remote HTTP calls for RFC 9728 + RFC 8414 + DCR + Token exchange
    class _FakeResp:
        def __init__(self, status_code: int, json_body=None, headers=None):
            self.status_code = status_code
            self._json = json_body
            self.headers = headers or {}

        def json(self):
            return self._json

        def raise_for_status(self):
            if self.status_code >= 400:
                raise httpx.HTTPStatusError("err", request=MagicMock(), response=self)

    _orig_post = httpx.AsyncClient.post
    _orig_get = httpx.AsyncClient.get

    async def _fake_post(self, url, **kwargs):
        u = str(url)
        if not u.startswith("https://"):
            return await _orig_post(self, url, **kwargs)
        if "mcp.notion.com/mcp" in u:
            return _FakeResp(401, headers={"www-authenticate": 'Bearer resource_metadata="https://mcp.notion.com/.well-known/oauth-protected-resource/mcp", scope="default"'})
        if "mcp.notion.com/register" in u:
            return _FakeResp(201, {"client_id": "dyn-client-123"})
        if "mcp.notion.com/token" in u:
            return _FakeResp(200, {"access_token": "notion_tok_abc999", "token_type": "Bearer"})
        return _FakeResp(404)

    async def _fake_get(self, url, **kwargs):
        u = str(url)
        if not u.startswith("https://"):
            return await _orig_get(self, url, **kwargs)
        if "oauth-protected-resource" in u:
            return _FakeResp(200, {"authorization_servers": ["https://mcp.notion.com"]})
        if "oauth-authorization-server" in u:
            return _FakeResp(200, {
                "authorization_endpoint": "https://mcp.notion.com/authorize",
                "token_endpoint": "https://mcp.notion.com/token",
                "registration_endpoint": "https://mcp.notion.com/register",
            })
        return _FakeResp(404)

    with (
        patch("httpx.AsyncClient.post", new=_fake_post),
        patch("httpx.AsyncClient.get", new=_fake_get),
        patch("app.services.mcp_manager.LightweightMCPClient.list_tools", new=AsyncMock(return_value=[{"name": "search", "description": "Search Notion"}])),
    ):
        async with AsyncClient(transport=ASGITransport(app=app, client=("127.0.0.1", 50000)), base_url="http://127.0.0.1:8000") as client:
            start = await client.post("/api/v1/admin/mcp/servers/notion-mcp/oauth/start")
            assert start.status_code == 200
            s_data = start.json()
            assert s_data["supported"] is True
            assert s_data["auth_mode"] == "oauth"
            assert "code_challenge_method=S256" in s_data["auth_url"]
            state = s_data["state"]

            cb = await client.get("/api/v1/admin/mcp/oauth/callback", params={"code": "auth_code_1", "state": state})
            assert cb.status_code == 200
            assert "ULTRON Connected: Notion" in cb.text
            assert mgr._servers["notion-mcp"].headers["Authorization"] == "Bearer notion_tok_abc999"
            assert mgr._statuses["notion-mcp"].connected is True

            # 1-click Bearer PAT authorize for GitHub
            auth_gh = await client.post("/api/v1/admin/mcp/servers/github-remote/authorize", json={"token": "ghp_demo12345"})
            assert auth_gh.status_code == 200
            assert mgr._servers["github-remote"].headers["Authorization"] == "Bearer ghp_demo12345"
            assert mgr._statuses["github-remote"].connected is True


@pytest.mark.asyncio
async def test_qwen3_asr_gemini_voice_freellmmodels_and_sequential_warmup(tmp_path: Path, monkeypatch):
    from app.providers.speech.fast_stt_provider import infer_audio_filename_and_mime
    from app.providers.speech.gemini_voice_provider import _wrap_pcm_as_wav
    from app.services.engine_warmup_service import EngineWarmupService

    # 1. Magic-byte audio container detection fixes WebM -> WAV mismatch
    fname, mime = infer_audio_filename_and_mime(b"\x1a\x45\xdf\xa3" + b"\x00" * 20, "audio.wav")
    assert fname == "audio.webm"
    assert mime == "audio/webm"

    # 2. Gemini raw PCM TTS wraps cleanly into RIFF WAVE
    wav = _wrap_pcm_as_wav(b"\x01\x02\x03\x04")
    assert wav.startswith(b"RIFF") and b"WAVE" in wav[:16]

    # 3. ModelRouterService supports freeLLMModels, qwen3_asr, and gemini STT/TTS
    svc = ModelRouterService(
        config_path=tmp_path / "routing.json",
        env_manager=EnvManager(env_path=tmp_path / ".env"),
    )
    updated = svc.update_config({
        "chat": [
            {
                "id": "c-free",
                "provider": "freellmmodels",
                "model": "qwen/qwen3-32b",
                "enabled": True,
                "base_url": "http://127.0.0.1:31415/v1",
                "api_key_env": "FREE_LLM_MODELS_API_KEY",
            }
        ],
        "stt": [
            {"id": "s-qwen", "provider": "qwen3_asr", "model": "Qwen/Qwen3-ASR-1.7B", "enabled": True},
            {"id": "s-gem", "provider": "gemini", "model": "gemini-2.5-flash", "enabled": True},
        ],
        "tts": [
            {"id": "t-gem", "provider": "gemini", "model": "gemini-2.5-flash-preview-tts", "enabled": True},
        ],
    })
    assert updated["chains"]["chat"][0]["provider"] == "freeLLMModels"

    monkeypatch.setenv("FREE_LLM_MODELS_API_KEY", "test_free_gateway_key")
    stt = FastHybridSTTProvider()
    with (
        patch("app.providers.speech.fast_stt_provider.get_model_router_service", return_value=svc),
        patch("app.providers.speech.fast_stt_provider.Qwen3ASRProvider.transcribe", new=AsyncMock(return_value={"transcript": "namaste duniya", "language": "hi"})),
    ):
        qres = await stt.transcribe(b"\x1a\x45\xdf\xa3" + b"\x00" * 16, "audio.wav")
        assert qres["transcript"] == "namaste duniya"

    tts = LocalFirstTTSProvider()
    with (
        patch("app.providers.speech.local_first_tts.get_model_router_service", return_value=svc),
        patch("app.providers.speech.gemini_voice_provider.GeminiVoiceProvider.generate_speech", new=AsyncMock(return_value=wav)),
    ):
        gres = await tts.generate_speech("Hello Boss", language="en")
        assert gres == wav

    # 4. Sequential EngineWarmupService runs cleanly stage by stage and exposes /health/engines
    warmup = EngineWarmupService()
    with (
        patch("app.services.engine_warmup_service.get_model_router_service", return_value=svc),
        patch.object(warmup, "_run_stage", new=AsyncMock(return_value=("ready", "Warm OK"))),
        patch.object(warmup, "_broadcast_update", new=AsyncMock()),
    ):
        snap = await warmup.run_warmup()
        assert snap["status"] == "ready"
        assert snap["progress_pct"] == 100
        assert snap["summary"]["total"] == len(snap["engines"])
        assert snap["summary"]["ready"] == snap["summary"]["total"]

    app = create_app()
    app.dependency_overrides[get_current_user] = lambda: {"user_id": "2", "role": "admin", "email": "owner@ultron.app"}
    with patch("app.api.v1.health.get_engine_warmup_service", return_value=warmup):
        async with AsyncClient(transport=ASGITransport(app=app, client=("127.0.0.1", 50000)), base_url="http://127.0.0.1:8000") as client:
            resp = await client.get("/api/v1/health/engines")
            assert resp.status_code == 200
            assert resp.json()["status"] == "ready"


@pytest.mark.asyncio
async def test_sota_open_source_stt_tts_and_pipeline_telemetry(tmp_path: Path):
    svc = ModelRouterService(
        config_path=tmp_path / "routing.json",
        env_manager=EnvManager(env_path=tmp_path / ".env"),
    )
    svc.update_config({
        "stt": [
            {"id": "p1", "provider": "parakeet", "model": "nvidia/parakeet-tdt-0.6b-v2", "enabled": True, "api_key_env": "HF_TOKEN"},
        ],
        "tts": [
            {"id": "q1", "provider": "qwen3_tts", "model": "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice", "enabled": True, "api_key_env": "DASHSCOPE_API_KEY"},
            {"id": "f1", "provider": "fish_speech", "model": "fishaudio/openaudio-s1-mini", "enabled": True, "api_key_env": "FISH_AUDIO_API_KEY"},
        ],
    })

    stt = FastHybridSTTProvider()
    with (
        patch("app.providers.speech.fast_stt_provider.get_model_router_service", return_value=svc),
        patch("app.providers.speech.fast_stt_provider.ParakeetSTTProvider.transcribe", new=AsyncMock(return_value={"transcript": "hey ultron status", "language": "en"})),
    ):
        pres = await stt.transcribe(b"\x1a\x45\xdf\xa3" + b"\x00" * 16, "voice.webm")
        assert pres["transcript"] == "hey ultron status"

    wav = b"RIFF$\x00\x00\x00WAVEfmt " + b"\x00" * 20
    tts = LocalFirstTTSProvider()
    with (
        patch("app.providers.speech.local_first_tts.get_model_router_service", return_value=svc),
        patch("app.providers.speech.qwen_tts_provider.Qwen3TTSProvider.generate_speech", new=AsyncMock(side_effect=RuntimeError("qwen skip"))),
        patch("app.providers.speech.fish_speech_provider.FishSpeechTTSProvider.generate_speech", new=AsyncMock(return_value=wav)),
    ):
        fres = await tts.generate_speech("All systems active", language="en")
        assert fres == wav

    from app.core.pipeline_telemetry import emit_pipeline_stage

    sent: list[tuple[str, dict]] = []

    async def _fake_send_to_user(uid: str, payload: dict, channel: str = "nexus"):
        sent.append((uid, payload))

    with patch("app.api.v1.nexus.websocket_manager.send_to_user", new=AsyncMock(side_effect=_fake_send_to_user)):
        await emit_pipeline_stage(
            user_id="2",
            task_id="TASK-9999",
            task_type="Voice Command",
            node="stt",
            label="Parakeet TDT",
            status="completed",
            node_pct=100,
            overall_pct=45,
            latency_ms=42,
        )
    assert len(sent) == 1
    assert sent[0][1]["type"] == "nexus.pipeline.stage"
    assert sent[0][1]["node"] == "stt"
    assert sent[0][1]["node_pct"] == 100
    assert sent[0][1]["latency_ms"] == 42


@pytest.mark.asyncio
async def test_greeting_routes_dynamically_through_llm_without_static_stub():
    from app.persona.models import PersonaSettings
    from app.services.routes.chat_service import ChatService

    mock_classifier = MagicMock()
    mock_classifier.process_query = AsyncMock(
        return_value={
            "category": "Greeting",
            "message": "STATIC_CANNED_STUB_MUST_NOT_RETURN",
            "emotion": "neutral",
        }
    )
    mock_chat_repo = MagicMock()
    mock_chat_repo.save_chat_turn = AsyncMock()
    mock_client_repo = MagicMock()
    mock_client_repo.get_user_by_id = AsyncMock(return_value=None)
    mock_features = MagicMock()
    mock_features.get_all = AsyncMock(return_value=[])

    with (
        patch("app.services.routes.chat_service.get_embedder", return_value=MagicMock()),
        patch("app.services.routes.chat_service.get_reranker", return_value=MagicMock()),
        patch("app.services.routes.chat_service.RedisRepository") as mock_redis_cls,
        patch("app.services.routes.chat_service.QdrantRepository", return_value=MagicMock()),
        patch("app.services.routes.chat_service.RetrievalService") as mock_ret_cls,
        patch("app.services.routes.chat_service.AnswerService") as mock_ans_cls,
        patch("app.services.routes.chat_service.emit_pipeline_stage", new=AsyncMock()),
    ):
        mock_redis_cls.return_value.get_history = AsyncMock(return_value=[])
        mock_redis_cls.return_value.get_summary = AsyncMock(return_value=None)
        mock_redis_cls.return_value.append_history = AsyncMock()
        mock_ret_cls.return_value.retrieve = AsyncMock(return_value=[])
        mock_ans_cls.return_value.generate_answer = AsyncMock(
            return_value={"answer": "I'm online and ready - what should we tackle first?", "lead": False}
        )

        svc = ChatService(
            classifier_pipeline=mock_classifier,
            chat_repo=mock_chat_repo,
            email_repo=MagicMock(),
            client_repo=mock_client_repo,
            features_service=mock_features,
        )
        svc._get_persona_settings = AsyncMock(return_value=PersonaSettings(enabled=True))

        resp = await svc.handle_message(
            user_id="2",
            conversation_id=None,
            query="hey ultron",
            db=MagicMock(),
        )
        assert "online and ready" in (resp.answer or "")
        assert "STATIC_CANNED_STUB" not in (resp.answer or "")
        mock_ans_cls.return_value.generate_answer.assert_awaited_once()
        mock_ret_cls.return_value.retrieve.assert_not_awaited()
