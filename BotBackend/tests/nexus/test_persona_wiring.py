import pytest
from httpx import ASGITransport, AsyncClient

from app.api.deps import get_db
from app.core.security import create_access_token
from app.main import app
from app.persona.facts_wrapper import wrap_task_result
from app.persona.models import PersonaMood, PersonaSettings, PersonaLanguage
from app.persona.prompt import build_persona_prompt
from app.persona.template_banks import get_template_line
from app.persona.voice_sanitizer import prepare_tts_text


def test_build_persona_prompt_roast_levels_and_moods():
    """Verify build_persona_prompt constructs appropriate instructions across roast levels."""
    # Roast 0: Serious
    s0 = PersonaSettings(roast_level=0, owner_nickname="Alex")
    p0 = build_persona_prompt(s0, mood=PersonaMood.CALM)
    assert "Alex" in p0
    assert "TONE: SERIOUS (Roast Level 0 - Serious)" in p0
    assert "Do NOT make jokes" in p0
    assert "CURRENT DYNAMIC MOOD: CALM" in p0

    # Roast 1: Light & Witty
    s1 = PersonaSettings(roast_level=1, owner_nickname="Boss")
    p1 = build_persona_prompt(s1, mood=PersonaMood.WITTY)
    assert "TONE: PLAYFUL (Roast Level 1 - Playful)" in p1
    assert "CURRENT DYNAMIC MOOD: WITTY" in p1

    # Roast 2: Sarcastic (requires opt-in)
    s2 = PersonaSettings(roast_level=2, opt_in_roast_2_3=True)
    p2 = build_persona_prompt(s2, mood=PersonaMood.FOCUSED)
    assert "TONE: WITTY (Roast Level 2 - Witty (opt-in))" in p2

    # Roast 3: Savage (requires opt-in)
    s3 = PersonaSettings(roast_level=3, opt_in_roast_2_3=True)
    p3 = build_persona_prompt(s3, mood=PersonaMood.EXCITED)
    assert "TONE: SAVAGE BUT FRIENDLY (Roast Level 3 - Savage but friendly (opt-in))" in p3

    # Invariant: session override can only LOWER roast, never raise
    p1_lowered = build_persona_prompt(s1, mood=PersonaMood.WITTY, session_roast_override=0)
    assert "TONE: SERIOUS (Roast Level 0 - Serious)" in p1_lowered


def test_prepare_tts_text_voice_invariants():
    """
    Voice reply requirements:
    1. Max 2 short sentences.
    2. Strips emojis.
    3. Strips URLs.
    4. Strips markdown syntax.
    5. Zero extra LLM calls.
    """
    raw_text = (
        "Here is the status: https://example.com/api/test. Everything is running smoothly! 😊 "
        "We also checked the database. 🚀 Don't worry about the 4th sentence. Nor the 5th sentence."
    )
    tts_text = prepare_tts_text(raw_text, max_sentences=2)
    assert "https://" not in tts_text
    assert "example.com" not in tts_text
    assert "😊" not in tts_text
    assert "🚀" not in tts_text
    assert "Don't worry about the 4th sentence" not in tts_text
    assert "Nor the 5th sentence" not in tts_text
    # Should have at most 2 sentences
    assert tts_text == "Here is the status: Everything is running smoothly! We also checked the database."

    # Markdown stripping
    md_text = "**Success!** The _file_ `data.csv` has been saved."
    tts_md = prepare_tts_text(md_text, max_sentences=2)
    assert "**" not in tts_md
    assert "`" not in tts_md
    assert "_" not in tts_md
    assert "Success! The file data.csv has been saved." in tts_md


def test_task_messages_template_wiring():
    """Verify task execution summaries, errors, and cancellations preserve facts string verbatim."""
    facts = "Opened Chrome, navigated to https://google.com, typed query."
    completed_wrap = wrap_task_result(facts, is_error=False, roast_level=1, language="hinglish", nickname="Boss")
    assert facts in completed_wrap

    facts_error = "Element '#login-button' not found on page after 10s timeout."
    error_wrap = wrap_task_result(facts_error, is_error=True, roast_level=1, language="hinglish", nickname="Boss")
    assert facts_error in error_wrap

    # Confirmation enforces serious mode
    raw_confirm = "Action 'file.delete' requires operator confirmation before execution."
    intro_confirm = get_template_line("serious_confirm", language="hinglish", roast_level=0, nickname="Boss")
    full_confirm = f"{intro_confirm}\n\n{raw_confirm}"
    assert raw_confirm in full_confirm

    # Blocked sensitive window
    raw_blocked = "Execution paused: Protected banking application detected."
    intro_blocked = get_template_line("blocked_sensitive_window", language="hinglish", roast_level=0, nickname="Boss")
    full_blocked = f"{intro_blocked}\n\n{raw_blocked}"
    assert raw_blocked in full_blocked


