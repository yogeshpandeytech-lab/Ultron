"""
Unit tests for ULT-101 (health live), ULT-102 (Dynamic .env Manager),
and ULT-103 (Dynamic Multi-Model Priority & Fallback Chain Engine).

Strictly hermetic: all filesystem writes target pytest tmp_path and all
external HTTP/provider calls are mocked — never touching BotBackend/.env,
BotBackend/data/model_routing.json, or production databases.
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from app.config import settings
from app.core.exceptions import ProviderError
from app.core.fallback_notifier import reset_fallback_callback, set_fallback_callback
from app.core.middleware.jwt_handler import get_current_user
from app.main import create_app
from app.providers.llm.base import LLMReply
from app.providers.llm.orchestrator import LLMOrchestrator
from app.providers.speech.fast_stt_provider import FastHybridSTTProvider
from app.providers.speech.local_first_tts import LocalFirstTTSProvider
from app.services.env_manager import EnvManager, get_env_manager, is_secret_key, mask_secret_value
from app.services.model_router_service import ModelChainEntry, ModelRouterService, get_model_router_service
from app.services.pipeline.query_preprocessing_service import QueryLLMService


@pytest.fixture
def isolated_env_and_router(tmp_path: Path):
    """Provide isolated EnvManager + ModelRouterService backed by tmp_path and restore settings/environ."""
    tracked_keys = [
        "PROJECT_NAME",
        "ASSISTANT_NAME",
        "ENVIRONMENT",
        "DEBUG",
        "LLM_PROVIDER",
        "GROQ_API_KEY",
        "GROQ_MODEL",
        "GEMINI_API_KEY",
        "GEMINI_MODEL",
        "OPENAI_API_KEY",
        "OPENAI_MODEL",
        "DEEPGRAM_API_KEY",
        "DEEPGRAM_MODEL",
        "HF_TOKEN",
        "SECRET_KEY",
        "SMTP_PORT",
        "SMTP_PASSWORD",
        "OLLAMA_HOST",
        "OLLAMA_BASE_URL",
        "OLLAMA_MODEL",
        "OLLAMA_VISION_MODEL",
        "OLLAMA_TIMEOUT",
        "VOICE_STT_MODEL",
        "EMBEDDING_MODEL_NAME",
        "ALLOW_LAN_BIND",
        "REDIS_URL",
        "CUSTOM_APP_FLAG",
        "CUSTOM_RECOVERY_CODE",
        "CUSTOM_API_TOKEN",
        "SHORT_SECRET",
        "CUSTOM_COMPAT_KEY",
    ]
    saved_settings = {k: getattr(settings, k) for k in tracked_keys if hasattr(settings, k)}
    saved_environ = {k: os.environ.get(k) for k in tracked_keys}

    env_path = tmp_path / ".env"
    example_path = tmp_path / ".env.example"
    routing_path = tmp_path / "data" / "model_routing.json"

    example_path.write_text(
        "# General\nPROJECT_NAME=\"Ultron Backend\"\nOLLAMA_MODEL=llama3.2\nGROQ_API_KEY=\n",
        encoding="utf-8",
    )
    env_path.write_text(
        "# Existing Ultron config\n"
        "PROJECT_NAME=\"Ultron Backend\"\n"
        "LLM_PROVIDER=ollama\n"
        "OLLAMA_HOST=http://127.0.0.1:11434\n"
        "OLLAMA_MODEL=llama3.2\n"
        "OLLAMA_TIMEOUT=25.0\n"
        "GROQ_API_KEY=example_groq_secret_12345678\n"
        "GEMINI_API_KEY=example_gemini_secret_9876\n"
        "OPENAI_API_KEY=\n"
        "DEEPGRAM_API_KEY=\n"
        "HF_TOKEN=\n"
        "SMTP_PASSWORD=pass77\n"
        "SECRET_KEY=example_jwt_signing_key_abcd\n"
        "REDIS_URL=redis://:example_redis_pw_99@127.0.0.1:6379/1\n"
        "ALLOW_LAN_BIND=false\n",
        encoding="utf-8",
    )

    env_mgr = EnvManager(env_path=env_path, env_example_path=example_path, settings_obj=settings)
    router_svc = ModelRouterService(config_path=routing_path, env_manager=env_mgr, settings_obj=settings)

    # Align in-memory settings with initial temp .env
    env_mgr.reload_env()

    try:
        yield env_mgr, router_svc, tmp_path
    finally:
        for k, val in saved_settings.items():
            setattr(settings, k, val)
        for k, val in saved_environ.items():
            if val is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = val


@pytest.fixture
def admin_app(isolated_env_and_router):
    env_mgr, router_svc, _ = isolated_env_and_router
    app = create_app()
    app.dependency_overrides[get_env_manager] = lambda: env_mgr
    app.dependency_overrides[get_model_router_service] = lambda: router_svc
    app.dependency_overrides[get_current_user] = lambda: {
        "user_id": "1",
        "name": "Ultron Owner",
        "role": "admin",
    }
    yield app
    app.dependency_overrides.clear()


# ==============================================================================
# ULT-101: Health Live Identity
# ==============================================================================

@pytest.mark.asyncio
async def test_health_live_reports_ultron_identity(admin_app):
    transport = ASGITransport(app=admin_app)
    async with AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as ac:
        res = await ac.get("/api/v1/health/live")
    assert res.status_code == 200
    body = res.json()
    assert body == {
        "status": "ok",
        "app": "ultron",
        "project": settings.PROJECT_NAME,
        "assistant": settings.ASSISTANT_NAME,
    }


# ==============================================================================
# ULT-102: Dynamic .env Manager Security, Masking, Validation & Hot-Reload
# ==============================================================================

@pytest.mark.asyncio
async def test_admin_env_requires_admin_and_loopback(isolated_env_and_router):
    env_mgr, router_svc, _ = isolated_env_and_router
    app = create_app()
    app.dependency_overrides[get_env_manager] = lambda: env_mgr
    app.dependency_overrides[get_model_router_service] = lambda: router_svc

    # 1. Unauthenticated -> 401
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8000") as ac:
        assert (await ac.get("/api/v1/admin/env")).status_code == 401
        assert (await ac.put("/api/v1/admin/env", json={"updates": {"OLLAMA_MODEL": "llama3.2"}})).status_code == 401
        assert (await ac.post("/api/v1/admin/env/reload")).status_code == 401

    # 2. Non-admin user -> 403
    app.dependency_overrides[get_current_user] = lambda: {"user_id": "2", "name": "Guest", "role": "user"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8000") as ac:
        assert (await ac.get("/api/v1/admin/env")).status_code == 403

    # 3. Admin from non-loopback LAN IP -> 403
    app.dependency_overrides[get_current_user] = lambda: {"user_id": "1", "name": "Admin", "role": "admin"}
    remote_transport = ASGITransport(app=app, client=("192.168.1.50", 54321))
    async with AsyncClient(transport=remote_transport, base_url="http://127.0.0.1:8000") as ac:
        assert (await ac.get("/api/v1/admin/env")).status_code == 403
        assert (await ac.put("/api/v1/admin/env", json={"updates": {"OLLAMA_MODEL": "qwen2.5"}})).status_code == 403
        assert (await ac.post("/api/v1/admin/env/reload")).status_code == 403


@pytest.mark.asyncio
async def test_admin_env_masks_all_secrets_and_groups_categories(admin_app, isolated_env_and_router):
    env_mgr, _, _ = isolated_env_and_router
    # Add custom secret & non-secret keys to temp .env
    with env_mgr.env_path.open("a", encoding="utf-8") as f:
        f.write("CUSTOM_RECOVERY_CODE=example_recov_998877\n")
        f.write("SHORT_SECRET=tiny\n")
        f.write("CUSTOM_APP_FLAG=alpha\n")

    async with AsyncClient(transport=ASGITransport(app=admin_app), base_url="http://127.0.0.1:8000") as ac:
        res = await ac.get("/api/v1/admin/env")
    assert res.status_code == 200
    data = res.json()

    expected_categories = {
        "llm_vision",
        "ollama",
        "speech",
        "rag_vector",
        "database_redis",
        "security_network",
        "email",
        "general",
    }
    assert set(data["categories"].keys()) == expected_categories

    raw_text = res.text
    for forbidden_secret in (
        "example_groq_secret_12345678",
        "example_gemini_secret_9876",
        "pass77",
        "example_jwt_signing_key_abcd",
        "example_redis_pw_99",
        "example_recov_998877",
        "tiny",
    ):
        assert forbidden_secret not in raw_text

    # Verify preview format & is_set flags
    llm_vars = {item["key"]: item for item in data["categories"]["llm_vision"]}
    assert llm_vars["GROQ_API_KEY"]["is_secret"] is True
    assert llm_vars["GROQ_API_KEY"]["is_set"] is True
    assert llm_vars["GROQ_API_KEY"]["value"] == "****5678"
    assert llm_vars["OPENAI_API_KEY"]["is_set"] is False
    assert llm_vars["OPENAI_API_KEY"]["value"] == ""

    email_vars = {item["key"]: item for item in data["categories"]["email"]}
    assert email_vars["SMTP_PASSWORD"]["value"] == "****"
    assert email_vars["SMTP_PASSWORD"]["is_set"] is True

    db_vars = {item["key"]: item for item in data["categories"]["database_redis"]}
    assert db_vars["REDIS_URL"]["value"] == "redis://:****@127.0.0.1:6379/1"

    custom_map = {item["key"]: item for item in data["custom_vars"]}
    assert custom_map["CUSTOM_RECOVERY_CODE"]["is_secret"] is True
    assert custom_map["CUSTOM_RECOVERY_CODE"]["value"] == "****8877"
    assert custom_map["SHORT_SECRET"]["value"] == "****"
    assert custom_map["CUSTOM_APP_FLAG"]["is_secret"] is False
    assert custom_map["CUSTOM_APP_FLAG"]["value"] == "alpha"


def test_secret_masking_helpers():
    assert is_secret_key("GROQ_API_KEY") is True
    assert is_secret_key("SMTP_PASSWORD") is True
    assert is_secret_key("SECRET_KEY") is True
    assert is_secret_key("HF_TOKEN") is True
    assert is_secret_key("OWNER_RECOVERY_CODE") is True
    assert is_secret_key("OLLAMA_MODEL") is False
    assert mask_secret_value("") == ""
    assert mask_secret_value("abc") == "****"
    assert mask_secret_value("abcdefgh") == "****efgh"


@pytest.mark.asyncio
async def test_admin_env_put_preserves_secrets_creates_bak_and_hot_reloads(
    admin_app, isolated_env_and_router, caplog
):
    env_mgr, _, _ = isolated_env_and_router
    new_secret_sample = "example_new_openai_secret_4321"

    with caplog.at_level("DEBUG"):
        async with AsyncClient(transport=ASGITransport(app=admin_app), base_url="http://127.0.0.1:8000") as ac:
            res = await ac.put(
                "/api/v1/admin/env",
                json={
                    "updates": {
                        "OLLAMA_MODEL": "qwen2.5:7b",
                        "OLLAMA_TIMEOUT": 42.5,
                        "SMTP_PORT": 2525,
                        "GROQ_API_KEY": "****5678",  # masked sentinel -> must preserve!
                        "GEMINI_API_KEY": "",  # empty -> must preserve!
                        "SECRET_KEY": "__KEEP__",  # explicit sentinel -> must preserve!
                        "SMTP_PASSWORD": None,  # null -> must preserve!
                        "OPENAI_API_KEY": new_secret_sample,
                    },
                    "custom_vars": {
                        "CUSTOM_APP_FLAG": "beta",
                        "CUSTOM_API_TOKEN": "example_custom_tok_7777",
                    },
                },
            )

    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "ok"

    # Backup .env.bak created with previous content
    assert env_mgr.backup_path.exists()
    bak_content = env_mgr.backup_path.read_text(encoding="utf-8")
    assert "OLLAMA_MODEL=llama3.2" in bak_content
    assert "GROQ_API_KEY=example_groq_secret_12345678" in bak_content

    # New .env preserves untouched secrets and comments, and writes updated values
    new_env_text = env_mgr.env_path.read_text(encoding="utf-8")
    assert "# Existing Ultron config" in new_env_text
    assert "GROQ_API_KEY=example_groq_secret_12345678" in new_env_text
    assert "GEMINI_API_KEY=example_gemini_secret_9876" in new_env_text
    assert "SECRET_KEY=example_jwt_signing_key_abcd" in new_env_text
    assert "SMTP_PASSWORD=pass77" in new_env_text
    assert f"OPENAI_API_KEY={new_secret_sample}" in new_env_text
    assert "OLLAMA_MODEL=qwen2.5:7b" in new_env_text
    assert "CUSTOM_APP_FLAG=beta" in new_env_text

    # In-place live Settings & os.environ hot-reload
    assert settings.OLLAMA_MODEL == "qwen2.5:7b"
    assert settings.OLLAMA_TIMEOUT == 42.5
    assert settings.SMTP_PORT == 2525
    assert settings.OPENAI_API_KEY == new_secret_sample
    assert settings.GROQ_API_KEY == "example_groq_secret_12345678"
    assert os.environ["CUSTOM_APP_FLAG"] == "beta"

    # Zero secret logging invariant
    all_logs = "\n".join(r.getMessage() for r in caplog.records)
    assert new_secret_sample not in all_logs
    assert "example_custom_tok_7777" not in all_logs
    assert "example_groq_secret_12345678" not in all_logs


@pytest.mark.asyncio
async def test_admin_env_validation_rules(admin_app):
    async with AsyncClient(transport=ASGITransport(app=admin_app), base_url="http://127.0.0.1:8000") as ac:
        # 1. ALLOW_LAN_BIND rejects non-bool strings/ints
        for bad_val in ("true", "false", "1", 1):
            r = await ac.put("/api/v1/admin/env", json={"updates": {"ALLOW_LAN_BIND": bad_val}})
            assert r.status_code == 422

        # Explicit boolean succeeds
        r_ok = await ac.put("/api/v1/admin/env", json={"updates": {"ALLOW_LAN_BIND": True}})
        assert r_ok.status_code == 200
        assert settings.ALLOW_LAN_BIND is True

        # 2. Invalid int / port / float / URL rejected
        assert (await ac.put("/api/v1/admin/env", json={"updates": {"SMTP_PORT": 99999}})).status_code == 422
        assert (await ac.put("/api/v1/admin/env", json={"updates": {"OLLAMA_TIMEOUT": -1}})).status_code == 422
        assert (await ac.put("/api/v1/admin/env", json={"updates": {"OLLAMA_HOST": "not-a-url"}})).status_code == 422
        assert (await ac.put("/api/v1/admin/env", json={"updates": {"OLLAMA_HOST": "http://127.0.0.1\nEVIL=1"}})).status_code == 422
        assert (await ac.put("/api/v1/admin/env", json={"updates": {"BAD KEY": "x"}})).status_code == 422

        # 3. Non-loopback OLLAMA_HOST produces clear security warning
        r_warn = await ac.put(
            "/api/v1/admin/env",
            json={"updates": {"OLLAMA_HOST": "http://192.168.1.99:11434"}},
        )
        assert r_warn.status_code == 200
        assert any("non-loopback" in w.lower() for w in r_warn.json()["warnings"])


@pytest.mark.asyncio
async def test_admin_env_reload_endpoint(admin_app, isolated_env_and_router):
    env_mgr, _, _ = isolated_env_and_router
    # Edit .env externally
    content = env_mgr.env_path.read_text(encoding="utf-8").replace("OLLAMA_MODEL=llama3.2", "OLLAMA_MODEL=mistral:7b")
    env_mgr.env_path.write_text(content, encoding="utf-8")

    with patch("app.api.deps.get_dotnet_client.cache_clear") as mock_dotnet_cc, \
         patch("app.api.deps.get_deepgram_provider.cache_clear") as mock_dg_cc:
        async with AsyncClient(transport=ASGITransport(app=admin_app), base_url="http://127.0.0.1:8000") as ac:
            res = await ac.post("/api/v1/admin/env/reload")

    assert res.status_code == 200
    assert settings.OLLAMA_MODEL == "mistral:7b"
    assert mock_dotnet_cc.call_count >= 1
    assert mock_dg_cc.call_count >= 1


# ==============================================================================
# ULT-103: Multi-Model Priority & Fallback Chain Engine
# ==============================================================================

@pytest.mark.asyncio
async def test_admin_models_requires_admin_and_loopback(isolated_env_and_router):
    env_mgr, router_svc, _ = isolated_env_and_router
    app = create_app()
    app.dependency_overrides[get_env_manager] = lambda: env_mgr
    app.dependency_overrides[get_model_router_service] = lambda: router_svc

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8000") as ac:
        assert (await ac.get("/api/v1/admin/models/config")).status_code == 401
        assert (await ac.get("/api/v1/admin/models/discover")).status_code == 401

    app.dependency_overrides[get_current_user] = lambda: {"user_id": "1", "name": "Admin", "role": "admin"}
    remote_transport = ASGITransport(app=app, client=("10.0.0.42", 44444))
    async with AsyncClient(transport=remote_transport, base_url="http://127.0.0.1:8000") as ac:
        assert (await ac.get("/api/v1/admin/models/config")).status_code == 403
        assert (
            await ac.put(
                "/api/v1/admin/models/config",
                json={
                    "chains": {
                        "chat": [
                            {
                                "id": "c1",
                                "provider": "dummy",
                                "model": "dummy",
                                "label": "Dummy",
                                "enabled": True,
                                "is_local": True,
                                "timeout_seconds": 5.0,
                            }
                        ]
                    }
                },
            )
        ).status_code == 403
        assert (await ac.get("/api/v1/admin/models/discover")).status_code == 403
        assert (
            await ac.post(
                "/api/v1/admin/models/test",
                json={"pipeline": "chat", "provider": "dummy", "model": "dummy"},
            )
        ).status_code == 403


@pytest.mark.asyncio
async def test_admin_models_config_get_put_validation_and_env_sync(admin_app, isolated_env_and_router):
    env_mgr, router_svc, _ = isolated_env_and_router
    async with AsyncClient(transport=ASGITransport(app=admin_app), base_url="http://127.0.0.1:8000") as ac:
        get_res = await ac.get("/api/v1/admin/models/config")
        assert get_res.status_code == 200
        cfg = get_res.json()
        assert set(cfg["chains"].keys()) == {"chat", "planner", "vision", "stt", "tts", "embeddings"}
        assert cfg["chains"]["chat"][0]["provider"] == "ollama"
        assert cfg["chains"]["tts"][0]["provider"] == "kokoro"

        # Reject invalid empty chain, disabled-only chain, unknown provider, missing base_url, raw secret in api_key_env
        assert (await ac.put("/api/v1/admin/models/config", json={"chains": {"chat": []}})).status_code == 422
        assert (
            await ac.put(
                "/api/v1/admin/models/config",
                json={
                    "chains": {
                        "chat": [
                            {
                                "id": "c1",
                                "provider": "ollama",
                                "model": "llama3.2",
                                "label": "Ollama",
                                "enabled": False,
                                "is_local": True,
                                "timeout_seconds": 20.0,
                            }
                        ]
                    }
                },
            )
        ).status_code == 422
        assert (
            await ac.put(
                "/api/v1/admin/models/config",
                json={
                    "chains": {
                        "tts": [
                            {
                                "id": "t1",
                                "provider": "ollama",
                                "model": "llama3.2",
                                "label": "Invalid",
                                "enabled": True,
                                "is_local": True,
                                "timeout_seconds": 20.0,
                            }
                        ]
                    }
                },
            )
        ).status_code == 422
        assert (
            await ac.put(
                "/api/v1/admin/models/config",
                json={
                    "chains": {
                        "chat": [
                            {
                                "id": "c-compat",
                                "provider": "openai_compatible",
                                "model": "local-lm",
                                "label": "LM Studio",
                                "enabled": True,
                                "is_local": True,
                                "timeout_seconds": 20.0,
                            }
                        ]
                    }
                },
            )
        ).status_code == 422

        # Valid update: reorder chat to groq -> ollama, update stt & vision
        put_res = await ac.put(
            "/api/v1/admin/models/config",
            json={
                "chains": {
                    "chat": [
                        {
                            "id": "chat-groq-1",
                            "provider": "groq",
                            "model": "llama-3.3-70b-versatile",
                            "label": "Groq 70B",
                            "enabled": True,
                            "is_local": False,
                            "timeout_seconds": 15.0,
                            "api_key_env": "GROQ_API_KEY",
                        },
                        {
                            "id": "chat-ollama-2",
                            "provider": "ollama",
                            "model": "qwen2.5:14b",
                            "label": "Local Qwen",
                            "enabled": True,
                            "is_local": True,
                            "timeout_seconds": 30.0,
                        },
                    ],
                }
            },
        )
        assert put_res.status_code == 200, put_res.text
        updated = put_res.json()
        assert updated["chains"]["chat"][0]["provider"] == "groq"
        assert router_svc.config_path.exists()
        # Synced primary vars to settings and .env
        assert settings.LLM_PROVIDER == "groq"
        assert settings.GROQ_MODEL == "llama-3.3-70b-versatile"
        assert "GROQ_MODEL=llama-3.3-70b-versatile" in env_mgr.env_path.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_admin_models_discover_online_and_offline(admin_app):
    def fake_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {"name": "qwen3-vl:8b", "size": 5000000000},
                        {"name": "llama3.2:latest", "size": 2000000000},
                    ]
                },
            )
        if request.url.path == "/api/show":
            body = json.loads(request.content.decode("utf-8"))
            if body.get("model") == "qwen3-vl:8b":
                return httpx.Response(
                    200,
                    json={
                        "capabilities": ["completion", "vision", "tools"],
                        "details": {"family": "qwen3vl", "parameter_size": "8B", "quantization_level": "Q4_K_M"},
                    },
                )
            return httpx.Response(
                200,
                json={
                    "capabilities": ["completion", "tools"],
                    "details": {"family": "llama", "parameter_size": "3B", "quantization_level": "Q4_K_M"},
                },
            )
        return httpx.Response(404)

    mock_transport = httpx.MockTransport(fake_handler)
    real_async_client = httpx.AsyncClient

    def client_factory(*args, **kwargs):
        kwargs["transport"] = mock_transport
        return real_async_client(*args, **kwargs)

    with patch("app.services.model_router_service.httpx.AsyncClient", side_effect=client_factory):
        async with AsyncClient(transport=ASGITransport(app=admin_app), base_url="http://127.0.0.1:8000") as ac:
            res = await ac.get("/api/v1/admin/models/discover")

    assert res.status_code == 200
    data = res.json()
    assert data["ollama"]["status"] == "online"
    models = {m["name"]: m for m in data["ollama"]["models"]}
    assert models["qwen3-vl:8b"]["capabilities"]["vision"] is True
    assert models["qwen3-vl:8b"]["capabilities"]["tools"] is True
    assert models["llama3.2:latest"]["capabilities"]["tools"] is True
    assert data["cloud_providers"]["groq"]["is_configured"] is True
    assert "example_groq_secret_12345678" not in res.text

    # Offline Ollama returns clean offline status
    def offline_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused", request=request)

    offline_transport = httpx.MockTransport(offline_handler)

    def offline_client_factory(*args, **kwargs):
        kwargs["transport"] = offline_transport
        return real_async_client(*args, **kwargs)

    with patch("app.services.model_router_service.httpx.AsyncClient", side_effect=offline_client_factory):
        async with AsyncClient(transport=ASGITransport(app=admin_app), base_url="http://127.0.0.1:8000") as ac:
            res_off = await ac.get("/api/v1/admin/models/discover")

    assert res_off.status_code == 200
    assert res_off.json()["ollama"]["status"] == "offline"
    assert res_off.json()["ollama"]["models"] == []


@pytest.mark.asyncio
async def test_admin_models_probe_endpoint(admin_app):
    def probe_handler(request: httpx.Request) -> httpx.Response:
        if "1234" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": "OK"}}],
                    "usage": {"prompt_tokens": 3, "completion_tokens": 1},
                    "model": "lmstudio-model",
                },
            )
        raise httpx.ConnectError("unreachable", request=request)

    real_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(probe_handler)

    def client_factory(*args, **kwargs):
        kwargs["transport"] = transport
        return real_async_client(*args, **kwargs)

    with patch("app.providers.llm.openai_compatible.httpx.AsyncClient", side_effect=client_factory), \
         patch("app.providers.llm.ollama.httpx.AsyncClient", side_effect=client_factory):
        async with AsyncClient(transport=ASGITransport(app=admin_app), base_url="http://127.0.0.1:8000") as ac:
            ok_res = await ac.post(
                "/api/v1/admin/models/test",
                json={
                    "pipeline": "chat",
                    "provider": "openai_compatible",
                    "model": "lmstudio-model",
                    "base_url": "http://127.0.0.1:1234/v1",
                },
            )
            fail_res = await ac.post(
                "/api/v1/admin/models/test",
                json={
                    "pipeline": "chat",
                    "provider": "ollama",
                    "model": "llama3.2",
                },
            )

    assert ok_res.status_code == 200
    assert ok_res.json()["ok"] is True
    assert isinstance(ok_res.json()["latency_ms"], int)
    assert fail_res.status_code == 200
    assert fail_res.json()["ok"] is False
    assert fail_res.json()["error"]


# ==============================================================================
# Dynamic Routing & Fallback Notice Verification Across Orchestrator/STT/TTS
# ==============================================================================

@pytest.mark.asyncio
async def test_orchestrator_uses_dynamic_chain_and_emits_fallback_notice(isolated_env_and_router):
    _, router_svc, _ = isolated_env_and_router

    router_svc.update_config({
        "chat": [
            {
                "id": "chat-1",
                "provider": "ollama",
                "model": "qwen2.5:14b",
                "label": "Local Qwen",
                "enabled": True,
                "is_local": True,
                "timeout_seconds": 5.0,
            },
            {
                "id": "chat-2",
                "provider": "openai_compatible",
                "model": "custom-model-v1",
                "label": "Local vLLM",
                "enabled": True,
                "is_local": True,
                "timeout_seconds": 5.0,
                "base_url": "http://127.0.0.1:1234/v1",
            },
        ]
    })

    notices: list[dict] = []

    async def capture_notice(payload: dict) -> None:
        notices.append(payload)

    failing_ollama = MagicMock()
    failing_ollama.chat = AsyncMock(side_effect=ProviderError("Ollama connection refused"))

    compat_ok = MagicMock()
    compat_ok.chat = AsyncMock(return_value=LLMReply(text="compat reply", tokens_in=5, tokens_out=4, model="custom-model-v1"))

    def fake_create(provider_name, **kwargs):
        if provider_name == "ollama":
            assert kwargs["model"] == "qwen2.5:14b"
            return failing_ollama
        if provider_name == "openai_compatible":
            assert kwargs["model"] == "custom-model-v1"
            assert kwargs["base_url"] == "http://127.0.0.1:1234/v1"
            return compat_ok
        raise AssertionError(f"Unexpected provider {provider_name}")

    orch = LLMOrchestrator()
    token = set_fallback_callback(capture_notice)
    try:
        with patch("app.providers.llm.orchestrator.get_model_router_service", return_value=router_svc), \
             patch("app.providers.llm.orchestrator.LLMFactory.create_provider", side_effect=fake_create):
            reply = await orch.chat(messages=[{"role": "user", "content": "hi"}])

            assert reply.text == "compat reply"
            assert len(notices) == 1
            assert notices[0]["kind"] == "llm"
            assert notices[0]["local_model"] == "ollama/qwen2.5:14b"
            assert notices[0]["fallback_model"] == "openai_compatible/custom-model-v1"

            # Reorder dynamically on the same live orchestrator instance -> compat first now!
            router_svc.update_config({
                "chat": [
                    {
                        "id": "chat-2",
                        "provider": "openai_compatible",
                        "model": "custom-model-v1",
                        "label": "Local vLLM",
                        "enabled": True,
                        "is_local": True,
                        "timeout_seconds": 5.0,
                        "base_url": "http://127.0.0.1:1234/v1",
                    },
                    {
                        "id": "chat-1",
                        "provider": "ollama",
                        "model": "qwen2.5:14b",
                        "label": "Local Qwen",
                        "enabled": True,
                        "is_local": True,
                        "timeout_seconds": 5.0,
                    },
                ]
            })
            failing_ollama.chat.reset_mock()
            reply2 = await orch.chat(messages=[{"role": "user", "content": "hi again"}])
            assert reply2.text == "compat reply"
            assert failing_ollama.chat.call_count == 0
    finally:
        reset_fallback_callback(token)


@pytest.mark.asyncio
async def test_query_llm_service_respects_planner_and_vision_routing(isolated_env_and_router):
    _, router_svc, _ = isolated_env_and_router
    router_svc.update_config({
        "planner": [
            {
                "id": "plan-ollama",
                "provider": "ollama",
                "model": "llama3.2",
                "label": "Local Planner",
                "enabled": True,
                "is_local": True,
                "timeout_seconds": 5.0,
            },
            {
                "id": "plan-gemini",
                "provider": "gemini",
                "model": "gemini-3-flash-preview",
                "label": "Gemini Planner",
                "enabled": True,
                "is_local": False,
                "timeout_seconds": 5.0,
                "api_key_env": "GEMINI_API_KEY",
            },
        ],
        "vision": [
            {
                "id": "vis-gemini-first",
                "provider": "gemini",
                "model": "gemini-2.5-flash",
                "label": "Gemini Vision",
                "enabled": True,
                "is_local": False,
                "timeout_seconds": 5.0,
                "api_key_env": "GEMINI_API_KEY",
            },
        ],
    })

    svc = QueryLLMService()
    mock_ollama = MagicMock()
    mock_ollama.chat = AsyncMock(side_effect=ProviderError("ollama down"))

    mock_gemini_query = MagicMock()
    mock_gemini_query.generate = AsyncMock(return_value=LLMReply(text="rewritten query", tokens_in=5, tokens_out=3, model="gemini-3-flash-preview"))
    mock_gemini_query.generate_vision = AsyncMock(
        return_value=LLMReply(
            text='{"thought": "found button", "goal_achieved": false, "action_type": "left_click", "x_norm": 400, "y_norm": 300}',
            tokens_in=10,
            tokens_out=20,
            model="gemini-2.5-flash",
        )
    )

    notices: list[dict] = []

    async def capture(p: dict) -> None:
        notices.append(p)

    token = set_fallback_callback(capture)
    try:
        with patch("app.services.pipeline.query_preprocessing_service.get_model_router_service", return_value=router_svc), \
             patch("app.providers.llm.orchestrator.get_model_router_service", return_value=router_svc), \
             patch("app.services.pipeline.query_preprocessing_service.LLMFactory.create_provider", return_value=mock_ollama), \
             patch("app.services.pipeline.query_preprocessing_service.GeminiQueryProvider", return_value=mock_gemini_query), \
             patch("app.providers.llm.gemini_query_provider.GeminiQueryProvider", return_value=mock_gemini_query):
            out = await svc.generate("find invoices", "rewrite cleanly")
            assert out == "rewritten query"
            assert len(notices) == 1
            assert notices[0]["local_model"] == "ollama/llama3.2"
            assert notices[0]["fallback_model"] == "gemini/gemini-3-flash-preview"

            action = await svc.analyze_screen_for_next_action(image_base64="AAAA", user_goal="click save")
            assert action["action_type"] == "left_click"
            assert action["x_norm"] == 400
    finally:
        reset_fallback_callback(token)


@pytest.mark.asyncio
async def test_fast_stt_and_local_first_tts_dynamic_chains_and_notices(isolated_env_and_router):
    _, router_svc, _ = isolated_env_and_router

    # 1. STT: faster_whisper fails -> groq_whisper -> deepgram
    router_svc.update_config({
        "stt": [
            {
                "id": "stt-local",
                "provider": "faster_whisper",
                "model": "small",
                "label": "Faster-Whisper",
                "enabled": True,
                "is_local": True,
                "timeout_seconds": 5.0,
            },
            {
                "id": "stt-dg",
                "provider": "deepgram",
                "model": "nova-3",
                "label": "Deepgram",
                "enabled": True,
                "is_local": False,
                "timeout_seconds": 5.0,
                "api_key_env": "DEEPGRAM_API_KEY",
            },
        ],
        "tts": [
            {
                "id": "tts-kokoro",
                "provider": "kokoro",
                "model": "kokoro-82m",
                "label": "Kokoro",
                "enabled": True,
                "is_local": True,
                "timeout_seconds": 5.0,
            },
            {
                "id": "tts-edge",
                "provider": "edge_tts",
                "model": "en-US-JennyNeural",
                "label": "Edge-TTS",
                "enabled": True,
                "is_local": False,
                "timeout_seconds": 5.0,
            },
        ],
    })
    os.environ["DEEPGRAM_API_KEY"] = "example_dg_key_12345"

    stt = FastHybridSTTProvider()
    stt.local_provider.transcribe = AsyncMock(side_effect=RuntimeError("whisper crashed"))
    mock_dg = MagicMock()
    mock_dg.transcribe = AsyncMock(return_value={"transcript": "open terminal", "confidence": 0.99})

    kokoro_mock = MagicMock()
    kokoro_mock.generate_speech = AsyncMock(side_effect=RuntimeError("kokoro error"))
    edge_mock = MagicMock()
    edge_mock.generate_speech = AsyncMock(return_value=b"EDGE_MP3_BYTES")
    tts = LocalFirstTTSProvider(local_provider=kokoro_mock, fallback_provider=edge_mock)

    notices: list[dict] = []

    async def capture(p: dict) -> None:
        notices.append(p)

    token = set_fallback_callback(capture)
    try:
        with patch("app.providers.speech.fast_stt_provider.get_model_router_service", return_value=router_svc), \
             patch("app.providers.speech.fast_stt_provider.DeepgramSTTProvider", return_value=mock_dg), \
             patch("app.providers.speech.local_first_tts.get_model_router_service", return_value=router_svc):
            stt_res = await stt.transcribe(b"RIFF_AUDIO", filename="turn.wav")
            assert stt_res["transcript"] == "open terminal"

            tts_bytes = await tts.generate_speech("Hello operator", "en")
            assert tts_bytes == b"EDGE_MP3_BYTES"

            assert len(notices) == 2
            assert notices[0]["kind"] == "stt"
            assert notices[0]["local_model"] == "faster_whisper/small"
            assert notices[0]["fallback_model"] == "deepgram/nova-3"

            assert notices[1]["kind"] == "tts"
            assert notices[1]["local_model"] == "kokoro/kokoro-82m"
            assert notices[1]["fallback_model"] == "edge_tts/en-US-JennyNeural"
            assert notices[1]["is_paid"] is False

            # Reorder TTS dynamically -> edge_tts first, kokoro skipped on success
            router_svc.update_config({
                "tts": [
                    {
                        "id": "tts-edge",
                        "provider": "edge_tts",
                        "model": "en-US-JennyNeural",
                        "label": "Edge-TTS",
                        "enabled": True,
                        "is_local": False,
                        "timeout_seconds": 5.0,
                    },
                    {
                        "id": "tts-kokoro",
                        "provider": "kokoro",
                        "model": "kokoro-82m",
                        "label": "Kokoro",
                        "enabled": True,
                        "is_local": True,
                        "timeout_seconds": 5.0,
                    },
                ]
            })
            kokoro_mock.generate_speech.reset_mock()
            tts_bytes_2 = await tts.generate_speech("Hello again", "en")
            assert tts_bytes_2 == b"EDGE_MP3_BYTES"
            assert kokoro_mock.generate_speech.call_count == 0
    finally:
        reset_fallback_callback(token)


@pytest.mark.asyncio
async def test_desktop_ui_payload_compatibility(admin_app):
    """Verify UI-shaped payloads (entries, pipelines, local/priority, optional pipeline on test) work seamlessly."""
    async with AsyncClient(transport=ASGITransport(app=admin_app), base_url="http://127.0.0.1:8000") as ac:
        env_res = await ac.get("/api/v1/admin/env")
        assert env_res.status_code == 200
        env_data = env_res.json()
        assert isinstance(env_data["entries"], list) and len(env_data["entries"]) > 0
        assert any(e["category"] == "Ollama" for e in env_data["entries"])

        # Masked placeholder from UI preserves existing secret
        put_env = await ac.put(
            "/api/v1/admin/env",
            json={"updates": {"GROQ_API_KEY": "•••••••• (configured)"}},
        )
        assert put_env.status_code == 200
        assert settings.GROQ_API_KEY == "example_groq_secret_12345678"

        # UI saveModelsConfig sends { pipelines: { ... } } with priority + local and no label
        put_models = await ac.put(
            "/api/v1/admin/models/config",
            json={
                "pipelines": {
                    "chat": [
                        {
                            "provider": "ollama",
                            "model": "llama3.2",
                            "enabled": True,
                            "priority": 1,
                            "local": True,
                            "timeout_seconds": 25,
                        }
                    ]
                }
            },
        )
        assert put_models.status_code == 200, put_models.text
        m_body = put_models.json()
        assert m_body["pipelines"]["chat"][0]["priority"] == 1
        assert m_body["pipelines"]["chat"][0]["local"] is True

        # UI testModelLatency may omit pipeline and pass timeout_seconds
        probe_res = await ac.post(
            "/api/v1/admin/models/test",
            json={"provider": "dummy", "model": "dummy", "timeout_seconds": 5},
        )
        assert probe_res.status_code == 200
        assert probe_res.json()["ok"] is True

