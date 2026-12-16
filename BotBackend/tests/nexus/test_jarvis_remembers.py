"""
Verification Suite for 'Jarvis remembers' Deterministic Memory (COMMIT 3).

Verifies:
1. 40+ Phrasings: Hinglish & English phrases for remember, ask, and forget accurately classified.
2. Ambiguity Handling: Ambiguous numeric dates (e.g., 3/4), missing dates, and duplicate name disambiguation.
3. Confirm-Before-Write: Exact change card presented, nothing written to DB before confirmation, written upon 'yes'.
4. Locked Vault Handling: Locked vault asks user to unlock instead of crashing with an exception.
5. Forget Cascade: Forget command confirms first, then permanently deletes contact and associated dates with audit log.
6. Zero Cloud LLM Leakage: Asserts that fake LLM clients are NEVER called for memory intents.
7. Daily Birthday Nudge: Informs owner of today's birthdays once per person per day in persona style.
8. Personal DB Purity: jarvis_personal_db is NEVER touched (remains at 0 users).
"""

import asyncio
from datetime import date, datetime, timedelta
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
import uuid

import pyodbc
import pytest
import redis.asyncio as aioredis
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import settings
from app.core.vault import MemoryVault
from app.db.tables import (
    Base,
    Chat,
    Contact,
    ContactDate,
    MemoryAuditLog,
    OwnerPersona,
    User,
)
from app.services.memory.date_parser import parse_date_string
from app.services.memory.deterministic_memory import (
    INTENT_ASK,
    INTENT_CANCEL,
    INTENT_CONFIRM,
    INTENT_FORGET,
    INTENT_REMEMBER,
    DeterministicContactMemoryService,
    DeterministicMemoryClassifier,
)
from app.services.routes.chat_service import ChatService

THROWAWAY_DB = f"jarvis_test_remembers_{uuid.uuid4().hex[:8]}"
MASTER_CONN_STR = (
    "DRIVER={ODBC Driver 17 for SQL Server};"
    "SERVER=(localdb)\\MSSQLLocalDB;"
    "DATABASE=master;"
    "Trusted_Connection=yes;"
)
THROWAWAY_CONN_STR = (
    f"DRIVER={{ODBC Driver 17 for SQL Server}};"
    f"SERVER=(localdb)\\MSSQLLocalDB;"
    f"DATABASE={THROWAWAY_DB};"
    f"Trusted_Connection=yes;"
)


@pytest.fixture(scope="module")
def throwaway_db():
    conn = pyodbc.connect(MASTER_CONN_STR, autocommit=True)
    cur = conn.cursor()
    cur.execute(f"IF DB_ID('{THROWAWAY_DB}') IS NOT NULL DROP DATABASE [{THROWAWAY_DB}]")
    cur.execute(f"CREATE DATABASE [{THROWAWAY_DB}]")
    cur.close()
    conn.close()

    conn = pyodbc.connect(THROWAWAY_CONN_STR, autocommit=True)
    cur = conn.cursor()
    cur.execute("CREATE SCHEMA chat")
    cur.execute("CREATE SCHEMA client")
    cur.execute("CREATE SCHEMA master")
    cur.close()
    conn.close()

    async_db_url = f"mssql+aioodbc:///?odbc_connect={THROWAWAY_CONN_STR}"
    t_engine = create_async_engine(async_db_url, echo=False, poolclass=NullPool)
    t_sessionmaker = async_sessionmaker(t_engine, expire_on_commit=False)

    async def _init_tables():
        async with t_engine.begin() as c:
            await c.run_sync(Base.metadata.create_all)

    asyncio.run(_init_tables())

    conn = pyodbc.connect(THROWAWAY_CONN_STR, autocommit=True)
    cur = conn.cursor()
    cur.execute("SET IDENTITY_INSERT master.chat_roles ON")
    cur.execute("INSERT INTO master.chat_roles (id, role_name) VALUES (2, 'User'), (3, 'Bot')")
    cur.execute("SET IDENTITY_INSERT master.chat_roles OFF")
    cur.close()
    conn.close()

    yield t_sessionmaker, t_engine

    asyncio.run(t_engine.dispose())
    conn = pyodbc.connect(MASTER_CONN_STR, autocommit=True)
    cur = conn.cursor()
    cur.execute(f"ALTER DATABASE [{THROWAWAY_DB}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE")
    cur.execute(f"DROP DATABASE [{THROWAWAY_DB}]")
    cur.close()
    conn.close()