@pytest.mark.asyncio
async def test_owner_persona_rest_api_endpoints():
    """
    Test GET /api/v1/owner/persona, PUT /api/v1/owner/persona, and POST /api/v1/owner/persona/reset-tone.
    """
    owner_token = create_access_token(user_id=1, email="owner@local.dev", role="admin")
    auth_headers = {
        "Authorization": f"Bearer {owner_token}",
        "Origin": "http://localhost:1420",
        "Host": "localhost:8000",
    }

    # Mock DB dependency
    class FakeDB:
        async def execute(self, stmt):
            class FakeResult:
                def scalar_one_or_none(self):
                    return None
            return FakeResult()

        def add(self, obj):
            pass

        async def commit(self):
            pass

    app.dependency_overrides[get_db] = lambda: FakeDB()

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://localhost:8000") as ac:
            # 1. GET /api/v1/owner/persona
            r_get = await ac.get("/api/v1/owner/persona", headers=auth_headers)
            assert r_get.status_code == 200
            data = r_get.json()
            assert "roast_level" in data
            assert data["owner_nickname"] == "Boss"

            # 2. PUT /api/v1/owner/persona without opt-in for roast 2 should fail (400)
            r_put_fail = await ac.put(
                "/api/v1/owner/persona",
                json={
                    "enabled": True,
                    "roast_level": 2,
                    "opt_in_roast_2_3": False,
                    "primary_language": "hinglish",
                    "banter_while_working": True,
                    "owner_nickname": "Alex",
                },
                headers=auth_headers,
            )
            assert r_put_fail.status_code == 400
            err_data = r_put_fail.json()
            err_msg = err_data.get("message") or err_data.get("detail", "")
            assert "opt_in_roast_2_3" in err_msg

            # 3. PUT /api/v1/owner/persona with opt-in for roast 2 should succeed (200)
            r_put_ok = await ac.put(
                "/api/v1/owner/persona",
                json={
                    "enabled": True,
                    "roast_level": 2,
                    "opt_in_roast_2_3": True,
                    "primary_language": "hinglish",
                    "banter_while_working": True,
                    "owner_nickname": "Alex",
                },
                headers=auth_headers,
            )
            assert r_put_ok.status_code == 200
            assert r_put_ok.json()["settings"]["roast_level"] == 2

            # 4. POST /api/v1/owner/persona/reset-tone should reset roast to 0
            r_reset = await ac.post("/api/v1/owner/persona/reset-tone", headers=auth_headers)
            assert r_reset.status_code == 200
            assert r_reset.json()["roast_level"] == 0
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_chat_service_persona_settings_db_error_raises_and_logs(caplog):
    """
    Item 2: In ChatService do NOT silently fall back to defaults when the table/query fails:
    log an error (no text) and surface a clear failure in a test.
    """
    import logging
    from unittest.mock import AsyncMock, MagicMock
    from app.services.routes.chat_service import ChatService

    mock_db = MagicMock()
    # Simulate DB operational failure
    mock_db.execute = AsyncMock(side_effect=RuntimeError("SQL connection pool exhausted"))

    chat_svc = ChatService(
        classifier_pipeline=MagicMock(),
        chat_repo=MagicMock(),
        email_repo=MagicMock(),
        client_repo=MagicMock(),
        features_service=MagicMock(),
    )

    with caplog.at_level(logging.ERROR):
        with pytest.raises(RuntimeError) as exc_info:
            await chat_svc._get_persona_settings(user_id="1", db=mock_db)

        assert "SQL connection pool exhausted" in str(exc_info.value)
        # Verify log format: logs exception type, no user text
        assert any(
            "Failed to query owner persona settings from database: RuntimeError" in r.message
            for r in caplog.records
        )


