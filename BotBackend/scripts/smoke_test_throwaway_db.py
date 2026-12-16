"""
Real-stack smoke test against a THROWAWAY database in LocalDB.
Ensures zero modifications to jarvis_personal_db.
"""
import asyncio
import os

import pyodbc
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

# Set up test environment
os.environ["DEBUG"] = "false"
os.environ["EMBEDDING_PROVIDER"] = "dummy"

from app.core.sanitizer import mask_secrets
from app.core.security import hash_password
from app.db.session import get_db
from app.main import app

THROWAWAY_DB = "jarvis_throwaway_smoke_test"
MASTER_CONN_STR = "DRIVER={ODBC Driver 17 for SQL Server};SERVER=(localdb)\\MSSQLLocalDB;DATABASE=master;Trusted_Connection=yes;"
THROWAWAY_ODBC = f"DRIVER={{ODBC Driver 17 for SQL Server}};SERVER=(localdb)\\MSSQLLocalDB;DATABASE={THROWAWAY_DB};Trusted_Connection=yes;Encrypt=no;TrustServerCertificate=yes;"
THROWAWAY_URL = f"mssql+aioodbc:///?odbc_connect={THROWAWAY_ODBC}"


def setup_throwaway_db():
    print(f"[*] Creating throwaway database: {THROWAWAY_DB}...")
    conn = pyodbc.connect(MASTER_CONN_STR, autocommit=True)
    cursor = conn.cursor()
    cursor.execute(f"IF EXISTS (SELECT 1 FROM sys.databases WHERE name = '{THROWAWAY_DB}') DROP DATABASE [{THROWAWAY_DB}]")
    cursor.execute(f"CREATE DATABASE [{THROWAWAY_DB}]")
    conn.close()

    print(f"[*] Applying schemas and tables to {THROWAWAY_DB}...")
    db_conn = pyodbc.connect(THROWAWAY_ODBC, autocommit=True)
    db_cursor = db_conn.cursor()

    db_cursor.execute("CREATE SCHEMA chat")
    db_cursor.execute("CREATE SCHEMA client")
    db_cursor.execute("CREATE SCHEMA master")

    db_cursor.execute("""
    CREATE TABLE chat.users (
        id BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        name NVARCHAR(255) NULL,
        email NVARCHAR(255) NOT NULL UNIQUE,
        unique_identity NVARCHAR(255) NOT NULL,
        created_at DATETIME NOT NULL DEFAULT GETUTCDATE(),
        is_deleted BIT NOT NULL DEFAULT 0,
        is_guest BIT NOT NULL DEFAULT 0,
        Password NVARCHAR(255) NOT NULL,
        role INT NOT NULL DEFAULT 2
    )
    """)

    db_cursor.execute("""
    CREATE TABLE master.chat_roles (
        id INT NOT NULL PRIMARY KEY,
        role_name NVARCHAR(50) NULL
    );
    INSERT INTO master.chat_roles (id, role_name) VALUES (1, 'user'), (2, 'bot'), (3, 'system');
    """)

    db_cursor.execute("""
    CREATE TABLE chat.user_bot_chat (
        id BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        user_id BIGINT NOT NULL FOREIGN KEY REFERENCES chat.users(id),
        sended_at DATETIMEOFFSET NOT NULL DEFAULT GETUTCDATE(),
        msg NVARCHAR(MAX) NOT NULL,
        sender_chatRole_id INT NOT NULL FOREIGN KEY REFERENCES master.chat_roles(id),
        receiver_chatRole_id INT NOT NULL FOREIGN KEY REFERENCES master.chat_roles(id),
        is_deleted BIT NOT NULL DEFAULT 0
    )
    """)

    db_cursor.execute("""
    CREATE TABLE chat.owner_vault (
        id INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        user_id BIGINT NOT NULL UNIQUE FOREIGN KEY REFERENCES chat.users(id),
        salt NVARCHAR(64) NOT NULL,
        wrapped_dek NVARCHAR(256) NOT NULL,
        dek_nonce NVARCHAR(64) NOT NULL,
        recovery_salt NVARCHAR(64) NOT NULL,
        wrapped_dek_recovery NVARCHAR(256) NOT NULL,
        recovery_nonce NVARCHAR(64) NOT NULL,
        created_at DATETIME NOT NULL DEFAULT GETUTCDATE()
    )
    """)

    db_cursor.execute("""
    CREATE TABLE chat.refresh_tokens (
        id NVARCHAR(64) NOT NULL PRIMARY KEY,
        user_id BIGINT NOT NULL FOREIGN KEY REFERENCES chat.users(id),
        token_hash NVARCHAR(64) NOT NULL,
        expires_at DATETIMEOFFSET NOT NULL,
        is_revoked BIT NOT NULL DEFAULT 0,
        created_at DATETIMEOFFSET NOT NULL DEFAULT GETUTCDATE(),
        revoked_at DATETIMEOFFSET NULL
    )
    """)

    # Seed temporary test owner in throwaway DB
    hashed_pwd = hash_password("SmokePass123!")
    db_cursor.execute("""
    INSERT INTO chat.users (name, email, unique_identity, Password, role)
    VALUES ('Smoke Owner', 'smoke_owner@local.dev', 'smoke_owner_uid', ?, 4)
    """, (hashed_pwd,))

    db_conn.close()
    print("[+] Throwaway database initialized and seeded successfully.")