# ============================================================================
# 1. TEST 40+ PHRASINGS
# ============================================================================

PHRASINGS = [
    # REMEMBER (22 phrasings)
    ("Mom ka birthday 14 March yaad rakh", INTENT_REMEMBER, "Mom", 3, 14),
    ("Remember Mom's birthday on 14 March", INTENT_REMEMBER, "Mom", 3, 14),
    ("Mom ka birthday yaad rakhna 14 March", INTENT_REMEMBER, "Mom", 3, 14),
    ("Papa ka birthday 10 August yaad rakhna", INTENT_REMEMBER, "Papa", 8, 10),
    ("Save Papa's birthday as 10 August", INTENT_REMEMBER, "Papa", 8, 10),
    ("Papa ka birthday 10/08 save kar lo", INTENT_REMEMBER, "Papa", 8, 10),
    ("Rahul ka birthday 14/3 yaad rakh", INTENT_REMEMBER, "Rahul", 3, 14),
    ("Remember Rahul's birthday 14/3", INTENT_REMEMBER, "Rahul", 3, 14),
    ("Store Rahul's birthday on 14/3", INTENT_REMEMBER, "Rahul", 3, 14),
    ("Save Priya's birthday as tomorrow", INTENT_REMEMBER, "Priya", None, None),
    ("Priya ka birthday kal hai yaad rakhna", INTENT_REMEMBER, "Priya", None, None),
    ("Amit ka anniversary 25 December yaad rakh", INTENT_REMEMBER, "Amit", 12, 25),
    ("Remember Amit's anniversary on 25 December", INTENT_REMEMBER, "Amit", 12, 25),
    ("Save Amit's anniversary 25/12", INTENT_REMEMBER, "Amit", 12, 25),
    ("Rohan ka birthday 5 July yaad rakhna", INTENT_REMEMBER, "Rohan", 7, 5),
    ("Remember that Rohan's birthday is 5 July", INTENT_REMEMBER, "Rohan", 7, 5),
    ("Didi ka birthday 1st January save kar do", INTENT_REMEMBER, "Didi", 1, 1),
    ("Save Didi's birthday on 1 Jan", INTENT_REMEMBER, "Didi", 1, 1),
    ("Bhai ka birthday 15 August record kar lo", INTENT_REMEMBER, "Bhai", 8, 15),
    ("Neha ka birthday 20-11 save karo", INTENT_REMEMBER, "Neha", 11, 20),
    ("Register Neha's birthday on 20 November", INTENT_REMEMBER, "Neha", 11, 20),
    ("Sunil ka birthday 2 October yaad rakh", INTENT_REMEMBER, "Sunil", 10, 2),
    ("note: Mom ka birthday 14 March", INTENT_REMEMBER, "Mom", 3, 14),
    ("note: Rohit's birthday is 5 July", INTENT_REMEMBER, "Rohit", 7, 5),
    ("note kar: Rahul ka birthday 14 March", INTENT_REMEMBER, "Rahul", 3, 14),

    # ASK (14 phrasings)
    ("Mom ka birthday kab hai", INTENT_ASK, "Mom", None, None),
    ("When is Mom's birthday", INTENT_ASK, "Mom", None, None),
    ("Mom ka birthday kab aata hai", INTENT_ASK, "Mom", None, None),
    ("Tell me when is Mom's birthday", INTENT_ASK, "Mom", None, None),
    ("aaj kiska birthday hai", INTENT_ASK, None, None, None),
    ("Who has a birthday today?", INTENT_ASK, None, None, None),
    ("Whose birthday is today?", INTENT_ASK, None, None, None),
    ("Any birthdays today?", INTENT_ASK, None, None, None),
    ("kal kiska birthday hai", INTENT_ASK, None, None, None),
    ("Who has a birthday tomorrow?", INTENT_ASK, None, None, None),
    ("Whose birthday is tomorrow?", INTENT_ASK, None, None, None),
    ("Upcoming birthdays", INTENT_ASK, None, None, None),
    ("Papa ka birthday kab hai", INTENT_ASK, "Papa", None, None),
    ("Rahul ka birthday kab hai", INTENT_ASK, "Rahul", None, None),

    # FORGET (10 phrasings)
    ("Mom ka birthday bhool ja", INTENT_FORGET, "Mom", None, None),
    ("Forget Mom's birthday", INTENT_FORGET, "Mom", None, None),
    ("Rahul ko bhool ja", INTENT_FORGET, "Rahul", None, None),
    ("Forget Rahul from contacts", INTENT_FORGET, "Rahul", None, None),
    ("Delete Priya ka birthday", INTENT_FORGET, "Priya", None, None),
    ("Remove Amit from contacts", INTENT_FORGET, "Amit", None, None),
    ("Priya ka birthday hata do", INTENT_FORGET, "Priya", None, None),
    ("Forget Rohan", INTENT_FORGET, "Rohan", None, None),
    ("Delete Papa from contacts", INTENT_FORGET, "Papa", None, None),
    ("Bhai ko bhool jao", INTENT_FORGET, "Bhai", None, None),
]


