"""Regression tests for real contact greeting delivery, email.send tool, and zero fake telemetry completions."""

from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.api.deps import get_db
from app.core.security import create_access_token
from app.main import app
from app.nexus.application.orchestrator import NexusOrchestrator
from app.nexus.application.policy import NexusPolicyError, NexusPolicyService
from app.nexus.application.registry import build_default_registry
from app.nexus.domain.actions import NexusAction
from app.nexus.infrastructure.workflow_memory_store import WorkflowMemoryStore
from app.services.contact_greeting_service import (
    build_greeting_content,
    mask_email,
    mask_phone,
    send_direct_email,
    send_greeting_for_contact,
)


def _fake_repo() -> MagicMock:
    repo = MagicMock()
    repo.save_plan = AsyncMock()
    repo.get_plan = AsyncMock(return_value=None)
    repo.save_command = AsyncMock()
    repo.update_command = AsyncMock()
    repo.create_confirmation = AsyncMock()
    return repo


def _fake_transport() -> MagicMock:
    transport = MagicMock()
    transport.send_to_user = AsyncMock()
    return transport


def test_registry_and_policy_include_email_and_contacts_tools() -> None:
    registry = build_default_registry()
    policy = NexusPolicyService(registry)

    assert registry.exists("email.send")
    assert registry.exists("contacts.lookup")
    assert registry.exists("contacts.send_greeting")

    # External email/greeting requires confirmation by default
    act_email = policy.validate(
        NexusAction(
            action="email.send",
            parameters={"to": "friend@example.com", "subject": "Hi", "body": "Hello there"},
        )
    )
    assert act_email.requires_confirmation is True

    act_greet = policy.validate(
        NexusAction(
            action="contacts.send_greeting",
            parameters={"contact_name": "Rajendra", "channel": "email", "message": "Happy Birthday!"},
        )
    )
    assert act_greet.requires_confirmation is True

    with pytest.raises(NexusPolicyError):
        policy.validate(NexusAction(action="email.send", parameters={"to": "bad-email", "subject": "x", "body": "y"}))

    with pytest.raises(NexusPolicyError):
        policy.validate(NexusAction(action="contacts.send_greeting", parameters={"channel": "email"}))


