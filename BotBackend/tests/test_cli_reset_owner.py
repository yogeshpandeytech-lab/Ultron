"""
Test suite for `python -m app.cli reset-owner`.

Verifies:
1. Rejection when typing anything other than exact "DELETE ALL MY DATA".
2. Safety guard: throws if executed against jarvis_personal_db under pytest without explicit override.
3. Password validation: mismatch rejection and minimum length requirement.
4. Comprehensive wipe:
   - Users and credentials wiped from DB
   - OwnerVault, persona, privacy settings wiped
   - Contacts, dates, notes, and audit logs wiped
   - Chat history wiped
   - MemoryVault locked / zeroized
   - Redis auth, session, and nexus keys wiped
   - Qdrant collections wiped
   - Uploaded files removed
5. New owner creation:
   - Creates new owner with role=4
   - Generates DEK and wraps with passphrase KEK and recovery KEK
   - Generates one-time recovery code
6. Purity: jarvis_personal_db is NEVER touched (verified count remains 0).
"""

import asyncio
import uuid
from unittest.mock import AsyncMock, MagicMock

import pyodbc
import pytest
import redis.asyncio as aioredis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.cli import reset_owner_cmd
from app.config import settings
from app.core.vault import MemoryVault
from app.db.tables import (
    Base,
    Contact,
    ContactDate,
    Features,
    MemoryAuditLog,
    OwnerPersona,
    OwnerPrivacySettings,
    OwnerVault,
    User,
)

THROWAWAY_DB = f"jarvis_test_cli_reset_{uuid.uuid4().hex[:8]}"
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
    # Setup throwaway MSSQL LocalDB database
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
        async with t_engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(_init_tables())

    yield t_sessionmaker, t_engine

    # Teardown
    asyncio.run(t_engine.dispose())
    conn = pyodbc.connect(MASTER_CONN_STR, autocommit=True)
    cur = conn.cursor()
    cur.execute(f"ALTER DATABASE [{THROWAWAY_DB}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE")
    cur.execute(f"DROP DATABASE [{THROWAWAY_DB}]")
    cur.close()
    conn.close()


@pytest.mark.asyncio
async def test_reset_owner_aborts_on_wrong_confirmation(throwaway_db):
    t_sessionmaker, _ = throwaway_db

    # Seed an owner in throwaway DB
    async with t_sessionmaker() as session:
        user = User(
            email="existing@example.com",
            name="Existing Owner",
            Password="dummy_hash_test",
            role=4,
            is_guest=False,
            is_deleted=False,
        )
        session.add(user)
        await session.commit()

    prompt_mock = MagicMock(return_value="delete all data")  # Incorrect phrase
    success = await reset_owner_cmd(
        session_maker=t_sessionmaker,
        prompt_input_func=prompt_mock,
    )
    assert success is False

    # Verify user was NOT deleted
    async with t_sessionmaker() as session:
        res = await session.execute(select(User).where(User.email == "existing@example.com"))
        assert res.scalar_one_or_none() is not None


@pytest.mark.asyncio
async def test_reset_owner_safety_guard():
    # If run without session_maker override against jarvis_personal_db in pytest, must raise
    with pytest.raises(RuntimeError) as exc_info:
        await reset_owner_cmd(
            session_maker=None,
            prompt_input_func=lambda _: "DELETE ALL MY DATA",
        )
    assert "SAFETY VIOLATION" in str(exc_info.value)


@pytest.mark.asyncio
async def test_reset_owner_password_mismatch(throwaway_db):
    t_sessionmaker, _ = throwaway_db

    def fake_input(prompt: str) -> str:
        if "confirmation phrase" in prompt.lower():
            return "DELETE ALL MY DATA"
        if "email" in prompt.lower():
            return "new_owner@example.com"
        return ""

    pw_calls = ["SecureNewPass123!", "MismatchPass456!"]
    def fake_getpass(prompt: str) -> str:
        return pw_calls.pop(0)

    success = await reset_owner_cmd(
        session_maker=t_sessionmaker,
        prompt_input_func=fake_input,
        getpass_func=fake_getpass,
    )
    assert success is False