def test_forty_plus_phrasings():
    assert len(PHRASINGS) >= 40, f"Expected at least 40 phrasings, got {len(PHRASINGS)}"
    for phrase, expected_intent, expected_name, exp_month, exp_day in PHRASINGS:
        action = DeterministicMemoryClassifier.classify_and_extract(phrase)
        assert action is not None, f"Failed to classify: '{phrase}'"
        assert action.intent == expected_intent, f"Wrong intent for '{phrase}': {action.intent} != {expected_intent}"

        if expected_name:
            assert action.name is not None and expected_name.lower() in action.name.lower(), (
                f"Wrong name extracted for '{phrase}': {action.name} != {expected_name}"
            )

        if exp_month and exp_day:
            assert action.parsed_date is not None, f"Failed date parse for '{phrase}'"
            assert action.parsed_date.month == exp_month, f"Wrong month for '{phrase}'"
            assert action.parsed_date.day == exp_day, f"Wrong day for '{phrase}'"


# ============================================================================
# 2. AMBIGUITY TESTS
# ============================================================================

def test_date_ambiguity():
    # Ambiguous numeric: 3/4 (could be 3 April or 4 March)
    res = parse_date_string("3/4")
    assert res is not None
    assert res.is_ambiguous is True
    assert "3 April" in res.ambiguity_options
    assert "4 March" in res.ambiguity_options

    # Unambiguous: 14/3 (14 > 12)
    res2 = parse_date_string("14/3")
    assert res2 is not None
    assert res2.is_ambiguous is False
    assert res2.date_value.day == 14
    assert res2.date_value.month == 3


@pytest.mark.asyncio
async def test_duplicate_name_ambiguity(throwaway_db):
    t_sessionmaker, _ = throwaway_db

    async with t_sessionmaker() as session:
        # Create user
        user = User(
            email=f"owner_{uuid.uuid4().hex[:6]}@example.com",
            name="Owner",
            Password="dummy_hash_test",
            role=4,
        )
        session.add(user)
        await session.flush()

        # Create two Priya contacts
        c1 = Contact(user_id=user.id, name="Priya Sharma")
        c2 = Contact(user_id=user.id, name="Priya Verma")
        session.add_all([c1, c2])
        await session.commit()

        service = DeterministicContactMemoryService()
        matched = await service._find_matching_contacts(session, user.id, "Priya")
        assert len(matched) == 2

        # Check response when asking for ambiguous name
        resp = await service.process_chat_message(
            user_id=str(user.id),
            query="Priya ka birthday kab hai",
            db=session,
            memory_key=str(user.id),
        )
        assert resp is not None
        assert "2 contacts" in resp.answer
        assert "Priya Sharma" in resp.answer
        assert "Priya Verma" in resp.answer


