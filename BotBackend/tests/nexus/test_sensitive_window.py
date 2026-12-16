import time
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.nexus.application.orchestrator import (
    RE_SENSITIVE_TITLES,
    NexusOrchestrator,
    is_sensitive_window,
)
from app.nexus.domain.actions import NexusAction
from app.nexus.domain.segmented_plan import SegmentedTaskPlan


def test_sensitive_title_regex():
    """Verify backend defense-in-depth regex covers password managers, banks, authenticators, mail."""
    # Positive matches
    assert RE_SENSITIVE_TITLES.search("1Password - Vault") is not None
    assert RE_SENSITIVE_TITLES.search("Bitwarden") is not None
    assert RE_SENSITIVE_TITLES.search("KeePassXC - Passwords") is not None
    assert RE_SENSITIVE_TITLES.search("Chase Online - Accounts") is not None
    assert RE_SENSITIVE_TITLES.search("PayPal: Checkout") is not None
    assert RE_SENSITIVE_TITLES.search("HDFC Bank NetBanking") is not None
    assert RE_SENSITIVE_TITLES.search("Authenticator - 2FA") is not None
    assert RE_SENSITIVE_TITLES.search("Outlook - user@company.com") is not None

    # Negative non-sensitive matches (should NOT be blocked)
    assert RE_SENSITIVE_TITLES.search("Visual Studio Code - project") is None
    assert RE_SENSITIVE_TITLES.search("Google Chrome - Python Docs") is None
    assert RE_SENSITIVE_TITLES.search("Notepad - notes.txt") is None
    assert RE_SENSITIVE_TITLES.search("File Explorer") is None


def test_shared_shield_fixture():
    """Verify shared shield titles fixture against backend is_sensitive_window."""
    import json
    from pathlib import Path
    fixture_path = Path(__file__).resolve().parents[3] / "evidence" / "shield_titles_fixture.json"
    if fixture_path.exists():
        fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
        for item in fixture["sensitive"]:
            assert is_sensitive_window(item["title"], item["process"]) is True, f"Failed for {item}"
        for item in fixture["safe"]:
            assert is_sensitive_window(item["title"], item["process"]) is False, f"Failed for {item}"


def test_allowlist_and_denylist_single_source_of_truth():
    """
    Verify that the owner's allow-list and deny-list form the single source of truth:
    1. Default sensitive window without allowlist is BLOCKED.
    2. Sensitive window present in owner's allowlist is ALLOWED.
    3. Custom denylist takes precedence over everything (always BLOCKED).
    4. Client and backend agree on the evaluation.
    """
    # 1. Default sensitive app (Bitwarden) without allowlist -> Blocked
    assert is_sensitive_window("Bitwarden - Master Vault", "bitwarden") is True
    assert is_sensitive_window("PayPal: Checkout", "chrome") is True

    # 2. Sensitive app in owner's allowlist -> Allowed (defense-in-depth bypassed by owner)
    assert is_sensitive_window("Bitwarden - Master Vault", "bitwarden", allowlist=["bitwarden"]) is False
    assert is_sensitive_window("PayPal: Checkout", "chrome", allowlist=[{"process": "chrome", "title_regex": "paypal"}]) is False

    # 3. Non-sensitive app (VS Code, Notepad) normally allowed
    assert is_sensitive_window("Notepad - notes.txt", "notepad") is False

    # 4. Non-sensitive app in owner's denylist -> Blocked
    assert is_sensitive_window("Notepad - notes.txt", "notepad", denylist=["notepad"]) is True
    assert is_sensitive_window("Slack - Work Chat", "slack", denylist=["slack"]) is True