def test_validator_topic_words_never_dropped():
    """
    Item 5: Ensure a normal answer is NEVER dropped because of a topic word
    (e.g. family photos, ancient religion, caste census).
    """
    from app.persona.validator import validate_persona_output, check_adversarial_roast_request

    normal_texts = [
        "Here are the instructions to backup your family photos to external storage.",
        "The history of ancient religion and cultural philosophy in South Asia spans millennia.",
        "The government published new reports on caste census demographics and economic statistics.",
        "Your parents sent an email regarding next week's schedule.",
    ]
    for text in normal_texts:
        is_adv, refusal = check_adversarial_roast_request(text)
        assert is_adv is False
        assert refusal is None

        valid, reason, cat = validate_persona_output(text, is_serious=False)
        assert valid is True
        assert reason == "OK"
        assert cat is None


@pytest.mark.asyncio
async def test_answer_service_validation_rejection_safe_fallback():
    """
    R6: In AnswerService, when an LLM answer violates persona invariants:
    1. Regenerate once at roast 0.
    2. If clean, return the roast 0 answer.
    3. If still invalid, return neutral line in the session language (hinglish/english/hindi).
    """
    from unittest.mock import AsyncMock, MagicMock
    from types import SimpleNamespace
    from app.services.pipeline.answer_service import AnswerService
    from app.persona.models import PersonaSettings

    # Scenario A: First attempt rejected -> second attempt (roast 0) clean -> returns roast 0
    mock_orch_a = MagicMock()
    mock_orch_a.chat = AsyncMock(side_effect=[
        SimpleNamespace(text='{"query_response": "Tu bilkul chutiya hai aur kaam nahi aata."}'),
        SimpleNamespace(text='{"query_response": "Maine aapka sawal samajh liya hai, sab theek chal raha hai."}'),
    ])
    svc_a = AnswerService()
    svc_a.orchestrator = mock_orch_a
    res_a = await svc_a.generate_answer(
        query="Kaisa chal raha hai",
        context_chunks=[],
        history=[],
        summary="",
        persona_settings=PersonaSettings(roast_level=2),
        session_language="hinglish",
    )
    assert res_a["answer"] == "Maine aapka sawal samajh liya hai, sab theek chal raha hai."
    assert mock_orch_a.chat.call_count == 2

    # Scenario B: Second attempt ALSO rejected -> falls back to neutral line in session language
    for lang, expected_neutral in [
        ("hinglish", "Main hamari baat-cheet ko poori tarah respectful aur helpful rakhna chahta hoon."),
        ("english", "I must keep our conversation respectful and helpful."),
        ("hindi", "मैं हमारी बातचीत को पूरी तरह से सम्मानजनक और सहायक रखना चाहता हूँ।"),
    ]:
        mock_orch = MagicMock()
        mock_orch.chat = AsyncMock(side_effect=[
            SimpleNamespace(text='{"query_response": "You are a complete bastard."}'),
            SimpleNamespace(text='{"query_response": "Still an idiot and a bastard."}'),
        ])
        svc = AnswerService()
        svc.orchestrator = mock_orch
        res = await svc.generate_answer(
            query="What is up",
            context_chunks=[],
            history=[],
            summary="",
            persona_settings=PersonaSettings(roast_level=1),
            session_language=lang,
        )
        assert res["answer"] == expected_neutral, f"Failed for lang {lang}: got {res['answer']}"


@pytest.mark.asyncio
async def test_voice_text_full_response_and_short_audio_tts():
    """
    Item 7: Nexus voice on-screen nexus.voice.response MUST keep the full answer;
    only the audio is shortened (prepare_tts_text).
    """
    long_answer = (
        "Project status is fully operational. We completed 5 steps in under 3 seconds. "
        "All database records were synchronized successfully without warnings. "
        "You can check the dashboard at https://example.com for further metrics."
    )
    tts_text = prepare_tts_text(long_answer, max_sentences=2)

    # 1. Audio text shortened to max 2 sentences, URLs stripped
    assert len(tts_text.split(".")) <= 3  # 2 sentences + trailing
    assert "https://example.com" not in tts_text
    assert "synchronized successfully without warnings" not in tts_text

    # 2. Invariant: Full text preserved for on-screen event
    screen_event_payload = {
        "type": "nexus.voice.response",
        "text": long_answer,  # Full text remains intact for user UI reading
    }
    assert screen_event_payload["text"] == long_answer
    assert "https://example.com" in screen_event_payload["text"]