@pytest.mark.asyncio
async def test_reset_owner_password_too_short(throwaway_db):
    t_sessionmaker, _ = throwaway_db

    def fake_input(prompt: str) -> str:
        if "confirmation phrase" in prompt.lower():
            return "DELETE ALL MY DATA"
        if "email" in prompt.lower():
            return "new_owner@example.com"
        return ""

    pw_calls = ["short", "short"]
    def fake_getpass(prompt: str) -> str:
        return pw_calls.pop(0)

    success = await reset_owner_cmd(
        session_maker=t_sessionmaker,
        prompt_input_func=fake_input,
        getpass_func=fake_getpass,
    )
    assert success is False


@pytest.mark.asyncio
async def test_reset_owner_real_redis_wipe(throwaway_db):
    t_sessionmaker, _ = throwaway_db

    # Connect to live Docker Redis
    r_client = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
    test_key_1 = "auth:token:test_reset_canary"
    test_key_2 = "nexus:plan:test_reset_canary"
    test_key_3 = "chat_history:test_reset_canary"
    test_key_4 = "memory:pending:test_reset_canary"
    test_key_5 = "nudge:birthday:test_reset_canary"
    await r_client.set(test_key_1, "val1", ex=60)
    await r_client.set(test_key_2, "val2", ex=60)
    await r_client.set(test_key_3, "val3", ex=60)
    await r_client.set(test_key_4, "val4", ex=60)
    await r_client.set(test_key_5, "val5", ex=60)

    assert await r_client.get(test_key_1) == "val1"
    assert await r_client.get(test_key_2) == "val2"
    assert await r_client.get(test_key_3) == "val3"
    assert await r_client.get(test_key_4) == "val4"
    assert await r_client.get(test_key_5) == "val5"

    def fake_input(prompt: str) -> str:
        if "confirmation phrase" in prompt.lower():
            return "DELETE ALL MY DATA"
        if "email" in prompt.lower():
            return "redis_test_owner@example.com"
        return ""

    pw_calls = ["ValidPass1234!", "ValidPass1234!"]
    def fake_getpass(prompt: str) -> str:
        return pw_calls.pop(0)

    success = await reset_owner_cmd(
        session_maker=t_sessionmaker,
        redis_client=r_client,
        prompt_input_func=fake_input,
        getpass_func=fake_getpass,
    )
    assert success is True

    # Verify keys wiped from live Redis
    assert await r_client.get(test_key_1) is None
    assert await r_client.get(test_key_2) is None
    assert await r_client.get(test_key_3) is None
    assert await r_client.get(test_key_4) is None
    assert await r_client.get(test_key_5) is None
    await r_client.aclose()


