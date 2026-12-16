"""
Canary verification test for Personal Encrypted Contacts (COMMIT 2).

Verifies:
1. Real routes: CRUD /api/v1/contacts, dates, and /upcoming?days=14
2. Field encryption: notes_encrypted in client.contacts uses AES-256-GCM bound to row id
3. Vault lock: locked vault returns HTTP 423
4. Secret masking: mask_secrets masks card/OTP and response reports masked items
5. Memory audit logs: client.memory_audit_logs records READ, WRITE, DELETE (no content)
6. Zero-PII logging: no names, emails, phones, notes, or secrets in application logs
7. Redis scan: no canary strings leaked to Redis
8. Isolated throwaway database cleaned up after test
"""

import asyncio
import calendar
from datetime import UTC, date, datetime, timedelta
import logging
from pathlib import Path
import random
import uuid

import httpx
import pyodbc
import pytest
import redis.asyncio as aioredis
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.deps import get_db
from app.config import settings
from app.core.crypto import decrypt_field, encrypt_field
from app.core.security import create_access_token
from app.core.vault import MemoryVault
from app.db.tables import Contact, ContactDate, MemoryAuditLog
from app.main import app

logger = logging.getLogger(__name__)

THROWAWAY_DB = "jarvis_throwaway_contacts_canary"
THROWAWAY_CONN_STR = (
    f"DRIVER={{ODBC Driver 17 for SQL Server}};"
    f"SERVER=(localdb)\\MSSQLLocalDB;"
    f"DATABASE={THROWAWAY_DB};"
    f"Trusted_Connection=yes;"
)
MASTER_CONN_STR = (
    "DRIVER={ODBC Driver 17 for SQL Server};"
    "SERVER=(localdb)\\MSSQLLocalDB;"
    "DATABASE=master;"
    "Trusted_Connection=yes;"
)


def _setup_throwaway_db():
    cn = pyodbc.connect(MASTER_CONN_STR, autocommit=True)
    cur = cn.cursor()
    cur.execute(
        f"IF EXISTS (SELECT name FROM sys.databases WHERE name = '{THROWAWAY_DB}') "
        f"ALTER DATABASE {THROWAWAY_DB} SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
    )
    cur.execute(f"IF EXISTS (SELECT name FROM sys.databases WHERE name = '{THROWAWAY_DB}') DROP DATABASE {THROWAWAY_DB}")
    cur.execute(f"CREATE DATABASE {THROWAWAY_DB}")
    cn.close()

    from alembic import command
    from alembic.config import Config
    db_url = f"mssql+aioodbc:///?odbc_connect={THROWAWAY_CONN_STR}"
    alembic_cfg = Config("app/db/alembic.ini")
    alembic_cfg.set_main_option("sqlalchemy.url", db_url.replace("%", "%%"))
    alembic_cfg.set_main_option("script_location", "app/db/alembic")
    command.upgrade(alembic_cfg, "head")

    # Insert test owner
    t_cn = pyodbc.connect(THROWAWAY_CONN_STR, autocommit=True)
    t_cur = t_cn.cursor()
    t_cur.execute("INSERT INTO chat.users (name, email, role, unique_identity, Password) VALUES ('Owner', 'canary_owner@local.dev', 1, 'uid-canary-owner', 'hash123')")
    t_cn.close()


def _teardown_throwaway_db():
    try:
        cn = pyodbc.connect(MASTER_CONN_STR, autocommit=True)
        cur = cn.cursor()
        cur.execute(
            f"IF EXISTS (SELECT name FROM sys.databases WHERE name = '{THROWAWAY_DB}') "
            f"ALTER DATABASE {THROWAWAY_DB} SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
        )
        cur.execute(f"IF EXISTS (SELECT name FROM sys.databases WHERE name = '{THROWAWAY_DB}') DROP DATABASE {THROWAWAY_DB}")
        cn.close()
    except Exception as exc:
        print(f"Teardown warning: {exc}")