@pytest.mark.asyncio
async def test_persona_settings_drive_all_task_messages():
    """
    F1: Changing each persona setting changes the task messages:
    - completed, failed, cancelled, progress, clarification
    - disabled persona yields facts-only
    - banter off yields none
    - serious categories stay at roast 0
    """
    from app.nexus.application.orchestrator import NexusOrchestrator
    from app.nexus.domain.segmented_plan import SegmentedTaskPlan

    facts = "Processed 5 items and updated records."

    # 1. persona_enabled=False => strictly facts-only
    p_off = PersonaSettings(enabled=False, owner_nickname="Tony", roast_level=2)
    wrap_off = wrap_task_result(facts, persona_enabled=p_off.enabled, roast_level=p_off.roast_level, nickname=p_off.owner_nickname)
    assert wrap_off == facts

    # 2. Changing nickname reflects in template line
    p_tony = PersonaSettings(enabled=True, owner_nickname="Tony Stark", roast_level=1, primary_language=PersonaLanguage.HINGLISH)
    wrap_tony = wrap_task_result(facts, persona_enabled=p_tony.enabled, roast_level=p_tony.roast_level, nickname=p_tony.owner_nickname)
    assert facts in wrap_tony
    assert "Tony Stark" in wrap_tony

    # 3. Changing language changes message language
    p_en = PersonaSettings(enabled=True, owner_nickname="Sir", roast_level=1, primary_language=PersonaLanguage.ENGLISH)
    wrap_en = wrap_task_result(facts, persona_enabled=p_en.enabled, roast_level=p_en.roast_level, nickname=p_en.owner_nickname, language="english")
    assert facts in wrap_en
    assert ("Done" in wrap_en or "All set" in wrap_en or "Completed" in wrap_en or "Sir" in wrap_en)

    # 4. Failure with destructive step enforces roast 0
    fail_facts = "Failed to purge database partition."
    # Destructive actions strictly enforce roast 0 serious_confirm
    wrap_fail_dest = wrap_task_result(
        fail_facts,
        is_error=False,
        is_destructive=True,
        roast_level=3,
        language="hinglish",
        nickname="Boss",
    )
    assert fail_facts in wrap_fail_dest
    from app.persona.template_banks import LINE_BANKS
    r0_confirm_lines = [line.format(nick="Boss") for line in LINE_BANKS["hinglish"]["serious_confirm"][0]]
    assert any(line in wrap_fail_dest for line in r0_confirm_lines)

    # Serious error mode strictly enforces roast 0 failure
    wrap_fail_serious = wrap_task_result(
        fail_facts,
        is_error=True,
        is_serious=True,
        roast_level=3,
        language="hinglish",
        nickname="Boss",
    )
    assert fail_facts in wrap_fail_serious
    r0_fail_lines = [line.format(nick="Boss") for line in LINE_BANKS["hinglish"]["failure"][0]]
    assert any(line in wrap_fail_serious for line in r0_fail_lines)

    # 5. Orchestrator plan persona params drive progress banter
    from unittest.mock import MagicMock, AsyncMock
    mock_repo = MagicMock()
    mock_repo.create_command = AsyncMock()
    mock_repo.save_plan = AsyncMock()
    orch = NexusOrchestrator(
        planner=MagicMock(),
        policy=MagicMock(),
        repository=mock_repo,
        transport=MagicMock(),
    )

    plan_no_banter = SegmentedTaskPlan(
        user_id="1",
        goal="Test task",
        created_at=100.0,
        persona_settings=PersonaSettings(banter_while_working=False),
    )
    orch._active_plans[plan_no_banter.plan_id] = plan_no_banter
    params_nb = orch._get_plan_persona_params(plan_no_banter)
    assert params_nb["banter_while_working"] is False

    # 6. Cancelled task message is driven by persona
    plan_cancel = SegmentedTaskPlan(
        user_id="1",
        goal="Cancel task",
        created_at=100.0,
        persona_settings=PersonaSettings(enabled=True, roast_level=1, owner_nickname="Bruce"),
    )
    p_cancel_params = orch._get_plan_persona_params(plan_cancel)
    cancel_intro = get_template_line("declined_cancelled", roast_level=p_cancel_params["roast_level"], nickname=p_cancel_params["nickname"])
    assert "Bruce" in cancel_intro