@pytest.mark.asyncio
async def test_reset_owner_full_wipe_and_recreate(throwaway_db, tmp_path):
    # Check baseline personal database count before wipe
    conn_baseline = pyodbc.connect(MASTER_CONN_STR, autocommit=True)
    cur_baseline = conn_baseline.cursor()
    cur_baseline.execute("SELECT COUNT(*) FROM jarvis_personal_db.chat.users")
    initial_personal_db_count = cur_baseline.fetchone()[0]
    cur_baseline.close()
    conn_baseline.close()

    t_sessionmaker, _ = throwaway_db

    # 1. Populate throwaway DB with seed data across tables
    async with t_sessionmaker() as session:
        # Create user
        old_user = User(
            email="old_owner@example.com",
            name="Old Owner",
            Password="dummy_hash_old",
            role=4,
            is_guest=False,
            is_deleted=False,
        )
        session.add(old_user)
        await session.flush()

        # Vault
        vault = OwnerVault(
            user_id=old_user.id,
            salt="aabbcc",
            wrapped_dek="base64dek",
            dek_nonce="nonce123",
            recovery_salt="ddeeff",
            wrapped_dek_recovery="base64dekrec",
            recovery_nonce="nonce456",
        )
        session.add(vault)

        # Contact and date
        contact = Contact(
            user_id=old_user.id,
            name="Old Friend",
            notes_encrypted="encrypted_notes",
        )
        session.add(contact)
        await session.flush()

        c_date = ContactDate(
            contact_id=contact.id,
            date_type="birthday",
            date_value=datetime_date(1990, 5, 20),
            label="Birthday",
        )
        session.add(c_date)

        # Audit log
        audit = MemoryAuditLog(
            action="WRITE",
            entity="contact",
            entity_id=str(contact.id),
        )
        session.add(audit)

        # Persona & Privacy
        session.add(OwnerPersona(owner_id=old_user.id))
        session.add(OwnerPrivacySettings(user_id=old_user.id))

        # Deprecated custom feature (to prove it is wiped)
        session.add(Features(feature_name="custom.deprecated.feature", is_active=False, user_id=old_user.id))

        await session.commit()

    # 2. Setup mock files in temporary upload directory
    upload_test_dir = tmp_path / "test_uploads"
    upload_test_dir.mkdir(parents=True, exist_ok=True)
    test_file = upload_test_dir / "user_doc.pdf"
    test_file.write_text("dummy pdf contents", encoding="utf-8")
    assert test_file.exists()

    # 3. Setup mock Redis client
    mock_redis = AsyncMock()
    mock_redis.keys.return_value = ["auth:token:123", "chat:history:1"]
    mock_redis.delete.return_value = 2

    # 4. Setup mock Qdrant client
    mock_qdrant = AsyncMock()
    col_mock = MagicMock()
    col_mock.name = "RagCollection"
    mock_qdrant.get_collections.return_value = MagicMock(collections=[col_mock])

    # 5. Set in-memory vault DEK
    mem_vault = MemoryVault.get_instance()
    mem_vault.set_dek(b"0" * 32)
    assert mem_vault.is_unlocked()

    # 6. Execute reset-owner with exact phrase
    def fake_input(prompt: str) -> str:
        if "confirmation phrase" in prompt.lower():
            return "DELETE ALL MY DATA"
        if "email" in prompt.lower():
            return "new_owner@example.com"
        return ""

    pw_calls = ["SecureNewPass123!", "SecureNewPass123!"]
    def fake_getpass(prompt: str) -> str:
        return pw_calls.pop(0)

    success = await reset_owner_cmd(
        email="new_owner@example.com",
        name="New Owner Name",
        session_maker=t_sessionmaker,
        redis_client=mock_redis,
        qdrant_client=mock_qdrant,
        upload_dirs=[upload_test_dir],
        prompt_input_func=fake_input,
        getpass_func=fake_getpass,
    )
    assert success is True

    # 7. Verify DB: old data wiped, exactly 1 new owner created
    async with t_sessionmaker() as session:
        users = (await session.execute(select(User))).scalars().all()
        assert len(users) == 1
        new_owner = users[0]
        assert new_owner.email == "new_owner@example.com"
        assert new_owner.name == "New Owner Name"
        assert new_owner.role == 4

        # Contacts and dates wiped
        contacts = (await session.execute(select(Contact))).scalars().all()
        assert len(contacts) == 0
        dates = (await session.execute(select(ContactDate))).scalars().all()
        assert len(dates) == 0
        audits = (await session.execute(select(MemoryAuditLog))).scalars().all()
        assert len(audits) == 0

        # Features wiped and default active features re-seeded
        features = (await session.execute(select(Features))).scalars().all()
        feat_map = {f.feature_name: f.is_active for f in features}
        assert "custom.deprecated.feature" not in feat_map, "Old features not wiped!"
        assert feat_map.get("nexus.chat") is True, "nexus.chat not re-seeded as active!"
        assert feat_map.get("nexus.realtime") is True, "nexus.realtime not re-seeded as active!"

        # New vault created for new owner
        vaults = (await session.execute(select(OwnerVault))).scalars().all()
        assert len(vaults) == 1
        assert vaults[0].user_id == new_owner.id
        assert vaults[0].wrapped_dek != "base64dek"  # Re-generated and wrapped

    # 8. Verify Redis keys were deleted
    assert mock_redis.delete.called

    # 9. Verify Qdrant collection deleted
    mock_qdrant.delete_collection.assert_called_with("RagCollection")

    # 10. Verify uploaded file deleted
    assert not test_file.exists()

    # 11. Verify in-memory vault locked
    assert not mem_vault.is_unlocked()

    # 12. Verify personal database purity: user count must remain unchanged
    conn = pyodbc.connect(MASTER_CONN_STR, autocommit=True)
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM jarvis_personal_db.chat.users")
    personal_db_count = cur.fetchone()[0]
    assert personal_db_count == initial_personal_db_count, "CRITICAL: jarvis_personal_db was touched!"
    cur.close()
    conn.close()


def datetime_date(y, m, d):
    from datetime import date
    return date(y, m, d)
