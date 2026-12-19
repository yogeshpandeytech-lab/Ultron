"""A plugin's API key goes into .env; the plugin config keeps only a ${NAME} reference."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from app.services.mcp_manager import MCPManager, resolve_env_ref


def test_plugin_keys_move_to_dotenv_and_are_resolved_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    written: dict[str, str] = {}
    mgr = MCPManager(storage_path=tmp_path / "mcp.json", env_writer=written.update)
    mgr.save_servers([
        {
            "id": "brave",
            "name": "Brave",
            "transport": "stdio",
            "command": "npx",
            "env": {"BRAVE_API_KEY": "brv_secret_1", "LOG_LEVEL": "info"},
        },
        {
            "id": "gh",
            "name": "GitHub",
            "transport": "streamable_http",
            "url": "https://example.com/mcp",
            "headers": {"Authorization": "Bearer ghp_secret_2"},
        },
    ])

    assert written == {"BRAVE_API_KEY": "brv_secret_1", "MCP_GH_AUTHORIZATION": "Bearer ghp_secret_2"}
    stored = (tmp_path / "mcp.json").read_text(encoding="utf-8")
    assert "brv_secret_1" not in stored and "ghp_secret_2" not in stored
    servers = {s["id"]: s for s in json.loads(stored)["servers"]}
    assert servers["brave"]["env"] == {"BRAVE_API_KEY": "${BRAVE_API_KEY}", "LOG_LEVEL": "info"}
    assert servers["gh"]["headers"]["Authorization"] == "${MCP_GH_AUTHORIZATION}"

    monkeypatch.setenv("BRAVE_API_KEY", "brv_new")
    assert resolve_env_ref("${BRAVE_API_KEY}") == "brv_new"
    assert resolve_env_ref("plain") == "plain"


def test_test_managers_never_touch_the_real_dotenv(tmp_path: Path) -> None:
    mgr = MCPManager(storage_path=tmp_path / "mcp.json")
    mgr.save_servers([{"id": "x", "name": "X", "transport": "stdio", "command": "npx", "env": {"API_KEY": "k1"}}])
    assert "k1" in (tmp_path / "mcp.json").read_text(encoding="utf-8")