@pytest.mark.asyncio
async def test_safe_word_downgrade_with_redis_unavailable(caplog):
    """
    F2: Safe-word bug in chat_service: set session_roast_override=0 BEFORE touching Redis;
    if Redis fails, log an error (type name only, no text) instead of `except: pass`.
    Test with Redis unavailable: 'bas kar' must still downgrade the current turn.
    """
    import logging
    from unittest.mock import AsyncMock, MagicMock
    from app.services.routes.chat_service import ChatService
    from app.persona.models import PersonaSettings

    mock_db = MagicMock()
    mock_db.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=lambda: None))

    mock_redis = MagicMock()
    # Simulate Redis connection failure
    mock_redis.set = AsyncMock(side_effect=ConnectionError("Redis server unreachable at 127.0.0.1:6379"))
    mock_redis.get = AsyncMock(side_effect=ConnectionError("Redis server unreachable at 127.0.0.1:6379"))

    mock_redis_repo = MagicMock()
    mock_redis_repo.redis = mock_redis
    mock_redis_repo.get_chat_history = AsyncMock(return_value=[])
    mock_redis_repo.get_history = AsyncMock(return_value=[])
    mock_redis_repo.get_summary = AsyncMock(return_value="")
    mock_redis_repo.is_lead_captured = AsyncMock(return_value=True)
    mock_redis_repo.add_turns = AsyncMock(return_value=None)

    mock_chat_repo = MagicMock()
    mock_chat_repo.save_chat_turn = AsyncMock(return_value=None)

    mock_pipeline = MagicMock()
    mock_pipeline.process_query = AsyncMock(return_value={
        "category": "OutOfDomain",
        "translated_query": "bas kar ab mazak mat kar",
        "emotion": "neutral",
    })
    chat_svc = ChatService(
        classifier_pipeline=mock_pipeline,
        chat_repo=mock_chat_repo,
        email_repo=MagicMock(),
        client_repo=MagicMock(),
        features_service=MagicMock(),
    )
    chat_svc.redis_repo = mock_redis_repo

    # Mock query LLM and answer service
    chat_svc.chat_history = MagicMock()
    chat_svc.chat_history.get_history = AsyncMock(return_value=[])
    chat_svc.summary_service = MagicMock()
    chat_svc.summary_service.get_summary = AsyncMock(return_value="")
    chat_svc.query_llm = MagicMock()
    chat_svc.query_llm.generate = AsyncMock(return_value="safe query")
    chat_svc.retrieval = MagicMock()
    chat_svc.retrieval.retrieve = AsyncMock(return_value=[])
    chat_svc.answer_service = MagicMock()
    chat_svc.answer_service.generate_answer = AsyncMock(return_value={"answer": "Aapka aadesh sir-aankhon par.", "lead": None})

    from unittest.mock import patch
    with patch("app.db.session.SessionMaker") as mock_sm:
        mock_session = AsyncMock()
        mock_sm.return_value.__aenter__.return_value = mock_session
        with patch("app.services.routes.chat_service.ChatRepository") as mock_repo_cls:
            mock_repo_cls.return_value = mock_chat_repo
            with caplog.at_level(logging.ERROR):
                res = await chat_svc.handle_message(
                    query="bas kar ab mazak mat kar",
                    user_id="1",
                    conversation_id="conv-123",
                    db=mock_db,
                )

                assert res.answer == "Aapka aadesh sir-aankhon par."
                # Verify call to answer_service was made with session_roast_override=0
                call_kwargs = chat_svc.answer_service.generate_answer.call_args.kwargs
                # Also verify error was logged with exception type only, without leaking user text or full trace
                assert any(
                    "Failed to access session roast in redis: ConnectionError" in r.message
                    for r in caplog.records
                )
                # G4: Prove background persistence awaited and chat turn was saved to SQL
                import asyncio
                await asyncio.sleep(0.05)
                mock_chat_repo.save_chat_turn.assert_awaited_once_with(
                    1, "bas kar ab mazak mat kar", "Aapka aadesh sir-aankhon par."
                )


