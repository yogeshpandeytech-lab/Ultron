"""Tests for compound FastIntentRouter plans, site/YouTube fast-paths, and ui.guide pointer mode."""

from __future__ import annotations

from typing import Any

import pytest

from app.nexus.application.fast_router import FastIntentRouter
from app.nexus.application.orchestrator import NexusOrchestrator
from app.nexus.application.planner import NexusPlanner
from app.nexus.application.policy import NexusPolicyService
from app.nexus.application.registry import build_default_registry
from app.nexus.application.ui_grounding import UiElement, find_element_by_query
from app.nexus.infrastructure.workflow_memory_store import WorkflowMemoryStore


def test_fast_router_urls_youtube_and_aliases() -> None:
    router = FastIntentRouter()

    yt_site = router.match("open youtube")
    assert yt_site is not None
    assert yt_site.action == "browser.open_url"
    assert yt_site.parameters["url"] == "https://www.youtube.com"

    yt_play = router.match("play lofi beats on youtube")
    assert yt_play is not None
    assert yt_play.action == "browser.open_url"
    assert "youtube.com/results?search_query=lofi+beats" in yt_play.parameters["url"]

    direct_url = router.match("open https://example.com/docs")
    assert direct_url is not None
    assert direct_url.action == "browser.open_url"
    assert direct_url.parameters["url"] == "https://example.com/docs"

    alias = router.match("open browser")
    assert alias is not None
    assert alias.action == "app.open"
    assert alias.parameters["app_name"] == "msedge"

    search = router.match("web search python 3.12 features")
    assert search is not None
    assert search.action == "web.search"
    assert search.parameters["query"] == "python 3.12 features"


def test_fast_router_compound_plan_and_complex_rejection() -> None:
    router = FastIntentRouter()

    plan = router.match_plan("mute volume and open youtube and open notepad")
    assert plan is not None
    assert [m.action for m in plan] == ["system.volume", "browser.open_url", "app.open"]
    assert plan[2].parameters["app_name"] == "notepad"

    # Negative: ambiguous or explanatory clause must fall back to LLM planner (None)
    assert router.match_plan("explain how quantum computing works and open notepad") is None
    assert router.match_plan("if it is raining then open browser") is None


def test_fast_router_guide_and_find_element_by_query() -> None:
    router = FastIntentRouter()
    guide = router.match("where is the Dark Mode toggle?")
    assert guide is not None
    assert guide.action == "ui.guide"
    assert guide.parameters["target"].lower() == "dark mode"

    guide2 = router.match("highlight Save Changes")
    assert guide2 is not None
    assert guide2.action == "ui.guide"

    elements = [
        UiElement(id=1, name="File", type="MenuItem", x=10, y=10, w=40, h=20, enabled=True),
        UiElement(id=2, name="Dark Mode", type="Button", x=300, y=220, w=120, h=36, enabled=True),
        UiElement(id=3, name="Save Changes", type="Button", x=500, y=600, w=140, h=40, enabled=True),
    ]
    matched = find_element_by_query(elements, "dark mode button")
    assert matched is not None
    assert matched.id == 2
    assert (matched.cx, matched.cy) == (360, 238)


class _SpyTransport:
    def __init__(self, screen_payload: dict[str, Any] | None = None) -> None:
        self.events: list[dict[str, Any]] = []
        self.commands_sent: list[tuple[str, dict[str, Any]]] = []
        self._screen = screen_payload or {}

    async def send_to_user(self, user_id: str, payload: dict[str, Any]) -> None:
        self.events.append(payload)

    async def dispatch_command(self, user_id: str, action: str, parameters: dict[str, Any], requires_screenshot: bool = False) -> dict[str, Any]:
        self.commands_sent.append((action, parameters))
        return {"status": "ok", "action": action}

    async def request_screen(self, user_id: str, task_id: str, timeout: float = 12.0) -> dict[str, Any]:
        return self._screen


class _FailIfCalledPlanner(NexusPlanner):
    def __init__(self, registry) -> None:
        async def _never(*_a: Any, **_kw: Any) -> str:
            raise AssertionError("LLM planner must not be called for deterministic fast plans!")

        super().__init__(_never, registry)


class _FakeRepo:
    async def save_plan(self, *_a: Any, **_kw: Any) -> None:
        return None


@pytest.mark.asyncio
async def test_orchestrator_executes_compound_fast_plan_with_zero_llm_calls(tmp_path) -> None:
    transport = _SpyTransport()
    reg = build_default_registry()
    orch = NexusOrchestrator(
        planner=_FailIfCalledPlanner(reg),
        policy=NexusPolicyService(reg),
        transport=transport,  # type: ignore[arg-type]
        repository=_FakeRepo(),
        workflow_memory=WorkflowMemoryStore(str(tmp_path / "wf.json")),
    )

    # Confirm deterministic matching path compiles all segments without touching LLM
    plan_res = await orch.plan_and_execute_task(
        user_id="2",
        query="open chat tab and navigate to settings",
    )
    assert plan_res["type"] in {"nexus.task.completed", "nexus.task.done"}
    nav_events = [e for e in transport.events if e.get("type") == "nexus.ui.navigate"]
    assert len(nav_events) == 2
    assert nav_events[0]["route"] == "/chat"
    assert nav_events[1]["route"] == "/settings"


