"""Plugin sign-in tokens: kept encrypted (Windows DPAPI) and renewed before they run out."""

import asyncio
import json
import os
import time

import pytest

from app.services import mcp_oauth, secret_store
from app.services.mcp_manager import MCPServerConfig

pytestmark = pytest.mark.skipif(os.name != "nt", reason="DPAPI is Windows only")


def test_file_is_encrypted_and_reads_back(tmp_path, monkeypatch):
    path = tmp_path / "s.dpapi"
    monkeypatch.delenv("MCP_X_AUTHORIZATION", raising=False)
    secret_store.save({"MCP_X_AUTHORIZATION": "Bearer abc123secret"}, path=path)
    assert b"abc123secret" not in path.read_bytes()
    assert secret_store.read_all(path) == {"MCP_X_AUTHORIZATION": "Bearer abc123secret"}
    secret_store.save({}, remove=["MCP_X_AUTHORIZATION"], path=path)
    assert secret_store.read_all(path) == {} and "MCP_X_AUTHORIZATION" not in os.environ


def test_sign_in_is_renewed_when_it_runs_out(monkeypatch):
    cfg = MCPServerConfig(id="notion-mcp", transport="streamable_http", url="https://x/mcp",
                          headers={"Authorization": "${MCP_NOTION_MCP_AUTHORIZATION}"})
    record = {"refresh_token": "r1", "token_endpoint": "https://x/token", "client_id": "c", "client_secret": "",
              "expires_at": time.time() + 60}
    monkeypatch.setenv("MCP_NOTION_MCP_OAUTH", json.dumps(record))
    saved = {}
    monkeypatch.setattr("app.services.mcp_manager._write_plugin_secrets", lambda v: saved.update(v))

    class Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"access_token": "new-token", "refresh_token": "r2", "expires_in": 3600}

    class Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            pass

        async def post(self, url, data, headers):
            assert data["grant_type"] == "refresh_token" and data["refresh_token"] == "r1"
            return Resp()

    monkeypatch.setattr(mcp_oauth.httpx, "AsyncClient", Client)
    assert asyncio.run(mcp_oauth.refresh_sign_in_if_due(cfg)) is True
    assert saved["MCP_NOTION_MCP_AUTHORIZATION"] == "Bearer new-token"
    assert json.loads(saved["MCP_NOTION_MCP_OAUTH"])["refresh_token"] == "r2"


def test_fresh_sign_in_is_left_alone(monkeypatch):
    cfg = MCPServerConfig(id="notion-mcp", headers={"Authorization": "${MCP_NOTION_MCP_AUTHORIZATION}"})
    monkeypatch.setenv("MCP_NOTION_MCP_OAUTH", json.dumps({"refresh_token": "r", "token_endpoint": "t",
                                                            "client_id": "c", "expires_at": time.time() + 3600}))
    assert asyncio.run(mcp_oauth.refresh_sign_in_if_due(cfg)) is False


def test_old_dotenv_tokens_load_and_move_to_the_store(tmp_path, monkeypatch):
    """After a restart a plugin token written in .env by an older version must still be used,
    and it moves into the encrypted file and out of .env and .env.bak."""
    from app.services import env_manager, mcp_manager

    env = tmp_path / ".env"
    env.write_text("GROQ_MODEL=x\nMCP_NOTION_MCP_AUTHORIZATION=Bearer old-token\n", encoding="utf-8")
    (tmp_path / ".env.bak").write_text("MCP_NOTION_MCP_AUTHORIZATION=Bearer old-token\n", encoding="utf-8")
    store = tmp_path / "s.dpapi"
    monkeypatch.setattr(secret_store, "_STORE_PATH", store)
    monkeypatch.delenv("MCP_NOTION_MCP_AUTHORIZATION", raising=False)
    manager = env_manager.EnvManager(env_path=env)
    monkeypatch.setattr(env_manager, "get_env_manager", lambda: manager)
    cfg = MCPServerConfig(id="notion-mcp", headers={"Authorization": "${MCP_NOTION_MCP_AUTHORIZATION}"})

    mcp_manager._move_dotenv_secrets_to_store([cfg])

    assert mcp_manager.resolve_env_ref("${MCP_NOTION_MCP_AUTHORIZATION}") == "Bearer old-token"
    assert secret_store.read_all(store) == {"MCP_NOTION_MCP_AUTHORIZATION": "Bearer old-token"}
    assert "MCP_NOTION" not in env.read_text(encoding="utf-8") and "GROQ_MODEL=x" in env.read_text(encoding="utf-8")
    assert "old-token" not in (tmp_path / ".env.bak").read_text(encoding="utf-8")