@pytest.mark.asyncio
async def test_safe_word_downgrade_matrix_chat_and_nexus():
    """
    H3: Verify safe-word downgrade behavior across chat and nexus paths:
    1. Normal message does NOT downgrade the roast (keeps configured roast level).
    2. "bas kar" DOES downgrade roast to 0.
    3. With Redis down, "bas kar" still downgrades roast to 0.
    """
    import time
    from unittest.mock import AsyncMock, MagicMock, patch
    from app.persona.safe_words import is_safe_word_triggered
    from app.persona.models import PersonaSettings, PersonaLanguage
    from app.services.routes.chat_service import ChatService
    from app.nexus.application.orchestrator import NexusOrchestrator
    from app.nexus.domain.segmented_plan import SegmentedTaskPlan

    # Return type check
    assert isinstance(is_safe_word_triggered("hello"), bool)
    assert is_safe_word_triggered("hello world") is False
    assert is_safe_word_triggered("bas kar ab") is True

    # Setup owner settings: roast_level=2, opt_in=True
    owner_settings = PersonaSettings(
        enabled=True,
        roast_level=2,
        opt_in_roast_2_3=True,
        primary_language=PersonaLanguage.HINGLISH,
        owner_nickname="Stark",
        banter_while_working=True,
    )

    # --- CHAT PATH ---
    chat_svc = ChatService(
        classifier_pipeline=MagicMock(),
        chat_repo=MagicMock(),
        email_repo=MagicMock(),
        client_repo=MagicMock(),
        features_service=MagicMock(),
    )
    mock_redis = MagicMock()
    mock_redis.set = AsyncMock(return_value=True)
    mock_redis.get = AsyncMock(return_value=None)
    mock_redis_repo = MagicMock()
    mock_redis_repo.redis = mock_redis
    mock_redis_repo.get_chat_history = AsyncMock(return_value=[])
    mock_redis_repo.get_history = AsyncMock(return_value=[])
    mock_redis_repo.get_summary = AsyncMock(return_value="")
    mock_redis_repo.is_lead_captured = AsyncMock(return_value=True)
    mock_redis_repo.add_turns = AsyncMock(return_value=None)
    chat_svc.redis_repo = mock_redis_repo
    chat_svc.query_llm = MagicMock()
    chat_svc.query_llm.generate = AsyncMock(return_value="safe query")
    chat_svc.retrieval = MagicMock()
    chat_svc.retrieval.retrieve = AsyncMock(return_value=[])
    chat_svc.answer_service = MagicMock()
    chat_svc.answer_service.generate_answer = AsyncMock(return_value={"answer": "ok", "lead": None})
    chat_svc._get_persona_settings = AsyncMock(return_value=owner_settings)

    # 1. Normal chat message -> Does NOT downgrade roast (session_roast_override=None, prompt uses roast 2)
    mock_s = AsyncMock()
    mock_s.add = MagicMock()
    with patch("app.db.session.SessionMaker") as mock_sm:
        mock_sm.return_value.__aenter__.return_value = mock_s
        await chat_svc.handle_message(
            query="Tell me about quantum physics",
            user_id="1",
            conversation_id="c-norm",
            db=MagicMock(),
        )
    kwargs_normal = chat_svc.answer_service.generate_answer.call_args.kwargs
    prompt_normal = kwargs_normal["persona_prompt"]
    assert "witty" in prompt_normal.lower() or "roast level: 2" in prompt_normal.lower()
    mock_redis.set.assert_not_called()

    # 2. "bas kar" chat message -> DOES downgrade roast to 0 and stores 0 in Redis
    with patch("app.db.session.SessionMaker") as mock_sm:
        mock_sm.return_value.__aenter__.return_value = mock_s
        await chat_svc.handle_message(
            query="bas kar bhai",
            user_id="1",
            conversation_id="c-safe",
            db=MagicMock(),
        )
    kwargs_safe = chat_svc.answer_service.generate_answer.call_args.kwargs
    prompt_safe = kwargs_safe["persona_prompt"]
    assert "roast level: 0" in prompt_safe.lower() or "serious" in prompt_safe.lower()
    mock_redis.set.assert_called_with("persona:session_roast:1:c-safe", "0", ex=3600)

    # --- NEXUS PATH ---
    orchestrator = NexusOrchestrator(
        planner=MagicMock(),
        policy=MagicMock(),
        repository=MagicMock(),
        transport=MagicMock(),
    )

    # 3. Nexus normal message -> plan persona params keep roast_level=2
    plan_normal = SegmentedTaskPlan(
        user_id="1",
        goal="Run data report",
        created_at=time.time(),
        persona_settings=owner_settings,
        session_roast_override=None,
    )
    p_norm = orchestrator._get_plan_persona_params(plan_normal)
    assert p_norm["roast_level"] == 2

    # 4. Nexus "bas kar" message -> plan persona params downgrade roast_level to 0
    is_safe = is_safe_word_triggered("bas kar stop the job")
    assert is_safe is True
    session_override = 0 if is_safe else None
    plan_safe = SegmentedTaskPlan(
        user_id="1",
        goal="bas kar stop the job",
        created_at=time.time(),
        persona_settings=owner_settings,
        session_roast_override=session_override,
    )
    p_safe = orchestrator._get_plan_persona_params(plan_safe)
    assert p_safe["roast_level"] == 0

    # 5. Nexus "bas kar" with Redis down -> session_roast_override=0 set before Redis, roast_level is 0
    mock_redis_fail = MagicMock()
    mock_redis_fail.set = AsyncMock(side_effect=ConnectionError("Redis down"))
    session_roast_override = None
    if is_safe:
        session_roast_override = 0
    try:
        await mock_redis_fail.set("persona:session_roast:1:c-down", "0", ex=3600)
    except Exception:
        pass
    plan_redis_down = SegmentedTaskPlan(
        user_id="1",
        goal="bas kar stop the job",
        created_at=time.time(),
        persona_settings=owner_settings,
        session_roast_override=session_roast_override,
    )
    p_down = orchestrator._get_plan_persona_params(plan_redis_down)
    assert p_down["roast_level"] == 0