@pytest.mark.asyncio
async def test_orchestrator_ui_guide_highlights_element_without_clicking(tmp_path) -> None:
    screen_payload = {
        "image_base64": "ZmFrZQ==",
        "physical_width": 1000,
        "physical_height": 1000,
        "foreground": "ULTRON Settings",
        "process_name": "ultron.exe",
        "blocked": None,
        "ui_elements": [
            {"id": 1, "name": "Apply Settings", "type": "Button", "x": 400, "y": 500, "w": 200, "h": 100, "enabled": True}
        ],
    }
    transport = _SpyTransport(screen_payload=screen_payload)
    reg = build_default_registry()
    orch = NexusOrchestrator(
        planner=_FailIfCalledPlanner(reg),
        policy=NexusPolicyService(reg),
        transport=transport,  # type: ignore[arg-type]
        repository=_FakeRepo(),
        workflow_memory=WorkflowMemoryStore(str(tmp_path / "wf_guide.json")),
    )

    res = await orch.plan_and_execute_task(user_id="2", query="highlight Apply Settings")
    assert res["type"] in {"nexus.task.completed", "nexus.task.done"}
    # Zero OS click commands dispatched!
    assert transport.commands_sent == []
    progress_with_box = [e for e in transport.events if e.get("type") == "task.progress" and e.get("som_boxes")]
    assert len(progress_with_box) == 1
    evt = progress_with_box[0]
    assert evt["target_coords"] == {"x_norm": 500, "y_norm": 550}
    assert evt["som_boxes"][0]["label"] == "GUIDE: Apply Settings"


@pytest.mark.asyncio
async def test_qdrant_repo_neighbor_chunks_delegates_cleanly() -> None:
    from app.repository.qdrant_repository import QdrantRepository

    repo = QdrantRepository.__new__(QdrantRepository)
    called_with: list[list[tuple[str, int]]] = []

    async def _fake_pairs(pairs: list[tuple[str, int]]) -> list[str]:
        called_with.append(pairs)
        return ["ok"]

    repo.get_chunks_by_doc_serial_pairs = _fake_pairs  # type: ignore[method-assign]
    out = await repo.get_neighbor_chunks_by_serial_no(doc_id="doc-42", serial_no=5, window=1)
    assert out == ["ok"]
    assert called_with == [[("doc-42", 4), ("doc-42", 6)]]
    assert await repo.get_neighbor_chunks_by_serial_no(doc_id="", serial_no=5) == []


@pytest.mark.asyncio
async def test_websocket_manager_routes_commands_to_single_desktop_client() -> None:
    from app.communication.websocket_manager import Connection, WebSocketManager

    class _FakeSocket:
        def __init__(self) -> None:
            self.sent: list[dict[str, Any]] = []

        async def send_json(self, msg: dict[str, Any]) -> None:
            self.sent.append(msg)

    mgr = WebSocketManager()
    browser_sock = _FakeSocket()
    desktop_sock1 = _FakeSocket()
    desktop_sock2 = _FakeSocket()

    mgr._connections["c1"] = Connection(socket=browser_sock, connection_id="c1", user_id="2", channel="nexus", platform="browser")  # type: ignore[arg-type]
    mgr._connections["c2"] = Connection(socket=desktop_sock1, connection_id="c2", user_id="2", channel="nexus", platform="desktop")  # type: ignore[arg-type]
    mgr._connections["c3"] = Connection(socket=desktop_sock2, connection_id="c3", user_id="2", channel="nexus", platform="desktop")  # type: ignore[arg-type]

    sent = await mgr.send_to_primary_client("2", {"type": "nexus.command.requested", "command_id": "cmd-1"}, prefer_platform="desktop")
    assert sent is True
    # Only the newest desktop connection receives it — ZERO browser hijacks or 3x opens!
    assert len(browser_sock.sent) == 0
    assert len(desktop_sock1.sent) == 0
    assert len(desktop_sock2.sent) == 1


@pytest.mark.asyncio
async def test_llm_adapter_uses_planner_pipeline_and_cleans_fallback_reason() -> None:
    from app.core.fallback_notifier import _clean_fallback_reason
    from app.nexus.application.llm_adapter import NexusLLMAdapter

    seen_pipelines: list[str | None] = []

    class _ModernProvider:
        async def chat(self, *, pipeline: str = "chat", **_kw: Any) -> str:
            seen_pipelines.append(pipeline)
            return "ok"

    class _LegacyProvider:
        async def chat(self, messages: list[dict[str, str]], max_tokens: int = 512) -> str:
            return f"legacy:{len(messages)}:{max_tokens}"

    modern = NexusLLMAdapter(provider=_ModernProvider())
    assert await modern.generate("sys", "usr") == "ok"
    assert seen_pipelines == ["planner"]

    legacy = NexusLLMAdapter(provider=_LegacyProvider())
    assert await legacy.generate("sys", "usr") == "legacy:2:1024"

    raw_413 = 'PROVIDER_ERROR: Groq 413: {"error":{"message":"Request too large for model openai/gpt-oss-120b on tokens per minute"}}'
    assert _clean_fallback_reason(raw_413) == "prompt exceeded model token limit"
    assert _clean_fallback_reason("All connection attempts failed (HTTP 502)") == "local server offline"