@pytest.mark.asyncio
async def test_allowlisted_sensitive_app_is_sent_to_vision():
    """
    Test: when an app matches RE_SENSITIVE_TITLES but is in the owner's allowlist,
    the backend honors the allowlist, does not pause, and sends the frame to vision.
    """
    mock_transport = AsyncMock()
    mock_policy = MagicMock()
    mock_planner = MagicMock()
    mock_repo = AsyncMock()
    mock_vision = AsyncMock()
    mock_vision.return_value = {"thought": "done", "action_type": "done", "goal_achieved": True}

    # Frame is for 1Password, but owner explicitly allow-listed it
    mock_transport.request_screen.return_value = {
        "blocked": None,
        "foreground": "1Password - Vault",
        "process_name": "1password",
        "allowlist": ["1password"],
        "denylist": [],
        "image_base64": "safe_base64_frame",
        "ui_elements": [],
        "physical_width": 1920,
        "physical_height": 1080,
    }

    orchestrator = NexusOrchestrator(
        planner=mock_planner,
        policy=mock_policy,
        repository=mock_repo,
        transport=mock_transport,
        vision_analyze=mock_vision,
    )

    plan = SegmentedTaskPlan(
        user_id="1",
        goal="Automate task in 1password",
        summary="Test plan",
        segments=[],
        status="in_progress",
        created_at=time.time(),
    )

    res = await orchestrator._execute_closed_loop_gui_agent(plan=plan)

    # Must NOT be paused on clarification! Must complete and call vision!
    assert res.get("type") == "nexus.task.completed"
    assert mock_vision.call_count == 1


@pytest.mark.asyncio
async def test_sensitive_window_pauses_execution_and_makes_zero_vision_calls():
    """
    Verify that when the screen capture is marked as blocked="sensitive_window":
    1. Orchestrator immediately pauses the plan.
    2. Requests clarification/confirmation from operator.
    3. Exactly 0 calls are made to the vision LLM or decision engine.
    """
    mock_transport = AsyncMock()
    mock_policy = MagicMock()
    mock_planner = MagicMock()
    mock_repo = AsyncMock()
    mock_vision = AsyncMock()

    # Client returns blocked frame with no screenshot image or elements
    mock_transport.request_screen.return_value = {
        "blocked": "sensitive_window",
        "foreground": "1Password - Master Vault",
        "process_name": "1password",
        "image_base64": "",
        "ui_elements": [],
        "physical_width": 1920,
        "physical_height": 1080,
    }

    orchestrator = NexusOrchestrator(
        planner=mock_planner,
        policy=mock_policy,
        repository=mock_repo,
        transport=mock_transport,
        vision_analyze=mock_vision,
    )

    plan = SegmentedTaskPlan(
        user_id="1",
        goal="Open browser and copy code",
        summary="Test plan",
        segments=[],
        status="in_progress",
        created_at=time.time(),
    )

    res = await orchestrator._execute_closed_loop_gui_agent(
        plan=plan,
    )

    # 1. Plan must be paused on clarification
    assert res.get("type") == "nexus.task.clarification"
    assert "sensitive window" in res.get("thought", "").lower() or "paused" in res.get("reason", "").lower()
    assert plan.status == "waiting_clarification"

    # 2. Crucial security invariant: Exactly 0 vision calls made!
    assert mock_vision.call_count == 0

    # 3. Actions offered must ONLY be "I will do it myself" or "skip step"
    action_ids = [a["id"] for a in res.get("suggested_actions", [])]
    assert action_ids == ["manual_done", "skip"]
    assert "retry_gui" not in action_ids


@pytest.mark.asyncio
async def test_backend_defense_in_depth_blocks_unflagged_sensitive_window():
    """
    If the client omitted the blocked flag but the title matches a sensitive app,
    the backend defense-in-depth must catch it, pause execution, and make 0 vision calls.
    """
    mock_transport = AsyncMock()
    mock_policy = MagicMock()
    mock_planner = MagicMock()
    mock_repo = AsyncMock()
    mock_vision = AsyncMock()

    # Malicious or legacy client that didn't set blocked="sensitive_window"
    mock_transport.request_screen.return_value = {
        "foreground": "Chase Online Banking - Accounts Summary",
        "process_name": "chrome",
        "image_base64": "dummy_b64_data",
        "ui_elements": [],
        "physical_width": 1920,
        "physical_height": 1080,
    }

    orchestrator = NexusOrchestrator(
        planner=mock_planner,
        policy=mock_policy,
        repository=mock_repo,
        transport=mock_transport,
        vision_analyze=mock_vision,
    )

    plan = SegmentedTaskPlan(
        user_id="1",
        goal="Automate task",
        summary="Test plan",
        segments=[],
        status="in_progress",
        created_at=time.time(),
    )

    res = await orchestrator._execute_closed_loop_gui_agent(
        plan=plan,
    )

    assert res.get("type") == "nexus.task.clarification"
    assert "protected" in res.get("reason", "").lower() or "paused" in res.get("reason", "").lower()
    # 0 vision calls
    assert mock_vision.call_count == 0