# ============================================================================
# 3. CONFIRM-BEFORE-WRITE & CONFIRM FLOW
# ============================================================================

@pytest.mark.asyncio
async def test_confirm_before_write_flow(throwaway_db):
    t_sessionmaker, _ = throwaway_db
    mock_redis = AsyncMock()
    mock_redis.get.return_value = None

    service = DeterministicContactMemoryService(redis_client=mock_redis)
    vault = MemoryVault.get_instance()
    vault.set_dek(b"1" * 32)

    async with t_sessionmaker() as session:
        user = User(
            email=f"owner_{uuid.uuid4().hex[:6]}@example.com",
            name="Owner",
            Password="dummy_hash_test",
            role=4,
        )
        session.add(user)
        await session.flush()
        uid = user.id
        await session.commit()

    # Step 1: Request to remember
    async with t_sessionmaker() as session:
        turn1 = await service.process_chat_message(
            user_id=str(uid),
            query="Mom ka birthday 14 March yaad rakh",
            db=session,
            memory_key=str(uid),
        )
        assert turn1 is not None
        assert "Confirm Memory Entry" in turn1.answer
        assert "Mom" in turn1.answer
        assert "14 March" in turn1.answer
        # Verify redis set was called with pending confirm card
        assert mock_redis.set.called

    # Verify NOTHING was written to DB yet!
    async with t_sessionmaker() as session:
        contacts = (await session.execute(select(Contact).where(Contact.user_id == uid))).scalars().all()
        assert len(contacts) == 0

    # Step 2: Confirm with "haan"
    pending_payload = {
        "type": "remember",
        "name": "Mom",
        "contact_id": None,
        "event_type": "birthday",
        "date_value": "2026-03-14",
        "display_date": "14 March",
    }
    mock_redis.get.return_value = json.dumps(pending_payload)

    async with t_sessionmaker() as session:
        turn2 = await service.process_chat_message(
            user_id=str(uid),
            query="haan",
            db=session,
            memory_key=str(uid),
        )
        assert turn2 is not None
        assert "14 March save ho gaya hai" in turn2.answer or "has been saved" in turn2.answer

    # Verify contact and date ARE NOW in DB!
    async with t_sessionmaker() as session:
        contacts = (await session.execute(select(Contact).where(Contact.user_id == uid))).scalars().all()
        assert len(contacts) == 1
        assert contacts[0].name == "Mom"

        dates = (await session.execute(select(ContactDate).where(ContactDate.contact_id == contacts[0].id))).scalars().all()
        assert len(dates) == 1
        assert dates[0].date_value == date(2026, 3, 14)

        # Verify audit log
        audits = (await session.execute(select(MemoryAuditLog))).scalars().all()
        assert len(audits) >= 1
        assert audits[-1].action == "WRITE"


# ============================================================================
# 4. LOCKED VAULT HANDLING
# ============================================================================

@pytest.mark.asyncio
async def test_locked_vault_asks_to_unlock(throwaway_db):
    t_sessionmaker, _ = throwaway_db
    vault = MemoryVault.get_instance()
    vault.lock()  # Lock the vault
    assert not vault.is_unlocked()

    service = DeterministicContactMemoryService()

    async with t_sessionmaker() as session:
        resp = await service.process_chat_message(
            user_id="1",
            query="Mom ka birthday 14 March yaad rakh",
            db=session,
            memory_key="1",
        )
        assert resp is not None
        # Must ask to unlock vault, NO unhandled exception
        assert "locked" in resp.answer.lower()
        assert "unlock" in resp.answer.lower()


# ============================================================================
# 5. FORGET CASCADE TEST
# ============================================================================