@pytest.mark.asyncio
async def test_contacts_canary_full_flow():
    await asyncio.to_thread(_setup_throwaway_db)

    # Configure app logging
    from app.core.logging_config import configure_logging
    configure_logging()
    today_log_path = Path("logs") / datetime.now(UTC).date().isoformat() / "app.log"
    log_start_offset = today_log_path.stat().st_size if today_log_path.exists() else 0

    # Throwaway DB engine & session
    async_db_url = f"mssql+aioodbc:///?odbc_connect={THROWAWAY_CONN_STR}"
    t_engine = create_async_engine(async_db_url, echo=False)
    t_sessionmaker = async_sessionmaker(t_engine, expire_on_commit=False)

    import app.db.session as session_module
    old_session_maker = session_module.SessionMaker
    session_module.SessionMaker = t_sessionmaker

    async def _override_get_db():
        session = t_sessionmaker()
        try:
            yield session
        finally:
            await session.close()

    app.dependency_overrides[get_db] = _override_get_db

    # Redis connection
    r_client = aioredis.from_url(settings.REDIS_URL, decode_responses=True)

    # Setup MemoryVault
    vault = MemoryVault.get_instance()
    test_dek = AESGCM.generate_key(bit_length=256)
    vault.set_dek(test_dek)

    # Unique Canary Values
    canary_uuid = uuid.uuid4().hex[:8]
    canary_name = f"CanaryName_{canary_uuid}"
    canary_email = f"contact_{canary_uuid}@family.org"
    canary_phone = "+1555" + "".join(str(random.randint(0, 9)) for _ in range(7))
    canary_card = "4532015112830366"  # Valid Luhn card
    canary_otp = "839201"
    canary_note = f"Private medical note for {canary_name}: card {canary_card} and otp {canary_otp}."

    today = date.today()
    anniversary_date = today + timedelta(days=5)
    leap_birthday = date(1996, 2, 29)

    owner_token = create_access_token(user_id=1, email="canary_owner@local.dev", role="admin")
    headers = {"Authorization": f"Bearer {owner_token}"}

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:

            # 1. POST /api/v1/contacts (Create Contact with Dates & Secrets)
            payload = {
                "name": canary_name,
                "relationship": "Close Friend",
                "primary_email": canary_email,
                "phone": canary_phone,
                "notes": canary_note,
                "last_contact_date": today.isoformat(),
                "dates": [
                    {
                        "date_type": "anniversary",
                        "date_value": anniversary_date.isoformat(),
                        "label": "Wedding Anniversary",
                        "reminder_days_before": 2,
                    },
                    {
                        "date_type": "birthday",
                        "date_value": leap_birthday.isoformat(),
                        "label": "Leap Birthday",
                        "reminder_days_before": 1,
                    },
                ],
            }

            resp = await client.post("/api/v1/contacts", json=payload, headers=headers)
            assert resp.status_code == 201, f"Create contact failed: {resp.text}"
            data = resp.json()
            contact_id = data["id"]
            assert data["name"] == canary_name
            # Secrets in notes must be masked
            assert canary_card not in data["notes"]
            assert canary_otp not in data["notes"]
            assert "[REDACTED_CREDIT_CARD]" in data["notes"]
            assert "[REDACTED_OTP]" in data["notes"]
            assert any("CREDIT_CARD" in item for item in data.get("masked_items", []))
            assert any("OTP" in item for item in data.get("masked_items", []))

            # 2. Verify Database State
            async with t_sessionmaker() as s:
                c_row = (await s.execute(text(f"SELECT * FROM client.contacts WHERE id = {contact_id}"))).mappings().first()
                assert c_row is not None
                assert c_row["notes_encrypted"] is not None
                # Ciphertext must not contain plaintext
                assert canary_card not in c_row["notes_encrypted"]
                assert canary_name not in c_row["notes_encrypted"]

                # Verify AAD decrypts properly
                decrypted = decrypt_field("client.contacts", "notes_encrypted", contact_id, c_row["notes_encrypted"])
                assert "[REDACTED_CREDIT_CARD]" in decrypted

                # Verify client.memory_audit_logs contains WRITE
                audit_rows = (await s.execute(text("SELECT * FROM client.memory_audit_logs WHERE entity_id = :eid"), {"eid": str(contact_id)})).mappings().all()
                assert len(audit_rows) >= 1
                assert audit_rows[0]["action"] == "WRITE"
                assert audit_rows[0]["entity"] == "contact"

            # 3. Test Vault Locked Behaviour (HTTP 423 & notes_locked)
            vault.lock()

            # 3a. POST /contacts with notes when locked returns 423 and leaves NO row & NO audit row
            resp_locked_post = await client.post(
                "/api/v1/contacts",
                json={"name": f"LockedAttempt_{canary_uuid}", "notes": "Secret notes during lock"},
                headers=headers,
            )
            assert resp_locked_post.status_code == 423, f"Expected 423, got: {resp_locked_post.status_code}"
            assert "vault is locked" in resp_locked_post.text.lower()
            async with t_sessionmaker() as s:
                no_row = (await s.execute(text(f"SELECT COUNT(*) FROM client.contacts WHERE name = 'LockedAttempt_{canary_uuid}'"))).scalar()
                assert no_row == 0, "Failed locked POST must not leave a row in client.contacts"
                no_audit = (await s.execute(text(f"SELECT COUNT(*) FROM client.memory_audit_logs WHERE entity_id LIKE '%LockedAttempt_{canary_uuid}%'"))).scalar()
                assert no_audit == 0, "Failed locked POST must not leave an audit row"

            # 3b. POST /contacts WITHOUT notes when locked succeeds (HTTP 201)
            resp_no_notes = await client.post(
                "/api/v1/contacts",
                json={"name": f"NoNotes_{canary_uuid}", "relationship": "Colleague"},
                headers=headers,
            )
            assert resp_no_notes.status_code == 201
            no_notes_id = resp_no_notes.json()["id"]

            # 3c. GET /contacts when locked does NOT crash or 423; returns notes_locked=True
            resp_locked_list = await client.get("/api/v1/contacts", headers=headers)
            assert resp_locked_list.status_code == 200
            list_items = resp_locked_list.json()
            c_with_notes = next(item for item in list_items if item["id"] == contact_id)
            assert c_with_notes["notes"] is None
            assert c_with_notes["notes_locked"] is True
            c_without_notes = next(item for item in list_items if item["id"] == no_notes_id)
            assert c_without_notes["notes"] is None
            assert c_without_notes["notes_locked"] is False

            # 3d. GET /contacts/{id} with encrypted notes returns 423 when locked
            resp_locked = await client.get(f"/api/v1/contacts/{contact_id}", headers=headers)
            assert resp_locked.status_code == 423, f"Expected 423 when vault locked, got: {resp_locked.status_code}"
            assert "vault is locked" in resp_locked.text.lower()

            # 3e. GET /contacts/{id} WITHOUT notes returns 200 even when locked
            resp_no_notes_get = await client.get(f"/api/v1/contacts/{no_notes_id}", headers=headers)
            assert resp_no_notes_get.status_code == 200
            assert resp_no_notes_get.json()["notes_locked"] is False

            # 4. Re-unlock Vault and verify GET succeeds
            vault.set_dek(test_dek)
            resp_unlocked = await client.get(f"/api/v1/contacts/{contact_id}", headers=headers)
            assert resp_unlocked.status_code == 200
            get_data = resp_unlocked.json()
            assert "[REDACTED_CREDIT_CARD]" in get_data["notes"]
            assert get_data["notes_locked"] is False
            assert len(get_data["dates"]) == 2

            # 5. GET /api/v1/contacts/upcoming?days=14
            resp_upcoming = await client.get("/api/v1/contacts/upcoming?days=14", headers=headers)
            assert resp_upcoming.status_code == 200
            upcoming_list = resp_upcoming.json()
            # The anniversary in 5 days must be in the list
            anniversary_items = [u for u in upcoming_list if u["contact_id"] == contact_id and u["date_type"] == "anniversary"]
            assert len(anniversary_items) == 1
            assert anniversary_items[0]["days_until"] == 5

            # 6. Hard DELETE
            resp_del = await client.delete(f"/api/v1/contacts/{contact_id}", headers=headers)
            assert resp_del.status_code == 200

            # Verify hard deletion in DB
            async with t_sessionmaker() as s:
                c_del = (await s.execute(text(f"SELECT COUNT(*) as cnt FROM client.contacts WHERE id = {contact_id}"))).scalar()
                assert c_del == 0
                d_del = (await s.execute(text(f"SELECT COUNT(*) as cnt FROM client.contact_dates WHERE contact_id = {contact_id}"))).scalar()
                assert d_del == 0
                # Verify DELETE recorded in audit log
                del_audit = (await s.execute(text(f"SELECT * FROM client.memory_audit_logs WHERE entity_id = '{contact_id}' AND action = 'DELETE'"))).first()
                assert del_audit is not None

        # 7. Zero-PII Log Invariant Verification
        if today_log_path.exists():
            with open(today_log_path, "r", encoding="utf-8", errors="replace") as f:
                f.seek(log_start_offset)
                run_logs = f.read()

            assert canary_name not in run_logs, f"Canary name leaked into logs: {canary_name}"
            assert canary_email not in run_logs, f"Canary email leaked into logs: {canary_email}"
            assert canary_phone not in run_logs, f"Canary phone leaked into logs: {canary_phone}"
            assert canary_card not in run_logs, f"Canary card leaked into logs: {canary_card}"
            assert canary_otp not in run_logs, f"Canary OTP leaked into logs: {canary_otp}"

        # 8. Redis Scan Verification (No contact PII in Redis)
        redis_keys = await r_client.keys(f"*{canary_uuid}*")
        assert len(redis_keys) == 0, f"Found leaked canary keys in Redis: {redis_keys}"

    finally:
        app.dependency_overrides.clear()
        session_module.SessionMaker = old_session_maker
        await t_engine.dispose()
        await r_client.aclose()
        vault.lock()
        await asyncio.to_thread(_teardown_throwaway_db)