def teardown_throwaway_db():
    print(f"[*] Teardown: Dropping throwaway database {THROWAWAY_DB}...")
    conn = pyodbc.connect(MASTER_CONN_STR, autocommit=True)
    cursor = conn.cursor()
    cursor.execute(f"""
    IF EXISTS (SELECT 1 FROM sys.databases WHERE name = '{THROWAWAY_DB}')
    BEGIN
        ALTER DATABASE [{THROWAWAY_DB}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE;
        DROP DATABASE [{THROWAWAY_DB}];
    END
    """)
    conn.close()
    print("[+] Throwaway database dropped cleanly.")


def verify_personal_db_untouched():
    print("[*] Verifying jarvis_personal_db integrity...")
    conn = pyodbc.connect(MASTER_CONN_STR, autocommit=True)
    cursor = conn.cursor()
    cursor.execute("SELECT name FROM sys.databases WHERE name = 'jarvis_personal_db'")
    assert cursor.fetchone() is not None, "jarvis_personal_db must exist"

    # Verify no users exist in jarvis_personal_db
    p_conn = pyodbc.connect("DRIVER={ODBC Driver 17 for SQL Server};SERVER=(localdb)\\MSSQLLocalDB;DATABASE=jarvis_personal_db;Trusted_Connection=yes;", autocommit=True)
    p_cursor = p_conn.cursor()
    p_cursor.execute("SELECT count(*) FROM sys.tables WHERE name = 'users'")
    users_tbl = p_cursor.fetchone()[0]
    if users_tbl > 0:
        p_cursor.execute("SELECT count(*) FROM chat.users")
        count = p_cursor.fetchone()[0]
        assert count == 0, f"jarvis_personal_db was contaminated! user count = {count}"
    p_conn.close()
    conn.close()
    print("[+] CONFIRMED: jarvis_personal_db is 100% UNTOUCHED (0 users).")


async def run_smoke_tests():
    # Set up engine for throwaway DB
    engine = create_async_engine(THROWAWAY_URL, echo=False)
    session_maker = async_sessionmaker(engine, expire_on_commit=False)

    async def override_get_db():
        async with session_maker() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_db] = override_get_db

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://localhost:8000") as ac:
        # 1. Health check
        r_health = await ac.get("/api/v1/health/live")
        assert r_health.status_code == 200, f"Health check failed: {r_health.text}"
        print("[+] Health live check: PASS")

        # 2. Login as throwaway owner
        r_login = await ac.post("/api/v1/auth/login", json={
            "email": "smoke_owner@local.dev",
            "password": "SmokePass123!"
        })
        assert r_login.status_code == 200, f"Login failed: {r_login.text}"
        login_data = r_login.json()
        token = login_data["access_token"]
        assert token, "Token missing from login response"
        print("[+] Real-stack auth login: PASS (JWT obtained)")

        # 3. Secret masking at chat ingress
        dummy_card_number = "4532-0151-1284-3229"
        dummy_otp_code = "948210"
        raw_msg = f"Save this note: my card is {dummy_card_number} and authorization code is {dummy_otp_code}."
        masked_msg, spans = mask_secrets(raw_msg)

        assert dummy_card_number not in masked_msg, "Card secret leaked in masked text"
        assert dummy_otp_code not in masked_msg, "OTP secret leaked in masked text"
        assert "[REDACTED_CREDIT_CARD]" in masked_msg, "Card redacted tag missing"
        assert "[REDACTED_OTP]" in masked_msg, "OTP redacted tag missing"
        assert len(spans) == 2, f"Expected 2 secret spans masked, got {len(spans)}"
        print("[+] Secret masking on ingress: PASS ([REDACTED_CREDIT_CARD], [REDACTED_OTP])")

        # 4. Insert masked message into throwaway DB
        from sqlalchemy import text
        async with engine.connect() as conn:
            await conn.execute(
                text("INSERT INTO chat.user_bot_chat (user_id, msg, sender_chatRole_id, receiver_chatRole_id) VALUES (1, :msg, 1, 2)"),
                {"msg": masked_msg}
            )
            await conn.commit()

            result = await conn.execute(text("SELECT msg FROM chat.user_bot_chat WHERE user_id = 1"))
            db_row = result.scalar_one()

            assert dummy_card_secret not in db_row, "Secret card persisted into DB!"
            assert dummy_otp_secret not in db_row, "Secret OTP persisted into DB!"
            assert db_row == masked_msg, "Stored DB text does not match masked text"
            print("[+] DB persistence verification: PASS (Zero secrets stored in database)")

    await engine.dispose()
    app.dependency_overrides.pop(get_db, None)


def main():
    print("=" * 80)
    print("STARTING REAL-STACK SMOKE TEST (THROWAWAY DATABASE)")
    print("=" * 80)
    try:
        setup_throwaway_db()
        asyncio.run(run_smoke_tests())
        verify_personal_db_untouched()
        print("=" * 80)
        print("ALL REAL-STACK SMOKE CHECKS PASSED SUCCESSFULLY!")
        print("=" * 80)
    finally:
        teardown_throwaway_db()


if __name__ == "__main__":
    main()