@pytest.mark.asyncio
async def test_greeting_never_fakes_telemetry_completion_and_completes_on_email_clarification(tmp_path, caplog) -> None:
    registry = build_default_registry()
    policy = NexusPolicyService(registry)
    mock_planner = MagicMock()
    mock_planner.plan = AsyncMock(return_value=None)
    repo = _fake_repo()
    transport = _fake_transport()
    mem = WorkflowMemoryStore(storage_path=tmp_path / "wf.json")

    orch = NexusOrchestrator(
        planner=mock_planner,
        policy=policy,
        repository=repo,
        transport=transport,
        workflow_memory=mem,
    )

    sample_contact = {
        "id": 10,
        "name": "Rajendra",
        "relationship": "Friend",
        "primary_email": "raxion.secret.canary@example.com",
        "phone": "9760306051",
        "has_email": True,
        "has_phone": True,
        "email_masked": mask_email("raxion.secret.canary@example.com"),
        "phone_masked": mask_phone("9760306051"),
        "dates": [{"date_type": "birthday", "date_value": "2007-12-18", "label": None}],
    }

    with patch("app.services.contact_greeting_service.find_owner_contacts", AsyncMock(return_value=[sample_contact])):
        with caplog.at_level(logging.INFO):
            res = await orch.plan_and_execute_task(
                user_id="2",
                query="Happy birthday Rajendra! Wishing you a wonderful day filled with joy.",
            )

    # CRITICAL FIX: Must ask for clarification cleanly, NEVER run system.info telemetry & say "Completed: Kaam over!"
    assert res["type"] == "nexus.task.clarification"
    assert "Nothing has been sent yet" in res["question"]
    action_ids = [a["id"] for a in res["suggested_actions"]]
    assert "send_greeting_email" in action_ids
    assert "send_greeting_whatsapp" in action_ids
    assert "cancel" in action_ids
    # Raw PII must never be placed in suggested actions / Redis plan
    assert "raxion.secret.canary@example.com" not in str(res)
    assert "9760306051" not in str(res)
    saved_plan_dict = repo.save_plan.call_args.args[1]
    assert "raxion.secret.canary@example.com" not in str(saved_plan_dict)

    # Now operator confirms sending via Email in clarification reply -> sends real email via EmailService
    mock_email_svc = MagicMock()
    mock_email_svc.send_template = AsyncMock()  # every mail goes through the HTML template
    fake_session = MagicMock()
    fake_session.add = MagicMock()
    fake_session.commit = AsyncMock()

    async def _fake_exec_greeting(**kwargs):
        return await send_greeting_for_contact(
            user_id=kwargs["user_id"],
            contact_id=kwargs.get("contact_id"),
            contact_name=kwargs.get("contact_name"),
            channel=kwargs.get("channel", "email"),
            date_type=kwargs.get("date_type", "birthday"),
            message=kwargs.get("message"),
            subject=kwargs.get("subject"),
            session=fake_session,
            email_service=mock_email_svc,
        )

    registry.register_handler("contacts.send_greeting", _fake_exec_greeting)

    with patch("app.services.contact_greeting_service.find_owner_contacts", AsyncMock(return_value=[sample_contact])):
        with caplog.at_level(logging.INFO):
            completed = await orch.provide_task_clarification(
                user_id="2",
                plan_id=res["plan_id"],
                clarification_answers={"action": "send_greeting_email"},
            )

    assert completed["type"] == "nexus.task.completed"
    mock_email_svc.send_template.assert_awaited_once()
    send_kw = mock_email_svc.send_template.call_args.kwargs
    assert send_kw["to"] == "raxion.secret.canary@example.com"
    assert "Happy Birthday, Rajendra!" == send_kw["subject"]
    assert any("Happy birthday Rajendra!" in line for line in send_kw["body_lines"])
    assert "ULTRON" in send_kw["body_lines"][-1]  # says who sent it (services/on_behalf.py)
    # Zero PII in logs during email greeting dispatch
    assert "raxion.secret.canary@example.com" not in caplog.text


@pytest.mark.asyncio
async def test_unclear_non_telemetry_prompt_asks_clarification_while_telemetry_runs_system_info(tmp_path) -> None:
    registry = build_default_registry()
    policy = NexusPolicyService(registry)
    mock_planner = MagicMock()
    mock_planner.plan = AsyncMock(return_value=None)
    mem = WorkflowMemoryStore(storage_path=tmp_path / "wf.json")

    orch = NexusOrchestrator(
        planner=mock_planner,
        policy=policy,
        repository=_fake_repo(),
        transport=_fake_transport(),
        workflow_memory=mem,
    )

    with patch("app.services.contact_greeting_service.find_owner_contacts", AsyncMock(return_value=[])):
        unclear = await orch.plan_and_execute_task(
            user_id="2",
            query="Random statement without a command",
        )
    assert unclear["type"] == "nexus.task.clarification"
    assert "nothing was sent or executed" in unclear["question"]

    # Telemetry now comes from the desktop client, not a fixed placeholder.
    orch.transport.wait_for_command_result = AsyncMock(
        return_value={"success": True, "data": {"output": "CPU: 5% in use"}}
    )
    telemetry = await orch.plan_and_execute_task(
        user_id="2",
        query="check current CPU and memory usage telemetry",
    )
    assert telemetry["type"] == "nexus.task.completed"
    assert telemetry["plan"]["segments"][0]["action"]["action"] == "system.info"


