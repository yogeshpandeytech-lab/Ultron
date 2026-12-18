"""Per-minute rate limits: wait and retry the same model instead of falling to slow local models."""
import asyncio

import pytest

from app.core.exceptions import ProviderError
from app.providers.llm import orchestrator as orch
from app.providers.llm.base import LLMReply
from app.services.model_router_service import ModelChainEntry

MINUTE_ERR = (
    "Groq 429: Rate limit reached for model `qwen/qwen3.8-27b` on input tokens per minute (ITPM): "
    "Limit 7000, Used 4853 (ITPM) try again in 2s"
)
DAILY_ERR = "Groq 429: Rate limit reached on requests per day (RPD): Limit 100, Used 100 (RPD)"


def test_per_minute_wait_parses_time_and_ignores_daily_limits():
    assert orch._per_minute_wait(ProviderError(MINUTE_ERR)) == pytest.approx(3.0)
    assert orch._per_minute_wait(ProviderError("tokens per minute (TPM) try again in 1m5.5s")) == orch._MAX_MINUTE_WAIT
    assert orch._per_minute_wait(ProviderError("tokens per minute (TPM)")) == 31.0
    assert orch._per_minute_wait(ProviderError(DAILY_ERR)) is None
    assert orch._per_minute_wait(ProviderError("Groq 500: boom")) is None


def _entry(eid, provider, model, local=False):
    return ModelChainEntry(id=eid, provider=provider, model=model, label=model, enabled=True, is_local=local, timeout_seconds=30)


class _Provider:
    def __init__(self, name, script):
        self.name = name
        self.script = script

    async def chat(self, **_):
        CALLS.append(self.name)
        outcome = self.script.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return LLMReply(text=outcome, tokens_in=1, tokens_out=1, model=self.name)


CALLS: list[str] = []


def test_minute_limited_model_is_retried_before_local_model(monkeypatch):
    CALLS.clear()
    orch._QUOTA_COOLDOWN.clear()
    entries = [_entry("q", "groq", "qwen"), _entry("o", "ollama", "llama3.2", local=True)]
    providers = {
        "qwen": _Provider("qwen", [ProviderError(MINUTE_ERR), '{"ok": true}']),
        "llama3.2": _Provider("llama3.2", ["local answer"]),
    }
    o = orch.LLMOrchestrator()
    monkeypatch.setattr(o, "_resolve_chat_entries", lambda pipeline: (entries, False))
    monkeypatch.setattr(orch.LLMFactory, "create_provider", staticmethod(lambda name, model=None, **kw: providers[model]))
    slept: list[float] = []

    async def fake_sleep(sec):
        slept.append(sec)

    monkeypatch.setattr(orch.asyncio, "sleep", fake_sleep)
    reply = asyncio.run(o.chat(pipeline="planner", messages=[]))
    assert reply.text == '{"ok": true}'
    assert CALLS == ["qwen", "qwen"]
    assert slept and slept[0] <= 3.0
    assert "groq/qwen" not in orch._QUOTA_COOLDOWN


def test_minute_limited_model_retried_only_once(monkeypatch):
    CALLS.clear()
    orch._QUOTA_COOLDOWN.clear()
    entries = [_entry("q", "groq", "qwen"), _entry("o", "ollama", "llama3.2", local=True)]
    providers = {
        "qwen": _Provider("qwen", [ProviderError(MINUTE_ERR), ProviderError(MINUTE_ERR)]),
        "llama3.2": _Provider("llama3.2", ["local answer"]),
    }
    o = orch.LLMOrchestrator()
    monkeypatch.setattr(o, "_resolve_chat_entries", lambda pipeline: (entries, False))
    monkeypatch.setattr(orch.LLMFactory, "create_provider", staticmethod(lambda name, model=None, **kw: providers[model]))

    async def fake_sleep(sec):
        return None

    monkeypatch.setattr(orch.asyncio, "sleep", fake_sleep)
    reply = asyncio.run(o.chat(pipeline="planner", messages=[]))
    assert reply.text == "local answer"
    assert CALLS == ["qwen", "qwen", "llama3.2"]


def test_mcp_tools_are_listed_compactly():
    from app.nexus.application.registry import build_default_registry

    reg = build_default_registry()

    class _Mgr:
        def list_tools(self, enabled_only=True):
            return [
                {"wire_name": f"mcp__gh__tool{i}", "server_id": "gh", "name": f"tool{i}",
                 "description": "x" * 300, "input_schema": {"type": "object", "properties": {"q": {}}}}
                for i in range(30)
            ]

    reg.sync_mcp_tools(_Mgr())
    prompt = reg.build_strategy_prompt(include_mcp=False)
    assert "mcp__gh__tool0(q)" in prompt
    assert "x" * 50 not in prompt
    assert "+5 more" in prompt
