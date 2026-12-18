"""
Unit tests for Sprint 2 Backend & AI Orchestration:
- ULT-104: MCP Client & Server Manager + Admin MCP API
- ULT-105: FastIntentRouter, Voice/Chat Desktop_Task routing, Unified Capability Catalog
- ULT-106: Multi-step ReAct loop, Self-Reflection pivot, CodeAgent policy guard, Macro Recorder

Strictly hermetic: all filesystem writes target pytest tmp_path and external transports are mocked.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.middleware.jwt_handler import get_current_user
from app.main import create_app
from app.nexus.application.code_agent import CodeAgent
from app.nexus.application.fast_router import FastIntentRouter
from app.nexus.application.orchestrator import NexusOrchestrator
from app.nexus.application.planner import NexusPlanner
from app.nexus.application.policy import NexusPolicyService
from app.nexus.application.registry import build_default_registry
from app.nexus.infrastructure.workflow_memory_store import WorkflowMemoryStore
from app.services.mcp_manager import (
    MCPManager,
    MCPServerConfig,
    classify_mcp_tool_risk,
    get_mcp_manager,
    make_wire_name,
)
from app.services.routes.chat_service import ChatService


# =============================================================================
# ULT-104: MCP Client & Server Manager + Admin API
# =============================================================================


def test_mcp_wire_name_sanitization_collision_and_max_length():
    used: set[str] = set()
    w1 = make_wire_name("my.server", "list files!", used_names=used)
    assert w1 == "mcp__my_server__list_files"
    assert len(w1) <= 64
    used.add(w1)

    # Collision suffixing
    w2 = make_wire_name("my.server", "list files!", used_names=used)
    assert w2 != w1
    assert w2.startswith("mcp__my_server__list_files_")
    assert len(w2) <= 64

    # Long name truncation <= 64 chars
    long_w = make_wire_name("very_long_server_identifier_12345", "extremely_long_tool_name_that_exceeds_limit_64_chars", used_names=used)
    assert len(long_w) <= 64
    assert long_w.startswith("mcp__")


def test_mcp_risk_tier_classification():
    assert classify_mcp_tool_risk("get_issues") == ("low", False)
    assert classify_mcp_tool_risk("list_repos") == ("low", False)
    assert classify_mcp_tool_risk("search_code") == ("low", False)
    assert classify_mcp_tool_risk("read_file") == ("low", False)

    # Mutating tools -> high + confirmation
    assert classify_mcp_tool_risk("create_issue") == ("high", True)
    assert classify_mcp_tool_risk("delete_file") == ("high", True)
    assert classify_mcp_tool_risk("exec_sql") == ("high", True)

    # Server risk_override = medium -> medium + confirmation
    assert classify_mcp_tool_risk("create_issue", risk_override="medium") == ("medium", True)


@pytest.mark.asyncio
async def test_mcp_manager_crud_secret_masking_and_admin_endpoints(tmp_path: Path):
    storage = tmp_path / "mcp_servers.json"
    mgr = MCPManager(storage_path=storage)

    fake_tools = [
        {"name": "list_repos", "description": "List repositories", "inputSchema": {"type": "object", "properties": {}}},
        {"name": "create_issue", "description": "Create an issue", "inputSchema": {"type": "object", "properties": {"title": {"type": "string"}}}},
    ]

    app = create_app()
    app.dependency_overrides[get_mcp_manager] = lambda: mgr
    app.dependency_overrides[get_current_user] = lambda: {"user_id": "1", "role": "admin", "email": "admin@local"}

    with patch("app.services.mcp_manager.LightweightMCPClient.list_tools", new=AsyncMock(return_value=fake_tools)):
        # 1. Loopback PUT saves servers, connects, masks secrets on response
        async with AsyncClient(transport=ASGITransport(app=app, client=("127.0.0.1", 50000)), base_url="http://127.0.0.1:8000") as client:
            put_resp = await client.put(
                "/api/v1/admin/mcp/servers",
                json={
                    "servers": [
                        {
                            "id": "github",
                            "name": "GitHub MCP",
                            "transport": "streamable_http",
                            "enabled": True,
                            "url": "http://127.0.0.1:9001/mcp",
                            "env": {"GITHUB_TOKEN": "ghp_supersecret9876", "NODE_ENV": "production"},
                            "headers": {"Authorization": "Bearer topsecret1234"},
                        }
                    ]
                },
            )
            assert put_resp.status_code == 200
            body = put_resp.json()
            assert len(body["servers"]) == 1
            srv = body["servers"][0]
            assert srv["env"]["GITHUB_TOKEN"] == "****9876"
            assert srv["env"]["NODE_ENV"] == "production"
            assert srv["headers"]["Authorization"] == "****1234"
            assert body["statuses"]["github"]["connected"] is True
            assert len(body["tools"]) == 2

            # 2. Untouched masked secrets are preserved on subsequent PUT
            put_resp2 = await client.put(
                "/api/v1/admin/mcp/servers",
                json={
                    "servers": [
                        {
                            "id": "github",
                            "name": "GitHub MCP Updated",
                            "transport": "streamable_http",
                            "enabled": True,
                            "url": "http://127.0.0.1:9001/mcp",
                            "env": {"GITHUB_TOKEN": "****9876", "NODE_ENV": "production"},
                            "headers": {"Authorization": "****1234"},
                        }
                    ]
                },
            )
            assert put_resp2.status_code == 200
            assert mgr._servers["github"].env["GITHUB_TOKEN"] == "ghp_supersecret9876"
            assert mgr._servers["github"].headers["Authorization"] == "Bearer topsecret1234"

            # 3. Test endpoint
            test_resp = await client.post("/api/v1/admin/mcp/servers/github/test")
            assert test_resp.status_code == 200
            t_body = test_resp.json()
            assert t_body["ok"] is True
            assert t_body["server_id"] == "github"
            assert len(t_body["tools"]) == 2

            # 4. Toggle tool endpoint
            toggle_resp = await client.post("/api/v1/admin/mcp/servers/github/tools/create_issue/toggle")
            assert toggle_resp.status_code == 200
            assert toggle_resp.json()["enabled"] is False

        # 5. Non-loopback client host is strictly rejected (403)
        async with AsyncClient(transport=ASGITransport(app=app, client=("192.168.1.50", 50000)), base_url="http://127.0.0.1:8000") as remote_client:
            r_get = await remote_client.get("/api/v1/admin/mcp/servers")
            assert r_get.status_code == 403

        # 6. Non-admin user is strictly rejected (403)
        app.dependency_overrides[get_current_user] = lambda: {"user_id": "2", "role": "user", "email": "user@local"}
        async with AsyncClient(transport=ASGITransport(app=app, client=("127.0.0.1", 50000)), base_url="http://127.0.0.1:8000") as user_client:
            u_get = await user_client.get("/api/v1/admin/mcp/servers")
            assert u_get.status_code == 403


# =============================================================================
# ULT-105: FastIntentRouter, Voice/Chat Desktop_Task Routing, Capability Catalog
# =============================================================================


def test_fast_intent_router_deterministic_and_complex_fallback():
    router = FastIntentRouter()

    m_open = router.match("open chrome")
    assert m_open is not None
    assert m_open.action == "app.open"
    assert m_open.parameters == {"app_name": "chrome"}
    assert m_open.latency_ms < 10.0

    m_launch = router.match("launch notepad")
    assert m_launch is not None and m_launch.action == "app.open"

    m_status = router.match("system status")
    assert m_status is not None and m_status.action == "system.battery"

    m_vol_up = router.match("volume up")
    assert m_vol_up is not None and m_vol_up.parameters == {"action": "up"}

    m_mute = router.match("mute")
    assert m_mute is not None and m_mute.parameters == {"action": "mute"}

    m_lock = router.match("lock screen")
    assert m_lock is not None and m_lock.action == "system.lock"

    m_shot = router.match("take a screenshot")
    assert m_shot is not None and m_shot.action == "system.screenshot"

    # Complex / ambiguous / multi-step queries must return None for LLM handling
    assert router.match("open chrome and search for python tutorials") is None
    assert router.match("if battery is low then close chrome") is None
    assert router.match("explain how python asyncio event loops work") is None
    assert router.match("what is the capital of France") is None


def test_unified_capability_catalog_includes_mcp_and_strategy_prompt(tmp_path: Path):
    mgr = MCPManager(storage_path=tmp_path / "mcp.json")
    mgr.save_servers([
        MCPServerConfig(id="fs", name="Filesystem", transport="stdio", command="npx", enabled=True)
    ])
    mgr._register_discovered_tools(
        mgr._servers["fs"],
        [{"name": "read_file", "description": "Read a file from disk", "inputSchema": {"type": "object", "properties": {}}}],
    )

    registry = build_default_registry()
    added = registry.sync_mcp_tools(mgr)
    assert added == 1
    assert registry.exists("mcp__fs__read_file")

    prompt = registry.build_strategy_prompt(include_mcp=False)
    assert "FastRouter" in prompt
    assert "CodeAgent" in prompt
    assert "Win32 UIA" in prompt
    assert "Vision GUI Loop" in prompt
    assert "mcp__fs__read_file" in prompt


@pytest.mark.asyncio
async def test_chat_service_desktop_task_routes_to_orchestrator():
    mock_orch = MagicMock()
    mock_orch.plan_and_execute_task = AsyncMock(
        return_value={"type": "nexus.task.completed", "summary": "Opened Calculator via FastRouter."}
    )

    mock_classifier = MagicMock()
    mock_classifier.process_query = AsyncMock(
        return_value={"category": "Desktop_Task", "translated_query": "open calculator"}
    )

    chat_repo = MagicMock()
    email_repo = MagicMock()
    client_repo = MagicMock()
    features_svc = MagicMock()

    with (
        patch("app.services.routes.chat_service.QdrantRepository"),
        patch("app.services.routes.chat_service.RedisRepository") as mock_redis_cls,
        patch("app.services.routes.chat_service.get_embedder"),
        patch("app.services.routes.chat_service.get_reranker"),
        patch("app.services.routes.chat_service.make_email_provider"),
    ):
        mock_redis = mock_redis_cls.return_value
        mock_redis.get_history = AsyncMock(return_value=[])
        mock_redis.get_summary = AsyncMock(return_value=None)
        mock_redis.add_turns = AsyncMock(return_value=None)

        svc = ChatService(
            classifier_pipeline=mock_classifier,
            chat_repo=chat_repo,
            email_repo=email_repo,
            client_repo=client_repo,
            features_service=features_svc,
            nexus_orchestrator=mock_orch,
        )
        svc._get_persona_settings = AsyncMock(return_value=None)
        svc._dispatch_background_persist = MagicMock()

        resp = await svc.handle_message(
            user_id="42",
            conversation_id="conv-1",
            query="open calculator",
            db=MagicMock(),
        )

    mock_orch.plan_and_execute_task.assert_awaited_once_with(user_id="42", query="open calculator")
    assert "Opened Calculator" in (resp.answer or "")
    assert resp.media is not None and "nexus_task" in resp.media


@pytest.mark.asyncio
async def test_voice_handle_audio_routes_fast_command_to_orchestrator():
    from app.api.v1 import nexus as nexus_api

    sent_json: list[dict] = []
    sent_bytes: list[bytes] = []

    async def fake_send_json(_conn, payload):
        sent_json.append(payload)

    async def fake_send_bytes(_conn, data):
        sent_bytes.append(data)

    mock_chat = MagicMock()
    mock_chat.handle_message = AsyncMock()
    mock_chat._get_persona_settings = AsyncMock(return_value=None)

    with (
        patch.object(nexus_api._stt_provider, "transcribe", new=AsyncMock(return_value={"transcript": "take a screenshot", "language": "en"})),
        patch.object(nexus_api._orchestrator, "plan_and_execute_task", new=AsyncMock(return_value={"type": "nexus.task.completed", "summary": "Screenshot captured."})) as mock_plan,
        patch.object(nexus_api._tts_provider, "generate_speech", new=AsyncMock(return_value=b"RIFFfakewav")),
        patch.object(nexus_api.websocket_manager, "send_json", side_effect=fake_send_json),
        patch.object(nexus_api.websocket_manager, "send_bytes", side_effect=fake_send_bytes),
    ):
        await nexus_api._handle_audio(
            connection=object(),
            audio_bytes=b"1234",
            user_id="7",
            conversation_id="c1",
            chat_service=mock_chat,
            db=MagicMock(),
            silent_mode=False,
        )

    mock_plan.assert_awaited_once_with(user_id="7", query="take a screenshot")
    mock_chat.handle_message.assert_not_awaited()
    assert any(ev.get("type") == "nexus.task.completed" for ev in sent_json)
    assert any(ev.get("type") == "nexus.voice.response" and "Screenshot captured" in ev.get("text", "") for ev in sent_json)
    assert sent_bytes == [b"RIFFfakewav"]


# =============================================================================
# ULT-106: Multi-Step ReAct + Self-Reflection + CodeAgent + Macro Recorder
# =============================================================================


@pytest.mark.asyncio
async def test_code_agent_policy_guard_and_safe_execution():
    agent = CodeAgent()

    # Destructive commands blocked without confirmation
    for dangerous in [
        "rm -rf /",
        "Remove-Item -Recurse -Force C:\\Windows",
        "shutdown /s /t 0",
    ]:
        res = await agent.execute(language="powershell", code=dangerous, confirmed=False)
        assert res["ok"] is False
        assert res["blocked"] is True

    # Safe Python execution succeeds
    safe_res = await agent.execute(language="python", code="print(2 + 40)")
    assert safe_res["ok"] is True
    assert safe_res["stdout"] == "42"


@pytest.mark.asyncio
async def test_react_loop_self_reflection_pivot_and_macro_recording(tmp_path: Path):
    registry = build_default_registry()
    policy = NexusPolicyService(registry=registry)
    transport = MagicMock()
    telemetry_events: list[dict] = []

    async def capture_send(_uid, payload):
        telemetry_events.append(payload)

    transport.send_to_user = AsyncMock(side_effect=capture_send)
    repository = MagicMock()
    wf_store = WorkflowMemoryStore(storage_path=tmp_path / "workflows.json")

    llm_calls = iter([
        json.dumps({"thought": "Click Save button", "strategy": "win32_uia", "action": "input.mouse_click", "parameters": {"x": 100, "y": 200}, "done": False}),
        json.dumps({"thought": "Retry Save button", "strategy": "win32_uia", "action": "input.mouse_click", "parameters": {"x": 100, "y": 200}, "done": False}),
        json.dumps({"thought": "Save with code", "strategy": "code_agent", "action": "code.exec", "parameters": {"language": "python", "code": "print('saved')"}, "done": False}),
        json.dumps({"thought": "Done", "strategy": "code_agent", "done": True, "final_answer": "Saved via fallback CodeAgent."}),
    ])

    async def fake_llm(_sys, _usr):
        return next(llm_calls)

    planner = NexusPlanner(llm_generate=fake_llm, registry=registry)
    orch = NexusOrchestrator(
        planner=planner,
        policy=policy,
        repository=repository,
        transport=transport,
        workflow_memory=wf_store,
    )

    executed_actions: list[tuple[str, str]] = []

    async def fake_step_executor(action_name, params, strategy_used):
        executed_actions.append((action_name, strategy_used))
        if action_name == "input.mouse_click":
            return {"ok": False, "no_op": True, "screen_hash": "same_hash"}
        return {"ok": True, "stdout": "saved"}

    result = await orch.execute_react_loop(
        user_id="99",
        goal="Export report and save to disk",
        max_steps=8,
        step_executor=fake_step_executor,
    )

    assert result["type"] == "nexus.task.completed"
    # Step 1 tried input.mouse_click -> failed; Step 2 detected repeat no-op and pivoted to code_agent/code.exec
    assert executed_actions[0] == ("input.mouse_click", "win32_uia")
    assert executed_actions[1] == ("code.exec", "code_agent")
    assert any(e.get("type") == "nexus.strategy.step" and e.get("strategy_used") == "code_agent" for e in telemetry_events)
    assert any(e.get("type") == "nexus.execution.step" for e in telemetry_events)
    assert result["recorded_macro_id"] is not None

    # Replay saved macro with 0 LLM planning calls
    llm_spy = AsyncMock(side_effect=AssertionError("LLM must not be called during macro replay"))
    orch.planner.llm_generate = llm_spy
    replay_res = await orch.replay_macro(user_id="99", macro_id=result["recorded_macro_id"])
    assert replay_res is not None
    llm_spy.assert_not_called()


@pytest.mark.asyncio
async def test_nexus_macros_rest_endpoints(tmp_path: Path):
    from app.api.v1 import nexus as nexus_api

    app = create_app()
    app.dependency_overrides[get_current_user] = lambda: {"user_id": "55", "role": "user", "email": "owner@local"}

    orig_store = nexus_api._orchestrator.workflow_memory
    nexus_api._orchestrator.workflow_memory = WorkflowMemoryStore(storage_path=tmp_path / "api_macros.json")
    try:
        async with AsyncClient(transport=ASGITransport(app=app, client=("127.0.0.1", 50000)), base_url="http://127.0.0.1:8000") as client:
            # Create macro
            create_resp = await client.post(
                "/api/v1/nexus/macros",
                json={
                    "name": "System Check",
                    "goal": "Check system info",
                    "steps": [{"title": "Info", "action": "system.info", "parameter_mapping": {}}],
                },
            )
            assert create_resp.status_code == 200
            macro_id = create_resp.json()["macro"]["id"]

            # List macros
            list_resp = await client.get("/api/v1/nexus/macros")
            assert list_resp.status_code == 200
            ids = [m["id"] for m in list_resp.json()["macros"]]
            assert macro_id in ids

            # Replay macro (0 LLM calls)
            replay_resp = await client.post(
                "/api/v1/nexus/macros",
                json={"macro_id": macro_id, "action": "replay"},
            )
            assert replay_resp.status_code == 200
            assert replay_resp.json()["status"] == "replayed"

            # Delete macro
            del_resp = await client.delete(f"/api/v1/nexus/macros/{macro_id}")
            assert del_resp.status_code == 200
            assert del_resp.json()["status"] == "deleted"
    finally:
        nexus_api._orchestrator.workflow_memory = orig_store


@pytest.mark.asyncio
async def test_marketplace_connect_connects_target_only_and_uvx_fallback(tmp_path: Path):
    storage = tmp_path / "mcp_marketplace.json"
    mgr = MCPManager(storage_path=storage)
    mgr.save_servers([MCPServerConfig(id="existing", name="Existing", transport="stdio", command="npx", enabled=True)])

    app = create_app()
    app.dependency_overrides[get_mcp_manager] = lambda: mgr
    app.dependency_overrides[get_current_user] = lambda: {"user_id": "1", "role": "admin", "email": "admin@local"}

    connect_spy = AsyncMock(side_effect=lambda sid: None)
    reconnect_spy = AsyncMock()
    with (
        patch.object(mgr, "connect_server", new=connect_spy),
        patch.object(mgr, "reconnect_all", new=reconnect_spy),
        patch("app.api.v1.admin_mcp.shutil.which", return_value=None),
    ):
        async with AsyncClient(transport=ASGITransport(app=app, client=("127.0.0.1", 50000)), base_url="http://127.0.0.1:8000") as client:
            resp = await client.post(
                "/api/v1/admin/mcp/marketplace/connect",
                json={
                    "id": "fetch-web",
                    "name": "Web Fetch",
                    "transport": "stdio",
                    "enabled": True,
                    "command": "uvx",
                    "args": ["mcp-server-fetch"],
                },
            )
            assert resp.status_code == 200

    connect_spy.assert_awaited_once_with("fetch-web")
    reconnect_spy.assert_not_called()
    assert mgr._servers["fetch-web"].args == ["-m", "mcp_server_fetch"]


def test_notification_watcher_controller_lookup_and_ignored_draft_apps():
    from app.communication.websocket_manager import Connection, websocket_manager
    from app.services.notification_drafts import is_important_notification
    from app.services.system_notification_watcher import _active_controller_connections

    orig = dict(websocket_manager._connections)
    try:
        ctrl = Connection(socket=MagicMock(), user_id="2", is_authenticated_device=True, device_role="controller")
        target = Connection(socket=MagicMock(), user_id="2", is_authenticated_device=True, device_role="target")
        websocket_manager._connections = {"c1": ctrl, "c2": target}
        active = _active_controller_connections()
        assert active == [ctrl]
    finally:
        websocket_manager._connections = orig

    assert is_important_notification("ScreenSketch_8wekyb3d8bbwe", "Screenshot copied", "Saved") is False
    assert is_important_notification("Outlook", "Rajender Sharma", "Can we review staging build?") is True