@pytest.mark.asyncio
async def test_failed_email_tool_reports_failed_never_completed(tmp_path) -> None:
    registry = build_default_registry()
    registry.register_handler(
        "email.send",
        AsyncMock(return_value={"ok": False, "sent": False, "error": "SMTP auth failed"}),
    )
    policy = NexusPolicyService(registry)
    mock_planner = MagicMock()
    mock_planner.plan = AsyncMock(
        return_value=NexusAction(
            action="email.send",
            parameters={"to": "user@example.com", "subject": "Hi", "body": "Body"},
            execution_mode="cli",
        )
    )
    mem = WorkflowMemoryStore(storage_path=tmp_path / "wf.json")
    orch = NexusOrchestrator(
        planner=mock_planner,
        policy=policy,
        repository=_fake_repo(),
        transport=_fake_transport(),
        workflow_memory=mem,
    )

    wait_res = await orch.plan_and_execute_task(user_id="2", query="send email to user@example.com")
    assert wait_res["type"] == "nexus.task.waiting_confirmation"

    res = await orch.confirm_task_segment(
        user_id="2",
        plan_id=wait_res["plan_id"],
        segment_id=wait_res["segment_id"],
        approved=True,
    )
    assert res["type"] == "nexus.task.failed"
    assert "SMTP auth failed" in res["error"]


@pytest.mark.asyncio
async def test_contacts_send_greeting_api_endpoint_email_whatsapp_and_errors() -> None:
    owner_token = create_access_token(user_id=2, email="owner@local.dev", role="admin")
    headers = {
        "Authorization": f"Bearer {owner_token}",
        "Origin": "http://localhost:1420",
        "Host": "localhost:8000",
    }

    fake_db = MagicMock()

    async def _override_db():
        yield fake_db

    app.dependency_overrides[get_db] = _override_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://localhost:8000") as client:
            with patch(
                "app.services.contact_greeting_service.send_greeting_for_contact",
                AsyncMock(
                    return_value={
                        "ok": True,
                        "sent": True,
                        "channel": "email",
                        "provider": "smtp",
                        "contact_id": 10,
                        "to_masked": "ra***@gmail.com",
                        "subject": "Happy Birthday, Rajendra!",
                        "summary": "Birthday/greeting email actually sent to Rajendra (ra***@gmail.com) via smtp.",
                    }
                ),
            ):
                r_ok = await client.post(
                    "/api/v1/contacts/10/send-greeting",
                    headers=headers,
                    json={"channel": "email", "date_type": "birthday", "message": "Happy Birthday Rajendra!"},
                )
            assert r_ok.status_code == 200
            body = r_ok.json()
            assert body["sent"] is True
            assert body["channel"] == "email"
            assert body["to_masked"] == "ra***@gmail.com"

            # Negative: missing contact email returns 400
            with patch(
                "app.services.contact_greeting_service.send_greeting_for_contact",
                AsyncMock(return_value={"ok": False, "sent": False, "error": "No email saved"}),
            ):
                r_bad = await client.post(
                    "/api/v1/contacts/10/send-greeting",
                    headers=headers,
                    json={"channel": "email", "date_type": "birthday"},
                )
            assert r_bad.status_code == 400
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_send_direct_email_validation_and_helpers() -> None:
    bad = await send_direct_email(to_email="invalid", subject="Hi", body="Test")
    assert bad["ok"] is False and bad["sent"] is False

    subj, body = build_greeting_content("Rajendra", date_type="birthday")
    assert subj == "Happy Birthday, Rajendra!"
    assert "Happy birthday Rajendra!" in body