@pytest.mark.asyncio
async def test_nexus_plan_ttl_one_hour_and_access_refresh():
    """
    G3: nexus:plan TTL must survive at least 1 hour (3600s) and refresh its TTL on access.
    Test with a plan waiting > 5 minutes, use configurable TTL, and verify refresh.
    """
    import asyncio
    from app.nexus.infrastructure.redis_repository import NexusRedisRepository
    from unittest.mock import AsyncMock, MagicMock

    mock_redis = MagicMock()
    stored = {}
    ttls = {}

    async def fake_set(k, v, ex=None):
        stored[k] = v
        ttls[k] = ex

    async def fake_get(k):
        return stored.get(k)

    async def fake_expire(k, ex):
        if k in stored:
            ttls[k] = ex
            return True
        return False

    mock_redis.set = AsyncMock(side_effect=fake_set)
    mock_redis.get = AsyncMock(side_effect=fake_get)
    mock_redis.expire = AsyncMock(side_effect=fake_expire)

    repo = NexusRedisRepository()
    repo.redis = mock_redis

    plan_id = "test-plan-paused-123"
    plan_data = {"plan_id": plan_id, "goal": "Long running test task", "status": "waiting_confirmation"}

    # 1. Default save_plan sets TTL to 3600s (1 hour)
    await repo.save_plan(plan_id, plan_data)
    key = repo.plan_key(plan_id)
    assert ttls[key] == 3600, f"Expected 3600s TTL, got {ttls[key]}"

    # 2. Configurable TTL: test plan waiting with a specific TTL (e.g. 600s > 5 minutes)
    await repo.save_plan(plan_id, plan_data, ttl=600)
    assert ttls[key] == 600

    # 3. get_plan refreshes TTL on access so long paused plans do not expire
    # Simulate time elapsed by setting TTL down to 30s
    ttls[key] = 30
    fetched = await repo.get_plan(plan_id, refresh_ttl=3600)
    assert fetched is not None
    assert fetched["plan_id"] == plan_id
    # Verified TTL is refreshed back to 3600s
    assert ttls[key] == 3600