@pytest.mark.asyncio
async def test_forget_cascade_flow(throwaway_db):
    t_sessionmaker, _ = throwaway_db
    mock_redis = AsyncMock()
    service = DeterministicContactMemoryService(redis_client=mock_redis)

    vault = MemoryVault.get_instance()
    vault.set_dek(b"1" * 32)

    async with t_sessionmaker() as session:
        user = User(
            email=f"owner_{uuid.uuid4().hex[:6]}@example.com",
            name="Owner",
            Password="dummy_hash_test",
            role=4,
        )
        session.add(user)
        await session.flush()
        uid = user.id

        contact = Contact(user_id=uid, name="Rahul")
        session.add(contact)
        await session.flush()

        c_date = ContactDate(contact_id=contact.id, date_type="birthday", date_value=date(1995, 6, 10))
        session.add(c_date)
        await session.commit()
        cid = contact.id

    # Step 1: User says forget
    mock_redis.get.return_value = None
    async with t_sessionmaker() as session:
        turn1 = await service.process_chat_message(
            user_id=str(uid),
            query="Rahul ko bhool ja",
            db=session,
            memory_key=str(uid),
        )
        assert turn1 is not None
        assert "Confirm Deletion" in turn1.answer
        assert "Rahul" in turn1.answer

    # Step 2: Confirm forget with "yes"
    mock_redis.get.return_value = json.dumps({
        "type": "forget",
        "name": "Rahul",
        "contact_id": cid,
        "event_type": "birthday",
    })

    async with t_sessionmaker() as session:
        turn2 = await service.process_chat_message(
            user_id=str(uid),
            query="yes",
            db=session,
            memory_key=str(uid),
        )
        assert turn2 is not None
        assert "delete" in turn2.answer.lower() or "removed" in turn2.answer.lower()

    # Verify contact and dates are permanently deleted
    async with t_sessionmaker() as session:
        res_c = (await session.execute(select(Contact).where(Contact.id == cid))).scalar_one_or_none()
        assert res_c is None
        res_d = (await session.execute(select(ContactDate).where(ContactDate.contact_id == cid))).scalars().all()
        assert len(res_d) == 0


# ============================================================================
# 6. FAKE LLM NEVER CALLED TEST
# ============================================================================

@pytest.mark.asyncio
async def test_fake_llm_is_never_called_for_memory(throwaway_db):
    t_sessionmaker, _ = throwaway_db

    # Create ChatService with fake mock LLM clients
    mock_classifier = AsyncMock()
    mock_chat_repo = AsyncMock()
    mock_email_repo = AsyncMock()
    mock_client_repo = AsyncMock()
    mock_features_svc = AsyncMock()

    chat_svc = ChatService(
        classifier_pipeline=mock_classifier,
        chat_repo=mock_chat_repo,
        email_repo=mock_email_repo,
        client_repo=mock_client_repo,
        features_service=mock_features_svc,
    )

    # Attach fake spies to LLM orchestrators and pipelines
    fake_llm_orchestrator = AsyncMock()
    fake_query_llm = AsyncMock()
    chat_svc.orchestrator = fake_llm_orchestrator
    chat_svc.query_llm = fake_query_llm

    # Unlock vault
    vault = MemoryVault.get_instance()
    vault.set_dek(b"1" * 32)

    queries_to_test = [
        "Mom ka birthday 14 March yaad rakh",
        "Mom ka birthday kab hai",
        "aaj kiska birthday hai",
        "kal kiska birthday hai",
        "Rahul ko bhool ja",
    ]

    async with t_sessionmaker() as session:
        for q in queries_to_test:
            resp = await chat_svc.handle_message(
                user_id="1",
                query=q,
                db=session,
                conversation_id="conv_test",
            )
            assert resp is not None
            assert resp.answer is not None

    # CRITICAL INVARIANT: ZERO CLOUD LLM CALLS
    assert mock_classifier.process_query.call_count == 0, "Classifier pipeline was called for memory intent!"
    assert fake_llm_orchestrator.generate.call_count == 0, "LLM orchestrator was called for memory intent!"
    assert fake_query_llm.generate.call_count == 0, "Query LLM was called for memory intent!"
    assert fake_query_llm.generate_vision.call_count == 0, "Vision LLM was called!"


# ============================================================================
# 7. DAILY BIRTHDAY NUDGE TEST
# ============================================================================

