"""Sprint 3 tests: Set-of-Mark (SoM) Visual Tagging (ULT-107) and
DOM/AX-Tree Browser Agent + Scoped Vault Secrets (ULT-108).
"""
from __future__ import annotations

import base64
import io
import logging
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from PIL import Image

from app.nexus.application.browser_agent import (
    BrowserAgent,
    REDACTED_TOKEN,
    redact_secrets,
    resolve_scoped_secret,
)
from app.nexus.application.orchestrator import NexusOrchestrator
from app.nexus.application.planner import NexusPlanner
from app.nexus.application.policy import NexusPolicyService
from app.nexus.application.registry import build_default_registry
from app.nexus.application.som_annotator import (
    annotate_screenshot_som,
    remove_overlapping_boxes,
)
from app.nexus.domain.actions import NexusAction
from app.nexus.domain.segmented_plan import SegmentedTaskPlan
from app.nexus.infrastructure.transport import MockNexusTransport


def _make_blank_png(width: int = 800, height: int = 600, color: tuple[int, int, int] = (240, 240, 240)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buf, format="PNG")
    return buf.getvalue()


# =============================================================================
# ULT-107: Set-of-Mark (SoM) Visual Tagging
# =============================================================================


def test_remove_overlapping_boxes_prefers_smaller_interactive_controls():
    boxes = [
        # Large generic container overlapping almost identically with the button
        {"id": 1, "name": "Container", "type": "Pane", "x": 100, "y": 100, "w": 110, "h": 44},
        # Smaller specific interactive button (IoU > 0.7 with Container)
        {"id": 2, "name": "Submit", "type": "Button", "x": 102, "y": 102, "w": 100, "h": 40},
        # Distinct non-overlapping edit box
        {"id": 3, "name": "Search", "type": "Edit", "x": 300, "y": 100, "w": 200, "h": 36},
    ]

    filtered = remove_overlapping_boxes(boxes, iou_threshold=0.7)
    names = [b["name"] for b in filtered]
    assert "Submit" in names
    assert "Search" in names
    assert "Container" not in names
    assert len(filtered) == 2


def test_annotate_screenshot_som_draws_boxes_and_returns_coordinates():
    raw_png = _make_blank_png(800, 600)
    elements = [
        {"id": 10, "name": "Save", "type": "Button", "x": 50, "y": 80, "w": 120, "h": 40},
        {"id": 11, "name": "Cancel", "type": "Button", "x": 200, "y": 80, "w": 120, "h": 40},
    ]

    annotated_png, som_boxes = annotate_screenshot_som(raw_png, elements)

    assert annotated_png != raw_png
    annotated_img = Image.open(io.BytesIO(annotated_png))
    assert annotated_img.size == (800, 600)

    assert len(som_boxes) == 2
    assert som_boxes[0] == {
        "id": 0,
        "label": "Save",
        "control_type": "Button",
        "bbox": [50, 80, 120, 40],
        "bbox_norm1000": [62, 133, 212, 200],
        "center": [110, 100],
    }
    assert som_boxes[1] == {
        "id": 1,
        "label": "Cancel",
        "control_type": "Button",
        "bbox": [200, 80, 120, 40],
        "bbox_norm1000": [250, 133, 400, 200],
        "center": [260, 100],
    }

    # Verify pixels were actually drawn around the [0] box border
    pixel = annotated_img.getpixel((50, 80))
    assert pixel != (240, 240, 240)


@pytest.mark.asyncio
async def test_sensitive_window_shield_zero_vision_calls_even_with_som_enabled():
    mock_transport = AsyncMock()
    mock_policy = MagicMock()
    mock_planner = MagicMock()
    mock_repo = AsyncMock()
    mock_vision_analyze = AsyncMock()

    raw_png = _make_blank_png(640, 480)
    mock_transport.request_screen.return_value = {
        "blocked": "sensitive_window",
        "foreground": "1Password - Vault",
        "process_name": "1password",
        "image_base64": base64.b64encode(raw_png).decode("ascii"),
        "ui_elements": [
            {"id": 1, "name": "Master Password", "type": "Edit", "x": 100, "y": 100, "w": 200, "h": 30},
        ],
        "physical_width": 640,
        "physical_height": 480,
    }

    orchestrator = NexusOrchestrator(
        planner=mock_planner,
        policy=mock_policy,
        repository=mock_repo,
        transport=mock_transport,
        vision_analyze=mock_vision_analyze,
    )

    plan = SegmentedTaskPlan(
        user_id="42",
        goal="Check vault",
        summary="Sensitive shield test",
        segments=[],
        status="in_progress",
        created_at=time.time(),
    )

    with patch("app.providers.llm.gemini_query_provider.GeminiQueryProvider") as mock_gemini_cls, \
         patch("app.providers.llm.groq_query_provider.GroqQueryProvider") as mock_groq_cls:
        mock_gemini = MagicMock()
        mock_gemini.generate_vision = AsyncMock()
        mock_gemini_cls.return_value = mock_gemini
        mock_groq = MagicMock()
        mock_groq_cls.return_value = mock_groq

        result = await orchestrator._execute_closed_loop_gui_agent(plan=plan)

        assert result.get("type") == "nexus.task.clarification"
        assert plan.status == "waiting_clarification"
        assert mock_vision_analyze.call_count == 0
        assert mock_gemini.generate_vision.call_count == 0
        assert mock_groq.client.chat.completions.create.call_count == 0