@pytest.mark.asyncio
async def test_react_loop_never_fakes_completed_when_max_steps_reached_or_all_failed(tmp_path) -> None:
    import json
    from app.nexus.application.planner import NexusPlanner

    registry = build_default_registry()
    policy = NexusPolicyService(registry)
    wf = WorkflowMemoryStore(storage_path=tmp_path / "wf.json")

    async def always_continue_llm(_sys: str, _usr: str) -> str:
        return json.dumps({
            "thought": "Trying to open WhatsApp",
            "strategy": "cli",
            "action": "app.open",
            "parameters": {"app": "WhatsApp"},
            "done": False,
        })

    async def failing_step(_act: str, _params: dict, _strat: str):
        return {"ok": False, "error": "WhatsApp is not installed"}

    orch = NexusOrchestrator(
        planner=NexusPlanner(llm_generate=always_continue_llm, registry=registry),
        policy=policy,
        repository=_fake_repo(),
        transport=_fake_transport(),
        workflow_memory=wf,
    )

    res = await orch.execute_react_loop(
        user_id="2",
        goal="Open WhatsApp and message Rajendra",
        max_steps=3,
        step_executor=failing_step,
        _from_planner=True,
    )
    assert res["type"] == "nexus.task.failed"
    assert res["status"] == "failed"
    assert "Kaam poora nahi hua" in res["summary"]
    assert "Completed 3 ReAct step(s)" not in res["summary"]
    assert res.get("recorded_macro_id") is None

    # Premature done=True after failed step must also return failed
    turns = iter([
        json.dumps({"thought": "Open app", "strategy": "cli", "action": "app.open", "parameters": {"app": "WhatsApp"}, "done": False}),
        json.dumps({"thought": "Pretend done", "strategy": "cli", "done": True, "final_answer": "Sent!"}),
    ])

    async def premature_done_llm(_sys: str, _usr: str) -> str:
        return next(turns)

    orch2 = NexusOrchestrator(
        planner=NexusPlanner(llm_generate=premature_done_llm, registry=registry),
        policy=policy,
        repository=_fake_repo(),
        transport=_fake_transport(),
        workflow_memory=wf,
    )
    res2 = await orch2.execute_react_loop(
        user_id="2",
        goal="Open WhatsApp and send greeting",
        max_steps=4,
        step_executor=failing_step,
        _from_planner=True,
    )
    assert res2["type"] == "nexus.task.failed"
    assert res2["status"] == "failed"


@pytest.mark.asyncio
async def test_react_loop_verifies_app_open_subtask_and_injects_pivot_directive(tmp_path) -> None:
    import json
    from app.nexus.application.planner import NexusPlanner

    registry = build_default_registry()
    policy = NexusPolicyService(registry)
    wf = WorkflowMemoryStore(storage_path=tmp_path / "wf.json")
    seen_prompts: list[str] = []

    turns = iter([
        json.dumps({"thought": "Open WhatsApp", "strategy": "cli", "action": "app.open", "parameters": {"app": "WhatsApp"}, "done": False}),
        json.dumps({"thought": "Pivot to WhatsApp Web", "strategy": "web", "action": "browser.open_url", "parameters": {"url": "https://web.whatsapp.com"}, "done": False}),
        json.dumps({"thought": "Opened WhatsApp Web", "strategy": "web", "done": True, "final_answer": "Opened WhatsApp Web."}),
    ])

    async def pivot_llm(_sys: str, usr: str) -> str:
        seen_prompts.append(usr)
        return next(turns)

    orch = NexusOrchestrator(
        planner=NexusPlanner(llm_generate=pivot_llm, registry=registry),
        policy=policy,
        repository=_fake_repo(),
        transport=_fake_transport(),
        workflow_memory=wf,
    )
    orch.create_command_for_action = AsyncMock(return_value=SimpleNamespace(id="cmd-1"))
    orch.transport.wait_for_command_result = AsyncMock(
        side_effect=[
            {"success": False, "error": "Application 'WhatsApp' not found"},
            {"success": True, "data": {"url": "https://web.whatsapp.com"}},
        ]
    )

    with patch("app.nexus.infrastructure.windows_background.get_foreground_app_name", return_value="chrome.exe"):
        res = await orch.execute_react_loop(
            user_id="2",
            # Only opening is asked: a "send message" goal must not pass on opening alone.
            goal="Open WhatsApp",
            max_steps=4,
            _from_planner=True,
        )

    assert res["type"] == "nexus.task.completed"
    assert res["steps"][0]["verified"] is False
    assert any("SUB-TASK VERIFICATION FAILED" in p for p in seen_prompts[1:])