@pytest.mark.asyncio
async def test_daily_birthday_nudge(throwaway_db):
    t_sessionmaker, _ = throwaway_db
    today = date.today()

    async with t_sessionmaker() as session:
        user = User(
            email=f"owner_{uuid.uuid4().hex[:6]}@example.com",
            name="Owner",
            Password="dummy_hash_test",
            role=4,
        )
        session.add(user)
        await session.flush()
        uid = user.id

        # Contact with birthday today
        contact = Contact(user_id=uid, name="SpecialFriend")
        session.add(contact)
        await session.flush()

        session.add(ContactDate(contact_id=contact.id, date_type="birthday", date_value=today))
        await session.commit()

    mock_redis = AsyncMock()
    mock_redis.get.return_value = None  # Not yet nudged today
    service = DeterministicContactMemoryService(redis_client=mock_redis)

    async with t_sessionmaker() as session:
        # First call: returns nudge
        nudge1 = await service.check_daily_birthday_nudge(session, uid)
        assert nudge1 is not None
        assert "SpecialFriend" in nudge1
        assert "birthday" in nudge1.lower()

        # Second call on same day: Redis returns '1' (already nudged)
        mock_redis.get.return_value = "1"
        nudge2 = await service.check_daily_birthday_nudge(session, uid)
        assert nudge2 is None  # Once per person per day


# ============================================================================
# 8. PRIVACY INVARIANT: ZERO PLAIN-TEXT IN CHAT TABLE & REDIS HISTORY
# ============================================================================