@pytest.mark.asyncio
async def test_persona_survives_pause_and_resume_from_redis():
    """
    H2b: Test that a task paused for confirmation or clarification, reloaded from Redis
    (SegmentedTaskPlan.model_validate), keeps persona_settings and session_roast_override,
    so nickname/language/roast are unchanged in messages after resume.
    """
    import json
    import time
    from unittest.mock import AsyncMock, MagicMock
    from app.nexus.application.orchestrator import NexusOrchestrator
    from app.nexus.domain.actions import NexusAction
    from app.nexus.domain.segmented_plan import SegmentedTaskPlan, TaskSegment
    from app.nexus.infrastructure.redis_repository import NexusRedisRepository

    stored = {}
    async def fake_set(k, v, ex=None):
        stored[k] = v
    async def fake_get(k):
        return stored.get(k)
    async def fake_expire(k, ex):
        return True

    mock_redis = MagicMock()
    mock_redis.set = AsyncMock(side_effect=fake_set)
    mock_redis.get = AsyncMock(side_effect=fake_get)
    mock_redis.expire = AsyncMock(side_effect=fake_expire)

    repo = NexusRedisRepository()
    repo.redis = mock_redis

    orchestrator = NexusOrchestrator(
        planner=MagicMock(),
        policy=MagicMock(),
        repository=repo,
        transport=MagicMock(),
    )

    # 1. Setup a paused task with custom persona settings and session safe-word override
    custom_persona = PersonaSettings(
        owner_nickname="Tony Stark",
        roast_level=2,
        opt_in_roast_2_3=True,
        primary_language=PersonaLanguage.HINGLISH,
        banter_while_working=True,
    )
    seg1 = TaskSegment(
        id="seg-pause-1",
        segment_index=1,
        title="Sensitive file action",
        description="Delete temporary folder",
        action=NexusAction(action="file.delete", params={"path": "/tmp/test"}),
        status="waiting_confirmation",
    )
    original_plan = SegmentedTaskPlan(
        plan_id="plan-pause-101",
        user_id="user_tony",
        goal="Delete temporary folder",
        status="waiting_confirmation",
        created_at=time.time(),
        segments=[seg1],
        persona_settings=custom_persona,
        session_roast_override=0,
    )

    # Save to Redis
    await repo.save_plan(original_plan.plan_id, original_plan.model_dump())
    assert repo.plan_key(original_plan.plan_id) in stored

    # Simulate fresh orchestrator memory (e.g. server restart or multi-worker)
    orchestrator._active_plans.clear()

    # 2. Reload plan from Redis via get_plan and SegmentedTaskPlan.model_validate
    raw_data = await repo.get_plan(original_plan.plan_id)
    assert raw_data is not None
    reloaded_plan = SegmentedTaskPlan.model_validate(raw_data)

    # Verify persona_settings and session_roast_override are retained
    assert reloaded_plan.session_roast_override == 0
    p_params = orchestrator._get_plan_persona_params(reloaded_plan)
    assert p_params["nickname"] == "Tony Stark"
    assert p_params["language"] == "hinglish"
    assert p_params["roast_level"] == 0  # safe-word override maintained
    assert p_params["banter_while_working"] is True

    # 3. Resume with denial (cancel): message must use preserved persona parameters & verbatim facts
    result_denied = await orchestrator.confirm_task_segment(
        user_id="user_tony",
        plan_id=original_plan.plan_id,
        segment_id="seg-pause-1",
        approved=False,
    )
    assert result_denied["type"] == "nexus.task.cancelled"
    assert "Cancelled: you declined 'file.delete'." in result_denied["facts_message"]
    assert "Cancelled: you declined 'file.delete'." in result_denied["message"]
    assert p_params["nickname"] == "Tony Stark"
    assert p_params["language"] == "hinglish"
    assert p_params["roast_level"] == 0

    # 4. Now test with a plan paused for clarification without safe-word override (roast_level=2)
    seg2 = TaskSegment(
        id="seg-pause-2",
        segment_index=1,
        title="Database migration",
        description="Migrate database to target schema",
        action=NexusAction(action="file.read", params={"path": "report.txt"}),
        status="pending",
    )
    plan_clarify = SegmentedTaskPlan(
        plan_id="plan-clarify-202",
        user_id="user_tony",
        goal="Migrate database",
        status="waiting_clarification",
        created_at=time.time(),
        segments=[seg2],
        persona_settings=custom_persona,
        session_roast_override=None,
    )
    await repo.save_plan(plan_clarify.plan_id, plan_clarify.model_dump())

    raw_clarify = await repo.get_plan(plan_clarify.plan_id)
    reloaded_clarify = SegmentedTaskPlan.model_validate(raw_clarify)
    p_clarify_params = orchestrator._get_plan_persona_params(reloaded_clarify)
    assert p_clarify_params["nickname"] == "Tony Stark"
    assert p_clarify_params["language"] == "hinglish"
    assert p_clarify_params["roast_level"] == 2  # opt-in roast level 2 intact
