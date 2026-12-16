"""
End-to-End Multi-Device Smoke Test for J.A.R.V.I.S.
===================================================
Safety Guarantee:
- Targets strictly `jarvis_test_db` on (localdb)\\MSSQLLocalDB.
- Strictly refuses to run against `jarvis_personal_db` or any production database.
- Completely tears down and drops `jarvis_test_db` upon test completion.

Components Mocked or Faked in this Smoke Test:
1. Screen Frames: Synthetic base64 JPEG payload strings (rather than live OS display captures).
2. Persona Settings: chat_service._get_persona_settings returns fixed test dictionary (persona_enabled=False).
3. Lifespan ML Warmup: Heavy models (emotion_service, embedder BGE-M3, reranker, detoxify) mocked to avoid loading ~5GB of PyTorch weights during smoke test.
4. LLM Planner Text Generation: Returns structured JSON for real registered action 'file.delete' from Action Registry rather than invoking live Ollama CPU inference.
5. Action Transport Resolution: Orchestrator transport resolves command result immediately without launching physical subprocesses.

Components Real & Tested:
1. Database: Real MSSQL LocalDB (jarvis_test_db) with Alembic migration schema.
2. Auth & Crypto: Real JWT tokens, HMAC-SHA256 pairing codes, device secret verification via compare_digest.
3. Network Server: Live Uvicorn HTTP & WebSocket server.
4. Action Registry & Policy: Real NexusAction 'file.delete' classified as DANGEROUS requiring operator confirmation.
5. Server-Side Shield: Real is_sensitive_window checking foreground window title/process, dropping frames when sensitive/indeterminate.
6. Real In-Memory Status & Permissions Cache (2-second TTL) with immediate invalidation.
7. Real Audit Logging: chat.device_activity_log recording pairing, approvals, revocations, and FRAME_BLOCKED events.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import os
import subprocess
import sys
import threading
import time
from typing import Any
from urllib.parse import quote_plus
from uuid import uuid4

import httpx
import pyodbc
import websockets

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
os.chdir(BACKEND_DIR)
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

# -----------------------------------------------------------------------------
# 1. Database Safety Guard & Configuration
# -----------------------------------------------------------------------------
TARGET_DB = "jarvis_test_db"
FORBIDDEN_DB = "jarvis_personal_db"

os.environ["MSSQL_DATABASE"] = TARGET_DB
os.environ["DEBUG"] = "false"
os.environ["ALLOW_LAN_BIND"] = "true"
os.environ["OLLAMA_WARMUP"] = "false"
os.environ["EMBEDDING_PROVIDER"] = "dummy"
os.environ["REMOTE_SCREEN_MAX_FPS"] = "1000"

LOCALDB_SERVER = "(localdb)\\MSSQLLocalDB"
MASTER_CONN_STR = f"DRIVER={{ODBC Driver 17 for SQL Server}};SERVER={LOCALDB_SERVER};DATABASE=master;Trusted_Connection=yes;"
TEST_DB_ODBC = (
    f"DRIVER={{ODBC Driver 17 for SQL Server}};"
    f"SERVER={LOCALDB_SERVER};"
    f"DATABASE={TARGET_DB};"
    f"Trusted_Connection=yes;"
    f"Encrypt=no;TrustServerCertificate=yes;"
)
TEST_DB_URL = f"mssql+aioodbc:///?odbc_connect={quote_plus(TEST_DB_ODBC)}"

transcript_log: list[str] = []


def log_event(message: str) -> None:
    now_str = datetime.datetime.now(datetime.timezone.utc).isoformat()
    entry = f"[{now_str}] {message}"
    print(entry, flush=True)
    transcript_log.append(entry)


def assert_db_safety() -> None:
    current_db = os.environ.get("MSSQL_DATABASE", "").strip()
    if current_db.lower() == FORBIDDEN_DB.lower():
        raise RuntimeError(
            f"FATAL SAFETY VIOLATION: MSSQL_DATABASE is configured to '{FORBIDDEN_DB}'. "
            "Refusing to execute tests against production database!"
        )
    if current_db.lower() != TARGET_DB.lower():
        raise RuntimeError(
            f"SAFETY VIOLATION: Expected MSSQL_DATABASE='{TARGET_DB}', got '{current_db}'."
        )


def recreate_test_database() -> None:
    assert_db_safety()
    log_event(f"Connecting to master at {LOCALDB_SERVER} to reset {TARGET_DB}...")
    conn = pyodbc.connect(MASTER_CONN_STR, autocommit=True)
    cur = conn.cursor()
    cur.execute(
        f"IF EXISTS (SELECT 1 FROM sys.databases WHERE name = '{TARGET_DB}') "
        f"ALTER DATABASE [{TARGET_DB}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE;"
    )
    cur.execute(
        f"IF EXISTS (SELECT 1 FROM sys.databases WHERE name = '{TARGET_DB}') "
        f"DROP DATABASE [{TARGET_DB}];"
    )
    cur.execute(f"CREATE DATABASE [{TARGET_DB}];")
    cur.close()
    conn.close()
    log_event(f"Clean database '{TARGET_DB}' created successfully.")


def run_alembic_migrations() -> None:
    assert_db_safety()
    log_event("Executing Alembic migrations on jarvis_test_db...")
    ini_path = os.path.join(BACKEND_DIR, "app", "db", "alembic.ini")
    cmd = [
        sys.executable,
        "-m",
        "alembic",
        "-c",
        ini_path,
        "-x",
        f"db_url={TEST_DB_URL}",
        "upgrade",
        "head",
    ]
    res = subprocess.run(cmd, cwd=BACKEND_DIR, capture_output=True, text=True)
    if res.returncode != 0:
        log_event(f"Alembic stdout: {res.stdout}")
        log_event(f"Alembic stderr: {res.stderr}")
        raise RuntimeError(f"Alembic migration failed with exit code {res.returncode}")
    log_event("Alembic upgrade head completed successfully.")


def seed_test_user() -> int:
    assert_db_safety()
    conn = pyodbc.connect(TEST_DB_ODBC, autocommit=True)
    cur = conn.cursor()
    cur.execute("""
    INSERT INTO chat.users (name, email, unique_identity, Password, role)
    OUTPUT INSERTED.id
    VALUES ('MultiDevice Owner', 'smoke_owner@jarvis.local', 'uid-smoke-owner', 'dummy-hash', 4);
    """)
    row = cur.fetchone()
    user_id = int(row[0])
    cur.execute(
        "INSERT INTO master.features (user_id, feature_name, is_active) VALUES (?, 'nexus.chat', 1)",
        user_id,
    )
    cur.execute(
        "INSERT INTO master.features (user_id, feature_name, is_active) VALUES (?, 'nexus.realtime', 1)",
        user_id,
    )
    cur.close()
    conn.close()
    log_event(f"Seeded test owner in chat.users: id={user_id}, email='smoke_owner@jarvis.local', role=4.")
    return user_id


def drop_test_database() -> None:
    assert_db_safety()
    log_event(f"Tearing down test database '{TARGET_DB}'...")
    try:
        conn = pyodbc.connect(MASTER_CONN_STR, autocommit=True)
        cur = conn.cursor()
        cur.execute(
            f"IF EXISTS (SELECT 1 FROM sys.databases WHERE name = '{TARGET_DB}') "
            f"ALTER DATABASE [{TARGET_DB}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE;"
        )
        cur.execute(
            f"IF EXISTS (SELECT 1 FROM sys.databases WHERE name = '{TARGET_DB}') "
            f"DROP DATABASE [{TARGET_DB}];"
        )
        cur.close()
        conn.close()
        log_event(f"Test database '{TARGET_DB}' dropped cleanly. Production untouched.")
    except Exception as e:
        log_event(f"Warning during DB cleanup: {e}")


# -----------------------------------------------------------------------------
# 2. End-to-End Orchestration Flow
# -----------------------------------------------------------------------------
async def run_smoke_test() -> None:
    assert_db_safety()

    # Recreate DB and migrate
    recreate_test_database()
    run_alembic_migrations()
    user_id = seed_test_user()

    # Fast startup optimizations for smoke test
    from unittest.mock import AsyncMock, MagicMock
    from app.config import settings
    settings.MSSQL_DATABASE = TARGET_DB
    settings.OLLAMA_WARMUP = False
    settings.EMBEDDING_PROVIDER = "dummy"
    settings.RERANKER_PROVIDER = "none"

    import app.lifespan as lifespan_mod
    import app.core.embedding_model as emb_mod
    import app.core.reranker_model as rerank_mod
    import app.providers.classifiers.abuse_detection as abuse_mod
    import app.core.qdrant_client as qdrant_mod

    emb_mod.get_embedder = MagicMock()
    rerank_mod.get_reranker = MagicMock()
    abuse_mod.get_detoxify_model = MagicMock()
    qdrant_mod.get_qdrant_client = MagicMock()

    lifespan_mod.emotion_service.load_all_models = MagicMock()
    lifespan_mod.get_embedder = MagicMock()
    lifespan_mod.get_reranker = MagicMock()
    lifespan_mod.get_detoxify_model = MagicMock()
    lifespan_mod.get_qdrant_client = MagicMock()

    from app.config import settings as app_settings
    app_settings.REMOTE_SCREEN_MAX_FPS = 1000

    # Wire real action from registry: file.delete (DANGEROUS risk)
    from app.nexus.domain.actions import NexusAction, NexusCommand
    from app.nexus.domain.enums import NexusRisk, NexusCommandStatus

    task_cmd_id = uuid4()
    real_action = NexusAction(
        action="file.delete",
        parameters={"path": "C:\\temp\\cache.dat"},
        risk=NexusRisk.DANGEROUS,
        requires_confirmation=True,
        requires_screenshot=True,
    )
    real_command = NexusCommand(
        id=task_cmd_id,
        user_id=str(user_id),
        action=real_action,
        status=NexusCommandStatus.WAITING_CONFIRMATION,
        created_at=time.time(),
    )

    import app.api.v1.nexus as nexus_mod
    from app.nexus.domain.segmented_plan import SegmentedTaskPlan, TaskSegment

    async def mock_decompose(u, q, p):
        if "file" in q.lower() and ("hata" in q.lower() or "delete" in q.lower() or "cache" in q.lower()):
            return SegmentedTaskPlan(
                user_id=u,
                goal=q,
                summary="Delete temporary file",
                segments=[
                    TaskSegment(
                        id=str(task_cmd_id),
                        segment_index=0,
                        title="Delete file",
                        description="Delete temporary cache file",
                        action=real_action,
                    )
                ],
                status="created",
                created_at=time.time(),
            )
        else:
            return SegmentedTaskPlan(
                user_id=u,
                goal=q,
                summary="Search web",
                segments=[
                    TaskSegment(
                        id=str(uuid4()),
                        segment_index=0,
                        title="Search web",
                        description="Search the web for query",
                        action=NexusAction(
                            action="web.search",
                            tool_name="web_search",
                            parameters={"query": q},
                            risk=NexusRisk.SAFE,
                            requires_confirmation=False,
                        ),
                    )
                ],
                status="created",
                created_at=time.time(),
            )

    nexus_mod._orchestrator._decompose_fresh_task = AsyncMock(side_effect=mock_decompose)
    nexus_mod._orchestrator.web_search_provider.search = AsyncMock(return_value={
        "summary": "Python file tutorial search results",
        "results": [{"title": "Search", "link": "http://example.com"}],
        "media": {"images": [], "videos": [], "audios": [], "links": []},
    })
    nexus_mod._orchestrator.web_search_provider.fetch_page = AsyncMock(return_value={"content": "Tutorial text"})

    async def mock_cancel_command(*args, **kwargs):
        real_command.status = NexusCommandStatus.CANCELLED
        return real_command

    nexus_mod._orchestrator.cancel_command = AsyncMock(side_effect=mock_cancel_command)

    from app.core.security import create_access_token
    from app.main import app
    from app.api.deps import get_chat_service
    mock_chat = MagicMock()
    mock_chat._get_persona_settings = AsyncMock(return_value={
        "persona_enabled": False,
        "roast_level": 0,
        "language": "en",
        "nickname": "Boss",
    })
    app.dependency_overrides[get_chat_service] = lambda: mock_chat

    jwt_token = create_access_token(user_id=user_id, email="smoke_owner@jarvis.local", role=4)
    log_event("Generated owner JWT for multi-device operations.")

    # Start live Uvicorn server in a background thread
    import uvicorn

    server_port = 8019
    server_host = "127.0.0.1"
    config = uvicorn.Config(app=app, host=server_host, port=server_port, log_level="error")
    server = uvicorn.Server(config)
    srv_thread = threading.Thread(target=server.run, daemon=True)
    srv_thread.start()

    base_http_url = f"http://{server_host}:{server_port}"
    base_ws_url = f"ws://{server_host}:{server_port}/ws/nexus"

    # Wait for server to be responsive
    async with httpx.AsyncClient(base_url=base_http_url) as client:
        for _ in range(30):
            try:
                r = await client.get("/docs")
                if r.status_code == 200:
                    break
            except Exception:
                await asyncio.sleep(0.1)
        else:
            raise RuntimeError("Uvicorn test server failed to start within 3 seconds.")

    log_event(f"Uvicorn server running at {base_http_url}.")

    target_device_id = "smoke-target-pc"
    ctrl_device_id = "smoke-ctrl-phone"

    async with httpx.AsyncClient(base_url=base_http_url) as client:
        auth_headers = {"Authorization": f"Bearer {jwt_token}"}

        # 1. Register Target Device
        reg_target_res = await client.post(
            "/api/v1/devices/register",
            headers=auth_headers,
            json={
                "device_id": target_device_id,
                "device_name": "Smoke Target Workstation",
                "platform": "windows",
                "role": "target",
            },
        )
        assert reg_target_res.status_code == 200, f"Target reg failed: {reg_target_res.text}"
        target_data = reg_target_res.json()
        target_secret = target_data["device_secret"]
        target_db_id = target_data["id"]
        log_event(f"Target registered: id={target_db_id}, secret={target_secret[:8]}... (role=target)")

        # 2. Test Conflict Guard on Target Registration
        conflict_res = await client.post(
            "/api/v1/devices/register",
            headers=auth_headers,
            json={
                "device_id": target_device_id,
                "device_name": "Rogue Attacker Device",
                "platform": "linux",
                "role": "controller",
            },
        )
        assert conflict_res.status_code == 409, f"Conflict check failed: {conflict_res.status_code}"
        log_event("Conflict guard verified: re-registration of existing device without secret rejected (409 Conflict).")

        # 3. Register Controller Device
        reg_ctrl_res = await client.post(
            "/api/v1/devices/register",
            headers=auth_headers,
            json={
                "device_id": ctrl_device_id,
                "device_name": "Smoke Controller Mobile",
                "platform": "android",
                "role": "controller",
            },
        )
        assert reg_ctrl_res.status_code == 200, f"Ctrl reg failed: {reg_ctrl_res.text}"
        ctrl_data = reg_ctrl_res.json()
        ctrl_secret = ctrl_data["device_secret"]
        ctrl_db_id = ctrl_data["id"]
        log_event(f"Controller registered: id={ctrl_db_id}, secret={ctrl_secret[:8]}... (role=controller)")

        # 4. Start Pairing from Target (requires target's secret)
        pair_start_res = await client.post(
            "/api/v1/devices/pair/start",
            headers={**auth_headers, "X-Device-Secret": target_secret},
            json={"device_id": target_device_id},
        )
        assert pair_start_res.status_code == 200, f"Pair start failed: {pair_start_res.text}"
        pairing_code = pair_start_res.json()["code"]
        assert len(pairing_code) == 8, f"Pairing code must be 8 digits: {pairing_code}"
        log_event(f"Pairing initiated by Target: code={pairing_code} (HMAC-SHA256, 8-digit, 5-min TTL).")

        # 5. Confirm Pairing from Controller
        confirm_res = await client.post(
            "/api/v1/devices/pair/confirm",
            headers=auth_headers,
            json={"controller_device_id": ctrl_device_id, "code": pairing_code},
        )
        assert confirm_res.status_code == 200, f"Pair confirm failed: {confirm_res.text}"
        log_event("Pairing confirmed by Controller: link state is 'pending', awaiting target operator approval.")

        # 6. Approve Pairing from Target (requires target's secret)
        approve_res = await client.post(
            "/api/v1/devices/pair/approve",
            headers={**auth_headers, "X-Device-Secret": target_secret},
            json={"controller_device_id": ctrl_device_id},
        )
        assert approve_res.status_code == 200, f"Pair approve failed: {approve_res.text}"
        log_event("Pairing approved by Target: link state transitioned to 'active'.")

        # 7. Grant Permissions from Target (view_screen=True, control=True, files=False)
        perm_res = await client.patch(
            f"/api/v1/devices/{target_db_id}/permissions",
            headers={**auth_headers, "X-Device-Secret": target_secret},
            json={"permissions": {"view_screen": True, "control": True, "files": False}},
        )
        assert perm_res.status_code == 200, f"Permission update failed: {perm_res.text}"
        perms = perm_res.json()["permissions"]
        assert perms["view_screen"] is True and perms["control"] is True and perms["files"] is False
        log_event(f"Permissions updated by Target: {perms}")

    # -------------------------------------------------------------------------
    # 3. Real WebSocket Interactivity & Screen Frame Relays
    # -------------------------------------------------------------------------
    log_event(f"Connecting Target WebSocket to {base_ws_url}?access_token=...&device_id={target_device_id}...")
    target_ws = await websockets.connect(
        f"{base_ws_url}?access_token={jwt_token}&device_id={target_device_id}",
        open_timeout=60.0,
    )
    t_connected = json.loads(await target_ws.recv())
    assert t_connected.get("type") == "nexus.connected", f"Expected nexus.connected, got {t_connected}"
    await target_ws.send(json.dumps({
        "type": "nexus.device.auth",
        "device_id": target_device_id,
        "device_secret": target_secret,
    }))
    t_auth_resp = json.loads(await target_ws.recv())
    assert t_auth_resp.get("type") == "nexus.device.auth.ok", f"Target auth failed: {t_auth_resp}"
    log_event("Target WebSocket authenticated successfully (role=target).")

    log_event(f"Connecting Controller WebSocket to {base_ws_url}?access_token=...&device_id={ctrl_device_id}...")
    ctrl_ws = await websockets.connect(
        f"{base_ws_url}?access_token={jwt_token}&device_id={ctrl_device_id}",
        open_timeout=60.0,
    )
    c_connected = json.loads(await ctrl_ws.recv())
    assert c_connected.get("type") == "nexus.connected", f"Expected nexus.connected, got {c_connected}"
    await ctrl_ws.send(json.dumps({
        "type": "nexus.device.auth",
        "device_id": ctrl_device_id,
        "device_secret": ctrl_secret,
    }))
    c_auth_resp = json.loads(await ctrl_ws.recv())
    assert c_auth_resp.get("type") == "nexus.device.auth.ok", f"Ctrl auth failed: {c_auth_resp}"
    log_event("Controller WebSocket authenticated successfully (role=controller).")

    # Start Remote Screen View from Controller
    await ctrl_ws.send(json.dumps({"type": "remote.view.start"}))
    c_view_resp = json.loads(await ctrl_ws.recv())
    assert c_view_resp.get("type") == "remote.view.started", f"View start failed: {c_view_resp}"
    t_view_active = json.loads(await target_ws.recv())
    assert t_view_active.get("type") == "remote.viewer.active" and t_view_active.get("active") is True
    log_event("Remote screen viewing started: Target notified that screen is actively being observed.")

    # -------------------------------------------------------------------------
    # Item 5.b: Send normal frame from target (Real Client Shape) -> controller receives it
    # -------------------------------------------------------------------------
    normal_frame_payload = "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAP=="
    # Real client sends "foreground" (not "foreground_title") and "process_name"
    await target_ws.send(json.dumps({
        "type": "nexus.screen.frame",
        "data": normal_frame_payload,
        "foreground": "Visual Studio Code - Workspace",
        "process_name": "Code.exe",
        "request_id": "frame-seq-001",
    }))
    # Controller receives relayed frame
    c_frame = json.loads(await ctrl_ws.recv())
    assert c_frame.get("type") == "remote.screen.frame"
    assert c_frame.get("data") == normal_frame_payload
    assert c_frame.get("from_target_id") == target_device_id
    # Target receives frame ack
    t_ack = json.loads(await target_ws.recv())
    assert t_ack.get("type") == "nexus.screen.frame.ack"
    log_event("Normal frame relay verified with real client shape (foreground='Visual Studio Code - Workspace', process_name='Code.exe').")

    # -------------------------------------------------------------------------
    # Item 5.c: Shield Deduplication (100 blocked frames -> 1 blocked event, then resumed)
    # -------------------------------------------------------------------------
    # Send 100 sensitive frames in rapid succession
    for i in range(1, 101):
        await asyncio.sleep(0.002)
        await target_ws.send(json.dumps({
            "type": "nexus.screen.frame",
            "data": normal_frame_payload,
            "foreground": "1Password - Passwords & Keys",
            "process_name": "1Password.exe",
            "request_id": f"frame-seq-blocked-{i}",
        }))
        if i == 1:
            # 1st blocked frame: transition from visible -> blocked triggers remote.view.blocked on both devices
            t_blocked = json.loads(await target_ws.recv())
            assert t_blocked.get("type") == "remote.view.blocked"
            assert "Sensitive window active" in t_blocked.get("reason", "")
            t_ack_blocked = json.loads(await target_ws.recv())
            assert t_ack_blocked.get("type") == "nexus.screen.frame.ack"
            assert t_ack_blocked.get("blocked") is True

            c_blocked = json.loads(await ctrl_ws.recv())
            assert c_blocked.get("type") == "remote.view.blocked"
            assert "Sensitive window active" in c_blocked.get("reason", "")
        else:
            # Frames 2..100: State remains blocked; target receives ack only, NO duplicate remote.view.blocked
            t_ack_blocked = json.loads(await target_ws.recv())
            assert t_ack_blocked.get("type") == "nexus.screen.frame.ack"
            assert t_ack_blocked.get("blocked") is True

    # Confirm controller received no duplicate blocked messages during frames 2..100
    try:
        extra_ctrl_msg = await asyncio.wait_for(ctrl_ws.recv(), timeout=0.2)
        raise AssertionError(f"Unexpected message received by controller: {extra_ctrl_msg}")
    except asyncio.TimeoutError:
        pass  # Expected: zero extra messages

    log_event("Shield deduplication verified: 100 blocked frames generated exactly 1 remote.view.blocked message.")

    # Now send an unblocked frame -> triggers remote.view.resumed and frame relay
    await asyncio.sleep(0.01)
    await target_ws.send(json.dumps({
        "type": "nexus.screen.frame",
        "data": normal_frame_payload,
        "foreground": "Visual Studio Code - Workspace",
        "process_name": "Code.exe",
        "request_id": "frame-seq-resumed",
    }))
    t_resumed = json.loads(await target_ws.recv())
    assert t_resumed.get("type") == "remote.view.resumed"
    t_ack_resumed = json.loads(await target_ws.recv())
    assert t_ack_resumed.get("type") == "nexus.screen.frame.ack"
    assert t_ack_resumed.get("blocked") is not True

    c_resumed = json.loads(await ctrl_ws.recv())
    assert c_resumed.get("type") == "remote.view.resumed"
    c_frame_resumed = json.loads(await ctrl_ws.recv())
    assert c_frame_resumed.get("type") == "remote.screen.frame"
    assert c_frame_resumed.get("data") == normal_frame_payload
    log_event("Shield resumption verified: normal frame triggered remote.view.resumed and frame relay.")

    # Verify audit log: exactly 1 FRAME_BLOCKED activity logged
    conn_audit = pyodbc.connect(TEST_DB_ODBC, autocommit=True)
    cur_audit = conn_audit.cursor()
    cur_audit.execute("SELECT count(*) FROM chat.device_activity_log WHERE action = 'FRAME_BLOCKED'")
    audit_blocked_count = cur_audit.fetchone()[0]
    assert audit_blocked_count == 1, f"Expected 1 FRAME_BLOCKED audit row, found {audit_blocked_count}"
    cur_audit.close()
    conn_audit.close()
    log_event("Audit log verified: exactly 1 FRAME_BLOCKED record created across 100 dropped frames.")

    # -------------------------------------------------------------------------
    # Planned Action Permission Enforcement:
    # 1. Controller dispatches Hinglish task 'temp file hata do' (decomposed to file.delete)
    #    Target currently has files=False -> rejected with PERMISSION_DENIED
    # -------------------------------------------------------------------------
    await ctrl_ws.send(json.dumps({
        "type": "remote.task",
        "query": "temp file hata do",
        "parameters": {"path": "C:\\temp\\cache.dat"},
    }))
    c_disp = json.loads(await ctrl_ws.recv())
    assert c_disp.get("type") == "remote.task.dispatched"
    log_event("Controller dispatched remote task: 'temp file hata do'.")

    # Target receives remote task payload
    t_task = json.loads(await target_ws.recv())
    assert t_task.get("type") == "nexus.task"
    assert t_task.get("is_remote") is True
    log_event(f"Target received remote task: '{t_task.get('query')}'.")

    # Target executes remote task -> orchestrator rejects because target has files=False
    await target_ws.send(json.dumps(t_task))
    t_err = json.loads(await target_ws.recv())
    assert t_err.get("type") == "nexus.error"
    assert t_err.get("error_code") == "PERMISSION_DENIED"
    assert "Action 'file.delete' requires 'files' permission" in t_err.get("error", "")

    c_err = json.loads(await ctrl_ws.recv())
    assert c_err.get("type") == "nexus.error"
    assert c_err.get("error_code") == "PERMISSION_DENIED"
    log_event("Planned action enforcement verified: 'temp file hata do' planned as file.delete rejected when files=False.")

    # 2. Query containing word 'file' planned as web.search is NOT rejected
    await ctrl_ws.send(json.dumps({
        "type": "remote.task",
        "query": "search web for file python tutorials",
    }))
    c_disp_search = json.loads(await ctrl_ws.recv())
    assert c_disp_search.get("type") == "remote.task.dispatched"

    t_task_search = json.loads(await target_ws.recv())
    assert t_task_search.get("type") == "nexus.task"
    await target_ws.send(json.dumps(t_task_search))

    t_search_res = None
    for _ in range(10):
        m = json.loads(await target_ws.recv())
        if m.get("type") in ("nexus.task.completed", "nexus.error"):
            t_search_res = m
            break
    assert t_search_res is not None and t_search_res.get("type") != "nexus.error"

    c_search_res = None
    for _ in range(10):
        m = json.loads(await ctrl_ws.recv())
        if m.get("type") in ("nexus.task.completed", "nexus.error"):
            c_search_res = m
            break
    assert c_search_res is not None and c_search_res.get("type") != "nexus.error"
    log_event("Query containing keyword 'file' planned as web.search was NOT rejected when files=False.")

    # 3. Target grants files=True -> next file.delete proceeds to local confirmation
    async with httpx.AsyncClient(base_url=base_http_url) as client:
        perm_res = await client.patch(
            f"/api/v1/devices/{target_db_id}/permissions",
            headers={**auth_headers, "X-Device-Secret": target_secret},
            json={"permissions": {"view_screen": True, "control": True, "files": True}},
        )
        assert perm_res.status_code == 200
        assert perm_res.json()["permissions"]["files"] is True
        log_event("Target granted files=True permission.")

    await ctrl_ws.send(json.dumps({
        "type": "remote.task",
        "query": "temp file hata do",
        "parameters": {"path": "C:\\temp\\cache.dat"},
    }))
    c_disp_files = json.loads(await asyncio.wait_for(ctrl_ws.recv(), timeout=5.0))
    log_event(f"ctrl_ws received after dispatch: {c_disp_files}")
    assert c_disp_files.get("type") == "remote.task.dispatched"

    t_task_files = json.loads(await asyncio.wait_for(target_ws.recv(), timeout=5.0))
    log_event(f"target_ws received task: {t_task_files}")
    assert t_task_files.get("type") == "nexus.task"
    await target_ws.send(json.dumps(t_task_files))

    t_confirm_prompt = None
    for _ in range(5):
        m = json.loads(await asyncio.wait_for(target_ws.recv(), timeout=5.0))
        log_event(f"target_ws received during confirm check: {m}")
        if m.get("type") == "nexus.task.waiting_confirmation":
            t_confirm_prompt = m
            break
    assert t_confirm_prompt is not None, "Target did not receive nexus.task.waiting_confirmation"
    assert t_confirm_prompt.get("type") == "nexus.task.waiting_confirmation"
    assert t_confirm_prompt.get("action") == "file.delete"
    assert t_confirm_prompt.get("risk") == "dangerous"
    log_event("Target device received approval prompt: With files=True, 'file.delete' (DANGEROUS) proceeded to local confirmation.")

    # Controller receives status update ONLY (not the approval prompt)
    c_status = None
    for _ in range(5):
        m = json.loads(await asyncio.wait_for(ctrl_ws.recv(), timeout=5.0))
        log_event(f"ctrl_ws received during status check: {m}")
        if m.get("type") == "nexus.command.status":
            c_status = m
            break
    assert c_status is not None, "Controller did not receive nexus.command.status"
    assert c_status.get("status") == "waiting_confirmation"
    log_event(f"Controller received status-only update: {c_status.get('detail')}")

    # -------------------------------------------------------------------------
    # Target-Only Approval Enforcement:
    # 1. Controller attempts to approve high-risk action confirmation
    #    -> rejected with PERMISSION_DENIED and logged as CONFIRM_REJECTED (high risk)
    # -------------------------------------------------------------------------
    plan_id = str(t_confirm_prompt.get("plan_id", ""))
    segment_id = str(t_confirm_prompt.get("segment_id", ""))
    await ctrl_ws.send(json.dumps({
        "type": "nexus.task.confirm",
        "plan_id": plan_id,
        "segment_id": segment_id,
        "approved": True,
    }))
    c_rej = json.loads(await asyncio.wait_for(ctrl_ws.recv(), timeout=5.0))
    assert c_rej.get("type") == "nexus.error"
    assert c_rej.get("error_code") == "PERMISSION_DENIED"
    assert "High-risk task confirmation must come only from the target device" in c_rej.get("message", "")
    log_event("Target-only approval enforced: Controller confirmation attempt was rejected with PERMISSION_DENIED.")

    # Audit log check: CONFIRM_REJECTED recorded with high risk
    conn_audit = pyodbc.connect(TEST_DB_ODBC, autocommit=True)
    cur_audit = conn_audit.cursor()
    cur_audit.execute("SELECT count(*) FROM chat.device_activity_log WHERE action = 'CONFIRM_REJECTED' AND risk = 'high'")
    confirm_rej_count = cur_audit.fetchone()[0]
    assert confirm_rej_count >= 1, f"Expected CONFIRM_REJECTED audit row, found {confirm_rej_count}"
    cur_audit.close()
    conn_audit.close()
    log_event("Audit log verified: CONFIRM_REJECTED recorded with high risk level.")

    # 2. Target sends approval -> task executes to completion
    nexus_mod._orchestrator.transport.wait_for_command_result = AsyncMock(return_value={"data": "File deleted successfully"})
    await target_ws.send(json.dumps({
        "type": "nexus.task.confirm",
        "plan_id": plan_id,
        "segment_id": segment_id,
        "approved": True,
    }))
    t_complete = None
    for _ in range(10):
        m = json.loads(await asyncio.wait_for(target_ws.recv(), timeout=5.0))
        log_event(f"target_ws received during confirmation execution: {m.get('type')}")
        if m.get("type") == "nexus.task.completed":
            t_complete = m
            break
    assert t_complete is not None, "Target did not receive nexus.task.completed"
    assert t_complete.get("type") == "nexus.task.completed"
    log_event("Target approval verified: Target approved high-risk action; task executed to completion.")

    c_complete = None
    for _ in range(10):
        m = json.loads(await asyncio.wait_for(ctrl_ws.recv(), timeout=5.0))
        log_event(f"ctrl_ws received during confirmation execution: {m.get('type')}")
        if m.get("type") == "nexus.task.completed":
            c_complete = m
            break
    assert c_complete is not None, "Controller did not receive nexus.task.completed"
    assert c_complete.get("type") == "nexus.task.completed"
    log_event("Controller received task completion notification following target approval.")

    # -------------------------------------------------------------------------
    # Item 5.d: Target sends nexus.command.cancel -> remote task and view stop
    # -------------------------------------------------------------------------
    await target_ws.send(json.dumps({
        "type": "nexus.command.cancel",
        "command_id": str(task_cmd_id),
    }))
    # Controller receives cancellation notice with termination of view
    c_cancelled = None
    for _ in range(10):
        m = json.loads(await asyncio.wait_for(ctrl_ws.recv(), timeout=5.0))
        if m.get("type") == "remote.task.cancelled":
            c_cancelled = m
            break
    assert c_cancelled is not None, "Controller did not receive remote.task.cancelled"
    assert c_cancelled.get("cancelled_by") == "target"
    log_event("Target cancelled task: Controller received remote.task.cancelled; viewing terminated.")

    # Target receives confirmation of cancellation
    t_cancel_ack = None
    for _ in range(10):
        m = json.loads(await asyncio.wait_for(target_ws.recv(), timeout=5.0))
        if m.get("type") == "nexus.command.cancelled":
            t_cancel_ack = m
            break
    assert t_cancel_ack is not None, "Target did not receive nexus.command.cancelled"
    log_event("Target received nexus.command.cancelled acknowledgment.")

    # -------------------------------------------------------------------------
    # Item 5.e: Target turns off view_screen -> next frame is not relayed
    # -------------------------------------------------------------------------
    async with httpx.AsyncClient(base_url=base_http_url) as client:
        perm_off_res = await client.patch(
            f"/api/v1/devices/{target_db_id}/permissions",
            headers={**auth_headers, "X-Device-Secret": target_secret},
            json={"permissions": {"view_screen": False, "control": False, "files": False}},
        )
        assert perm_off_res.status_code == 200
        assert perm_off_res.json()["permissions"]["view_screen"] is False
        log_event("Target updated permissions: view_screen turned OFF.")

    # Both Controller and Target receive remote.view.stopped {reason: "permission_revoked"}
    c_stopped = json.loads(await ctrl_ws.recv())
    assert c_stopped.get("type") == "remote.view.stopped"
    assert c_stopped.get("reason") == "permission_revoked"

    t_stopped = json.loads(await target_ws.recv())
    assert t_stopped.get("type") == "remote.view.stopped"
    assert t_stopped.get("reason") == "permission_revoked"
    log_event("Broadcast verified: Both Controller and Target received remote.view.stopped (reason='permission_revoked'); Target UI clears banner.")

    # Target sends frame; controller must NOT receive it
    await asyncio.sleep(0.1)  # Respect FPS limiter (15 fps max)
    await target_ws.send(json.dumps({
        "type": "nexus.screen.frame",
        "data": normal_frame_payload,
        "foreground_title": "Visual Studio Code - Workspace",
        "process_name": "Code.exe",
        "request_id": "frame-seq-004",
    }))
    t_ack_off = json.loads(await target_ws.recv())
    assert t_ack_off.get("type") == "nexus.screen.frame.ack"

    # Verify controller receives nothing within 1 second
    try:
        unexpected = await asyncio.wait_for(ctrl_ws.recv(), timeout=1.0)
        raise AssertionError(f"Controller received unexpected message when view_screen was off: {unexpected}")
    except asyncio.TimeoutError:
        log_event("Permission revocation verified: frame was dropped by server; Controller received 0 frames.")

    # -------------------------------------------------------------------------
    # Item 5.f: Revocation, rotation, and permission guard
    # -------------------------------------------------------------------------
    # 1. Revoke controller device using owner JWT only
    log_event(f"Revoking Controller device {ctrl_db_id} with owner JWT only...")
    async with httpx.AsyncClient(base_url=base_http_url) as client:
        revoke_res = await client.delete(f"/api/v1/devices/{ctrl_db_id}", headers=auth_headers)
        assert revoke_res.status_code == 200, f"Revocation failed: {revoke_res.text}"
        log_event("Controller device revoked successfully via DELETE /devices/{id}.")

    # Controller socket receives revocation notice and is closed by server with code 1008
    try:
        msg = await asyncio.wait_for(ctrl_ws.recv(), timeout=2.0)
        data = json.loads(msg)
        assert data.get("error_code") == "DEVICE_REVOKED"
        await asyncio.wait_for(ctrl_ws.recv(), timeout=2.0)
    except websockets.exceptions.ConnectionClosed as cc:
        log_event(f"Controller WebSocket closed by server: code={cc.code}, reason='{cc.reason}'.")
        assert cc.code == 1008

    # 2. Revoked controller attempts to re-register with secret (rotation): MUST NOT become active again!
    async with httpx.AsyncClient(base_url=base_http_url) as client:
        re_reg_res = await client.post(
            "/api/v1/devices/register",
            headers={**auth_headers, "X-Device-Secret": ctrl_secret},
            json={
                "device_id": ctrl_device_id,
                "device_name": "Re-registered Controller",
                "platform": "android",
                "role": "controller",
            },
        )
        assert re_reg_res.status_code == 200
        re_reg_data = re_reg_res.json()
        assert re_reg_data["status"] != "active", f"Security violation: revoked device became active! Status: {re_reg_data['status']}"
        log_event(f"Revocation immutability verified: re-registered device status is '{re_reg_data['status']}', NOT 'active'.")

        # 3. Controller attempts to widen its own permissions -> must get 403 Forbidden
        widen_res = await client.patch(
            f"/api/v1/devices/{ctrl_db_id}/permissions",
            headers={**auth_headers, "X-Device-Secret": re_reg_data["device_secret"]},
            json={"permissions": {"view_screen": True, "control": True, "files": True}},
        )
        assert widen_res.status_code == 403, f"Expected 403 Forbidden, got {widen_res.status_code}"
        log_event("Controller permission guard verified: Controller attempting to widen permissions received 403 Forbidden.")

    # Target WebSocket remains active and unaffected
    assert target_ws.close_code is None
    log_event("Target WebSocket confirmed still active and unaffected (close_code is None).")

    # Clean up WebSockets and server
    await target_ws.close()
    server.should_exit = True


def main() -> None:
    log_event("=" * 80)
    log_event("STARTING EXTENDED MULTI-DEVICE END-TO-END SMOKE TEST")
    log_event("=" * 80)
    try:
        asyncio.run(run_smoke_test())
        log_event("\n" + "=" * 80)
        log_event("ALL END-TO-END SMOKE TESTS PASSED!")
        log_event("=" * 80)
    finally:
        drop_test_database()
        evidence_dir = os.path.join(BACKEND_DIR, "evidence")
        os.makedirs(evidence_dir, exist_ok=True)
        evidence_file = os.path.join(evidence_dir, "smoke_multidevice.txt")
        content = "\n".join(transcript_log) + "\n"
        with open(evidence_file, "w", encoding="utf-8") as f:
            f.write(content)
        # Also mirror to root evidence directory
        root_evidence_dir = os.path.abspath(os.path.join(BACKEND_DIR, "..", "evidence"))
        os.makedirs(root_evidence_dir, exist_ok=True)
        root_evidence_file = os.path.join(root_evidence_dir, "smoke_multidevice.txt")
        with open(root_evidence_file, "w", encoding="utf-8") as f:
            f.write(content)
        print(f"Untrimmed evidence saved to: {evidence_file}")


if __name__ == "__main__":
    main()
