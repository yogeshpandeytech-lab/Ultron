"""Keys added from the UI land in .env, and custom ones can be removed again (create/read/update/delete)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.config import settings
from app.services.env_manager import EnvManager


def _manager(tmp_path: Path) -> tuple[EnvManager, Path]:
    env_path = tmp_path / ".env"
    env_path.write_text("# my settings\nGROQ_API_KEY=gsk_old\nMY_PLUGIN_KEY=abc123\n", encoding="utf-8")
    example = tmp_path / ".env.example"
    example.write_text("", encoding="utf-8")
    return EnvManager(env_path=env_path, env_example_path=example, settings_obj=settings), env_path


def test_add_update_and_delete_a_custom_key(tmp_path: Path) -> None:
    mgr, env_path = _manager(tmp_path)
    mgr.update_env(custom_vars={"NEW_TOOL_API_KEY": "tok_1"}, reload_models=False)
    assert "NEW_TOOL_API_KEY=tok_1" in env_path.read_text(encoding="utf-8")

    mgr.update_env(custom_vars={"NEW_TOOL_API_KEY": "tok_2"}, reload_models=False)
    text = env_path.read_text(encoding="utf-8")
    assert "NEW_TOOL_API_KEY=tok_2" in text and "tok_1" not in text

    res = mgr.update_env(delete_keys=["NEW_TOOL_API_KEY", "MY_PLUGIN_KEY"], reload_models=False)
    text = env_path.read_text(encoding="utf-8")
    assert "NEW_TOOL_API_KEY" not in text and "MY_PLUGIN_KEY" not in text
    assert "# my settings" in text and "GROQ_API_KEY=gsk_old" in text
    assert "NEW_TOOL_API_KEY" not in os.environ
    assert set(res["deleted_keys"]) == {"NEW_TOOL_API_KEY", "MY_PLUGIN_KEY"}
    assert (tmp_path / ".env.bak").exists()


def test_built_in_settings_cannot_be_deleted(tmp_path: Path) -> None:
    mgr, env_path = _manager(tmp_path)
    with pytest.raises(ValueError, match="built-in"):
        mgr.update_env(delete_keys=["GROQ_API_KEY"], reload_models=False)
    assert "GROQ_API_KEY=gsk_old" in env_path.read_text(encoding="utf-8")