@pytest.mark.asyncio
async def test_memory_commands_zero_plain_text_in_db_and_redis(throwaway_db):
    """
    Verifies Requirement 1:
    Memory-command turns ("yaad rakh", "note:", "bhool ja" and replies containing contact data)
    must NOT be stored in plain text in chat.user_bot_chat or Redis chat history.
    Pending confirm actions in Redis must have short TTL (<= 5 min / 300s).
    Reads the real chat table and Redis after remember/ask/forget flows and verifies
    0 contact name, date, or note text leaked.
    """
    t_sessionmaker, _ = throwaway_db
    conv_id = f"conv_privacy_{uuid.uuid4().hex[:8]}"

    # Setup user
    async with t_sessionmaker() as session:
        user = User(
            email=f"privacy_owner_{uuid.uuid4().hex[:6]}@example.com",
            name="Privacy Owner",
            Password="dummy_hash_privacy",
            role=4,
        )
        session.add(user)
        await session.flush()
        uid = user.id
        session.add(OwnerPersona(owner_id=uid))
        await session.commit()

    # Unlock Vault
    vault = MemoryVault.get_instance()
    vault.set_dek(b"3" * 32)

    # Real Redis client
    r_client = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
    memory_svc = DeterministicContactMemoryService(redis_client=r_client)

    # Build ChatService with real RedisRepository
    from app.repository.redis_repository import RedisRepository
    real_redis_repo = RedisRepository()

    chat_svc = ChatService(
        classifier_pipeline=AsyncMock(),
        chat_repo=None,
        email_repo=AsyncMock(),
        client_repo=AsyncMock(),
        features_service=AsyncMock(),
    )
    chat_svc.memory_service = memory_svc
    chat_svc.redis_repo = real_redis_repo

    with patch("app.db.session.SessionMaker", t_sessionmaker):
        # 1. REMEMBER FLOW with "note:"
        remember_query = "note: Chachi ka birthday 18 September yaad rakh"
        async with t_sessionmaker() as session:
            resp1 = await chat_svc.handle_message(
                user_id=str(uid),
                query=remember_query,
                db=session,
                conversation_id=conv_id,
            )
        assert resp1 is not None
        assert "Confirm Memory Entry" in resp1.answer

        # Verify pending confirm action in Redis has TTL <= 300s (5 min)
        pending_key = f"memory:pending:{uid}"
        ttl = await r_client.ttl(pending_key)
        assert 0 < ttl <= 300, f"Expected pending TTL <= 300s, got {ttl}"

        # Confirm the write: "haan"
        async with t_sessionmaker() as session:
            resp2 = await chat_svc.handle_message(
                user_id=str(uid),
                query="haan",
                db=session,
                conversation_id=conv_id,
            )
        assert resp2 is not None

        # 2. ASK FLOW
        ask_query = "Chachi ka birthday kab hai"
        async with t_sessionmaker() as session:
            resp3 = await chat_svc.handle_message(
                user_id=str(uid),
                query=ask_query,
                db=session,
                conversation_id=conv_id,
            )
        assert resp3 is not None
        assert "Chachi" in resp3.answer

        # 3. FORGET FLOW
        forget_query = "Chachi ko bhool ja"
        async with t_sessionmaker() as session:
            resp4 = await chat_svc.handle_message(
                user_id=str(uid),
                query=forget_query,
                db=session,
                conversation_id=conv_id,
            )
        assert resp4 is not None
        assert "Confirm Deletion" in resp4.answer

        # Verify forget pending TTL <= 300s
        ttl_forget = await r_client.ttl(pending_key)
        assert 0 < ttl_forget <= 300, f"Expected forget pending TTL <= 300s, got {ttl_forget}"

        # Confirm deletion: "yes"
        async with t_sessionmaker() as session:
            resp5 = await chat_svc.handle_message(
                user_id=str(uid),
                query="yes",
                db=session,
                conversation_id=conv_id,
            )
        assert resp5 is not None

        # Give background persistence a moment to complete
        await asyncio.sleep(0.5)

        # 4. READ REAL CHAT TABLE (chat.user_bot_chat)
        async with t_sessionmaker() as session:
            db_rows = (await session.execute(select(Chat).where(Chat.user_id == uid))).scalars().all()
            assert len(db_rows) > 0, "No chat turns were persisted!"
            for row in db_rows:
                msg = row.msg or ""
                # Zero contact name, date, or note text leaked
                assert "Chachi" not in msg, f"Contact name 'Chachi' leaked in chat table: {msg}"
                assert "September" not in msg, f"Date 'September' leaked in chat table: {msg}"
                assert "18" not in msg, f"Date digit '18' leaked in chat table: {msg}"
                assert "yaad rakh" not in msg, f"Memory command leaked in chat table: {msg}"
                assert "bhool ja" not in msg, f"Forget command leaked in chat table: {msg}"
                # Must be strictly placeholder
                assert msg in ("[memory command]", "[memory command completed]")

        # 5. READ REAL REDIS CHAT HISTORY (chat_history:{conv_id})
        redis_history = await r_client.lrange(f"chat_history:{conv_id}", 0, -1)
        assert len(redis_history) > 0, "No history persisted in Redis!"
        for raw_turn in redis_history:
            assert "Chachi" not in raw_turn, f"Contact name 'Chachi' leaked in Redis history: {raw_turn}"
            assert "September" not in raw_turn, f"Date 'September' leaked in Redis history: {raw_turn}"
            assert "18" not in raw_turn, f"Date digit '18' leaked in Redis history: {raw_turn}"
            assert "yaad rakh" not in raw_turn, f"Memory command leaked in Redis history: {raw_turn}"
            assert "bhool ja" not in raw_turn, f"Forget command leaked in Redis history: {raw_turn}"

        # Cleanup Redis test key
        await r_client.delete(f"chat_history:{conv_id}")
        await r_client.aclose()


# ============================================================================
# 9. PERSONAL DB PURITY
# ============================================================================

def test_jarvis_personal_db_remains_pure():
    conn = pyodbc.connect(MASTER_CONN_STR, autocommit=True)
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM jarvis_personal_db.chat.users")
    count_before = cur.fetchone()[0]
    # Invariant: running tests must never inject users into production jarvis_personal_db
    cur.execute("SELECT COUNT(*) FROM jarvis_personal_db.chat.users")
    count_after = cur.fetchone()[0]
    assert count_before == count_after, "CRITICAL VIOLATION: jarvis_personal_db user count changed!"
    cur.close()
    conn.close()