@pytest.mark.asyncio
async def test_orchestrator_emits_som_boxes_in_nexus_execution_step():
    raw_png = _make_blank_png(800, 600)
    raw_b64 = base64.b64encode(raw_png).decode("ascii")

    class SomTransport(MockNexusTransport):
        def __init__(self):
            super().__init__()
            self.events = []

        async def send_to_user(self, user_id, payload):
            self.events.append(payload)

        async def request_screen(self, user_id, task_id=None, timeout=12.0):
            return {
                "image_base64": raw_b64,
                "physical_width": 800,
                "physical_height": 600,
                "ui_elements": [
                    {"id": 5, "name": "Submit", "type": "Button", "x": 100, "y": 100, "w": 100, "h": 40},
                ],
                "foreground": "App Window",
            }

    seen_images = []

    async def vision(**kwargs):
        seen_images.append(kwargs["image_base64"])
        return {"goal_achieved": True, "action_type": "done", "thought": "Done"}

    class Repo:
        async def save_command(self, *a, **kw): pass
        async def get_command(self, *a, **kw): return None

    registry = build_default_registry()
    transport = SomTransport()
    orch = NexusOrchestrator(
        planner=NexusPlanner(llm_generate=None, registry=registry),
        policy=NexusPolicyService(registry=registry),
        repository=Repo(),
        transport=transport,
        vision_analyze=vision,
    )
    plan = SegmentedTaskPlan(user_id="7", goal="Click Submit", gui_goal="Click Submit", execution_mode="gui", created_at=0.0)
    res = await orch._execute_closed_loop_gui_agent(plan)

    assert res["type"] == "nexus.task.completed"
    # Vision received the SoM-annotated image (different from raw)
    assert seen_images[0] != raw_b64
    exec_steps = [e for e in transport.events if e.get("type") == "nexus.execution.step" and "som_boxes" in e]
    assert len(exec_steps) >= 1
    assert exec_steps[0]["som_boxes"][0]["label"] == "Submit"
    assert exec_steps[0]["som_boxes"][0]["center"] == [150, 120]


# =============================================================================
# ULT-108: BrowserAgent + Domain-Scoped Secret Injection
# =============================================================================


class _FakeLocator:
    def __init__(self, sink: list[tuple[str, str]], label: str) -> None:
        self._sink = sink
        self._label = label
        self.first = self

    async def click(self) -> None:
        self._sink.append(("click", self._label))

    async def fill(self, text: str) -> None:
        self._sink.append(("fill", f"{self._label}:{text}"))


class _FakeKeyboard:
    def __init__(self, sink: list[tuple[str, str]]) -> None:
        self._sink = sink

    async def type(self, text: str) -> None:
        self._sink.append(("type", text))

    async def press(self, key: str) -> None:
        self._sink.append(("press", key))


class _FakeAccessibility:
    async def snapshot(self, interesting_only: bool = True) -> dict:
        return {
            "role": "RootWebArea",
            "name": "Demo Login",
            "children": [
                {"role": "textbox", "name": "API Token", "value": ""},
                {"role": "button", "name": "Sign In"},
            ],
        }


class _FakePage:
    def __init__(self, url: str = "https://app.example.com/login") -> None:
        self.url = url
        self.events: list[tuple[str, str]] = []
        self.accessibility = _FakeAccessibility()
        self.keyboard = _FakeKeyboard(self.events)

    async def goto(self, url: str, wait_until: str = "domcontentloaded", timeout: int = 15000) -> None:
        self.url = url

    async def title(self) -> str:
        return "Demo Login"

    def get_by_role(self, role: str, name: str | None = None) -> _FakeLocator:
        return _FakeLocator(self.events, f"{role}:{name or ''}")

    async def evaluate(self, script: str, arg=None):
        return {"idle": True, "timedOut": False}