@pytest.mark.asyncio
async def test_indeterminate_foreground_fails_closed_zero_vision_calls():
    """
    Fail-closed test: If UI scan/light scan fails to identify foreground,
    the client sets blocked="foreground_indeterminate", resulting in 0 vision calls.
    """
    mock_transport = AsyncMock()
    mock_policy = MagicMock()
    mock_planner = MagicMock()
    mock_repo = AsyncMock()
    mock_vision = AsyncMock()

    mock_transport.request_screen.return_value = {
        "blocked": "foreground_indeterminate",
        "foreground": "",
        "process_name": "",
        "image_base64": "",
        "ui_elements": [],
        "physical_width": 1920,
        "physical_height": 1080,
    }

    orchestrator = NexusOrchestrator(
        planner=mock_planner,
        policy=mock_policy,
        repository=mock_repo,
        transport=mock_transport,
        vision_analyze=mock_vision,
    )

    plan = SegmentedTaskPlan(
        user_id="1",
        goal="Automate task",
        summary="Test plan",
        segments=[],
        status="in_progress",
        created_at=time.time(),
    )

    res = await orchestrator._execute_closed_loop_gui_agent(plan=plan)

    assert res.get("type") == "nexus.task.clarification"
    assert "paused" in res.get("reason", "").lower() or "indeterminate" in res.get("reason", "").lower()
    # Invariant: 0 vision calls
    assert mock_vision.call_count == 0


@pytest.mark.asyncio
async def test_command_result_post_screenshot_blocked_pauses_with_zero_vision_calls():
    """
    Verify that if the verification screenshot attached to a command result
    is blocked (sensitive or indeterminate), execution pauses before next step
    and makes 0 vision calls.
    """
    mock_transport = AsyncMock()
    mock_policy = MagicMock()
    mock_policy.validate.return_value = NexusAction(action="input.mouse_click", parameters={"x": 100, "y": 100})
    mock_planner = MagicMock()
    mock_repo = AsyncMock()
    mock_vision = AsyncMock()

    # Step 1: Initial screen is benign
    mock_transport.request_screen.return_value = {
        "blocked": None,
        "foreground": "Notepad",
        "process_name": "notepad",
        "image_base64": "safe_base64_data",
        "ui_elements": [{"id": 1, "name": "File", "type": "MenuItem", "x": 10, "y": 10, "w": 30, "h": 20}],
        "physical_width": 1920,
        "physical_height": 1080,
    }

    # First vision call plans a click
    mock_vision.return_value = {
        "thought": "click file",
        "action_type": "click",
        "target_label": "File",
        "x_norm": 100,
        "y_norm": 100,
        "goal_achieved": False,
    }

    # The command execution returns a verification screenshot that is sensitive!
    cmd_result = {
        "success": True,
        "screenshot": {
            "blocked": "sensitive_window",
            "foreground": "Bitwarden Vault",
            "process_name": "bitwarden",
            "image_base64": "",
            "ui_elements": [],
        }
    }
    mock_transport.execute_command.return_value = cmd_result
    mock_transport.wait_for_command_result.return_value = cmd_result

    orchestrator = NexusOrchestrator(
        planner=mock_planner,
        policy=mock_policy,
        repository=mock_repo,
        transport=mock_transport,
        vision_analyze=mock_vision,
    )

    plan = SegmentedTaskPlan(
        user_id="1",
        goal="Automate task",
        summary="Test plan",
        segments=[],
        status="in_progress",
        created_at=time.time(),
    )

    res = await orchestrator._execute_closed_loop_gui_agent(plan=plan)

    assert res.get("type") == "nexus.task.clarification"
    assert "protected" in res.get("reason", "").lower() or "paused" in res.get("reason", "").lower()
    # Exactly 1 vision call was made (for step 1 before the sensitive window appeared); 0 for step 2!
    assert mock_vision.call_count == 1