@pytest.mark.asyncio
async def test_fast_stt_falls_back_on_no_speech_error_instead_of_aborting() -> None:
    from app.core.exceptions import NoSpeechDetectedError
    from app.providers.speech.fast_stt_provider import FastHybridSTTProvider
    from app.services.model_router_service import ModelChainEntry

    stt = FastHybridSTTProvider()
    stt.groq_api_key = "gsk_test_key"

    chain = [
        ModelChainEntry(id="dg", provider="deepgram", model="nova-3", label="deepgram/nova-3", timeout_seconds=5.0),
        ModelChainEntry(id="gw", provider="groq_whisper", model="whisper-large-v3-turbo", label="groq_whisper/whisper-large-v3-turbo", timeout_seconds=5.0),
    ]
    fake_router = MagicMock()
    fake_router.get_chain.return_value = chain

    fake_dg = MagicMock()
    fake_dg.transcribe = AsyncMock(side_effect=NoSpeechDetectedError("empty"))

    with (
        patch("app.providers.speech.fast_stt_provider.get_model_router_service", return_value=fake_router),
        patch("app.providers.speech.fast_stt_provider.DeepgramSTTProvider", return_value=fake_dg),
        patch("app.providers.speech.fast_stt_provider.emit_fallback_notice", AsyncMock()),
        patch.object(stt, "_transcribe_groq_sync", return_value={"transcript": "hey ultron open notepad", "confidence": 0.95}),
    ):
        res = await stt.transcribe(b"RIFF\x00\x00\x00\x00WAVEfmt ", filename="wake.wav")

    assert res["transcript"] == "hey ultron open notepad"


@pytest.mark.asyncio
async def test_hinglish_task_normalized_to_english_and_routed_to_react() -> None:
    from app.nexus.application.orchestrator import (
        NexusOrchestrator,
        _deterministic_hinglish_to_english,
        _normalize_task_query_to_english,
    )

    hinglish = (
        "ek kaam kro phle youtube mai dilkashi gaana play kro uske baad mujhe vs code mai "
        "kuch kaam krna hai to use open kr dena or ek notepad mai vs code open ho gya hai ye likh dena"
    )
    assert NexusOrchestrator.is_compound_cross_app_goal(hinglish) is True

    fallback_en = _deterministic_hinglish_to_english(hinglish)
    assert "first" in fallback_en.lower()
    assert "and then" in fallback_en.lower()
    assert "open" in fallback_en.lower()
    assert "write" in fallback_en.lower()

    with patch("app.utils.translation_helper.translation_service.translate", AsyncMock(return_value="First play dilkashi song on YouTube, then open VS Code, and write 'VS Code is open' in Notepad.")):
        en = await _normalize_task_query_to_english(hinglish)
    assert "YouTube" in en and "VS Code" in en and "Notepad" in en





def test_contact_lookup_alone_is_not_proof_that_an_email_was_sent() -> None:
    from app.nexus.application.orchestrator import _missing_evidence

    goal = "Rahul ko email bhejo ki meeting 5 baje hai"
    assert _missing_evidence(goal, [{"action": "contacts.lookup"}]) == "sending"
    assert _missing_evidence(goal, [{"action": "contacts.lookup"}, {"action": "contacts.send_greeting"}]) is None
    assert _missing_evidence(goal, [{"action": "email.send"}]) is None


def test_greeting_audit_uses_an_allowed_action_and_never_raises():
    """client.memory_audit_logs only allows READ / WRITE / DELETE; a refused audit row must not undo a sent mail."""
    import asyncio
    from unittest.mock import AsyncMock, MagicMock

    from app.services.contact_greeting_service import _audit_greeting_email

    session = MagicMock()
    session.commit = AsyncMock(side_effect=RuntimeError("IntegrityError"))
    session.rollback = AsyncMock()
    asyncio.run(_audit_greeting_email(10, session))  # no exception
    row = session.add.call_args[0][0]
    assert row.action in {"READ", "WRITE", "DELETE"}
    assert row.entity == "greeting_email"
    session.rollback.assert_awaited_once()