@pytest.mark.asyncio
async def test_browser_agent_ax_snapshot_click_type_and_wait_idle():
    page = _FakePage("https://app.example.com/login")
    agent = BrowserAgent(page=page)

    nav = await agent.navigate("https://app.example.com/login")
    assert nav["ok"] is True

    snap = await agent.ax_snapshot()
    assert snap["ok"] is True
    assert snap["node_count"] == 2
    assert snap["nodes"][0]["role"] == "textbox"
    assert snap["nodes"][1]["role"] == "button"

    click_res = await agent.click_node(1)
    assert click_res["ok"] is True
    assert ("click", "button:Sign In") in page.events

    idle_res = await agent.wait_idle()
    assert idle_res["ok"] is True
    assert idle_res["idle"] is True


@pytest.mark.asyncio
async def test_domain_scoped_secret_allowlist_blocks_wrong_domain_and_redacts(caplog):
    vault = {
        "demo": {
            "value": "super-secret-token-98765",
            "allowed_domains": ["app.example.com", "*.trusted.org"],
        }
    }

    # Wrong domain must raise PermissionError
    with pytest.raises(PermissionError, match="not in allowlist"):
        resolve_scoped_secret("<secret:demo>", "https://evil.attacker.com/login", vault)

    # Matching domain succeeds
    assert resolve_scoped_secret("<secret:demo>", "https://app.example.com/auth", vault) == "super-secret-token-98765"
    assert resolve_scoped_secret("<secret:demo>", "https://sub.trusted.org/auth", vault) == "super-secret-token-98765"

    # BrowserAgent.type_node enforces allowlist & redacts returned text and logs
    bad_page = _FakePage("https://evil.attacker.com/login")
    bad_agent = BrowserAgent(page=bad_page, vault_lookup=vault)
    await bad_agent.ax_snapshot()
    with pytest.raises(PermissionError):
        await bad_agent.type_node(0, "<secret:demo>")
    assert bad_page.events == []

    good_page = _FakePage("https://app.example.com/login")
    good_agent = BrowserAgent(page=good_page, vault_lookup=vault)
    await good_agent.ax_snapshot()

    with caplog.at_level(logging.INFO):
        res = await good_agent.type_node(0, "Bearer <secret:demo>", press_enter=True)

    assert res["ok"] is True
    assert res["secrets_injected"] == 1
    assert "super-secret-token-98765" not in str(res)
    assert REDACTED_TOKEN in res["typed"]
    assert ("fill", "textbox:API Token:Bearer super-secret-token-98765") in good_page.events
    assert ("press", "Enter") in good_page.events
    assert "super-secret-token-98765" not in caplog.text
    assert redact_secrets("leaked super-secret-token-98765 here", ["super-secret-token-98765"]) == f"leaked {REDACTED_TOKEN} here"


@pytest.mark.asyncio
async def test_browser_agent_graceful_fallback_when_playwright_missing():
    agent = BrowserAgent(page=None)
    with patch.dict("sys.modules", {"playwright": None, "playwright.async_api": None}):
        res = await agent.ax_snapshot()
    assert res["ok"] is False
    assert res["available"] is False
    assert res["fallback_recommended"] == "win32_uia"


def test_browser_tools_registered_in_registry_and_policy(monkeypatch):
    registry = build_default_registry()
    policy = NexusPolicyService(registry=registry)

    for tool_name in (
        "browser.navigate",
        "browser.ax_snapshot",
        "browser.click_node",
        "browser.type_node",
        "browser.wait_idle",
    ):
        assert registry.exists(tool_name)
        assert registry.get_handler(tool_name) is not None

    act = policy.validate(NexusAction(action="browser.type_node", parameters={"node_id": 0, "text": "<secret:demo>"}))
    assert act.action == "browser.type_node"

    # The managed browser is offered to the model only when Playwright is installed.
    from app.nexus.application import registry as registry_module

    monkeypatch.setattr(registry_module.importlib.util, "find_spec", lambda name: object())
    strategy = registry.build_strategy_prompt(include_mcp=False)
    assert "browser.navigate" in strategy
    assert "prefer browser.*" in strategy.lower()

    monkeypatch.setattr(registry_module.importlib.util, "find_spec", lambda name: None)
    strategy = registry.build_strategy_prompt(include_mcp=False)
    assert "browser.navigate" not in strategy
    assert "ui.step" in strategy