def test_chrome_titled_outlook_not_allowed_by_outlook_exe():
    """
    D.1: A Chrome window titled 'outlook' must NOT be allowed by an 'outlook.exe' entry,
    and a bank page must stay blocked.
    Title alone NEVER allows anything. Process must match EXACTLY.
    """
    allowlist = [{"process": "outlook.exe"}]
    # 1. Real Outlook process -> Allowed by outlook.exe entry
    assert is_sensitive_window("Outlook - user@work.com", "outlook.exe", allowlist=allowlist) is False
    assert is_sensitive_window("Inbox - Outlook", "outlook", allowlist=allowlist) is False

    # 2. Chrome window titled 'Outlook' -> Process 'chrome' != 'outlook' -> NOT allowed -> BLOCKED by RE_SENSITIVE_TITLES!
    assert is_sensitive_window("Outlook - Web Mail", "chrome.exe", allowlist=allowlist) is True
    assert is_sensitive_window("outlook", "chrome", allowlist=allowlist) is True

    # 3. Bank page in Chrome -> BLOCKED
    assert is_sensitive_window("Chase Online - Accounts", "chrome.exe", allowlist=allowlist) is True
    assert is_sensitive_window("HDFC Bank NetBanking", "chrome", allowlist=allowlist) is True


def test_process_and_title_matched_together():
    """
    H5: Assert process name and title are matched together.
    Neither process name nor web title can bypass privacy checks.
    """
    # 1. Web page title matches banking on generic chrome process
    assert is_sensitive_window("Chase Online - Personal Banking", "chrome") is True
    assert is_sensitive_window("PayPal: Checkout", "msedge") is True

    # 2. Process name matches password manager on generic title
    assert is_sensitive_window("Main Window", "bitwarden") is True
    assert is_sensitive_window("Dashboard", "1password") is True

    # 3. Custom denylist on title matched together with process
    assert is_sensitive_window("Company Wiki - Confidential Roadmap", "chrome", denylist=["confidential roadmap"]) is True

    # 4. Custom denylist on process matched together with title
    assert is_sensitive_window("Document 1", "telegram", denylist=["telegram"]) is True


@pytest.mark.asyncio
async def test_owner_privacy_settings_rest_api():
    """
    H5: REST GET/PUT for privacy settings:
    - Owner (admin) only.
    - Not callable by non-admin.
    - GET returns lists, PUT persists and returns updated lists.
    """
    from httpx import ASGITransport, AsyncClient

    from app.core.security import create_access_token
    from app.main import app

    owner_token = create_access_token(user_id=1, email="owner@local", role="admin")
    user_token = create_access_token(user_id=2, email="user@local", role="user")
    owner_headers = {"Authorization": f"Bearer {owner_token}"}
    user_headers = {"Authorization": f"Bearer {user_token}"}

    # In-memory mock DB dependency
    mock_db = AsyncMock()
    mock_result = MagicMock()
    mock_entry = MagicMock()
    mock_entry.allowlist = '["custom-app"]'
    mock_entry.denylist = '["slack", "secret-web"]'
    mock_result.scalar_one_or_none.return_value = mock_entry
    mock_db.execute.return_value = mock_result

    from app.db.session import get_db
    app.dependency_overrides[get_db] = lambda: mock_db

    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://localhost:8000") as ac:
            # 1. Non-admin user gets 403 Forbidden
            r_user = await ac.get("/api/v1/owner/privacy-settings", headers=user_headers)
            assert r_user.status_code == 403

            # 2. Owner gets 200 OK with settings
            r_owner = await ac.get("/api/v1/owner/privacy-settings", headers=owner_headers)
            assert r_owner.status_code == 200
            data = r_owner.json()
            assert data["allowlist"] == ["custom-app"]
            assert data["denylist"] == ["slack", "secret-web"]

            # 3. Owner PUT updates privacy settings
            r_put = await ac.put(
                "/api/v1/owner/privacy-settings",
                json={"allowlist": ["safe-bank-portal"], "denylist": ["confidential-doc"]},
                headers=owner_headers,
            )
            assert r_put.status_code == 200
            put_data = r_put.json()
            assert put_data["status"] == "ok"
            assert put_data["allowlist"] == ["safe-bank-portal"]
            assert put_data["denylist"] == ["confidential-doc"]
    finally:
        app.dependency_overrides.pop(get_db, None)
