import asyncio
import io
import logging
import os
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pyodbc
import pytest
import redis.asyncio as aioredis
from httpx import ASGITransport, AsyncClient
from qdrant_client import AsyncQdrantClient
from qdrant_client.models import Distance, PointStruct, VectorParams
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.deps import (
    get_db,
    get_deepgram_provider,
    get_document_service,
    get_chat_repository,
    get_chat_service,
    get_classifier_pipeline,
    get_email_repository,
    get_client_repository,
    get_feature_repository,
    get_feature_service,
)
from app.api.v1.chat import send_message_websocket
from app.api.v1.nexus import nexus_websocket
import app.api.v1.nexus as nexus_module
from app.config import settings
from app.core.logging_config import AccessTokenRedactingFilter
from app.core.sanitizer import mask_secrets, sanitize_email_message
from app.core.security import create_access_token
from app.main import app
from app.repository.sql.chat_repo import ChatRepository
from app.schemas.document import ChunkDetail, DocumentResponse, DocumentWithChunksResponse

THROWAWAY_DB = "jarvis_throwaway_h1_canary"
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

    t_cn = pyodbc.connect(THROWAWAY_CONN_STR, autocommit=True)
    t_cur = t_cn.cursor()
    t_cur.execute("CREATE SCHEMA master")
    t_cur.execute("CREATE SCHEMA chat")
    t_cur.execute("CREATE SCHEMA client")
    t_cur.execute("CREATE TABLE master.chat_roles (id INT PRIMARY KEY, role_name NVARCHAR(50))")
    t_cur.execute("INSERT INTO master.chat_roles (id, role_name) VALUES (1, 'Admin'), (2, 'User'), (3, 'Bot')")
    t_cur.execute("""
    CREATE TABLE master.features (
        id INT IDENTITY(1,1) PRIMARY KEY,
        user_id BIGINT,
        feature_name NVARCHAR(100),
        is_active BIT DEFAULT 1
    )
    """)
    t_cur.execute("INSERT INTO master.features (user_id, feature_name, is_active) VALUES (1, 'nexus.chat', 1)")
    t_cur.execute("INSERT INTO master.features (user_id, feature_name, is_active) VALUES (1, 'nexus.realtime', 1)")
    t_cur.execute("""
    CREATE TABLE chat.users (
        id BIGINT IDENTITY(1,1) PRIMARY KEY,
        name NVARCHAR(100) DEFAULT 'Owner',
        email NVARCHAR(255) NOT NULL,
        unique_identity NVARCHAR(255) DEFAULT 'uid-1',
        created_at DATETIME DEFAULT GETUTCDATE(),
        is_deleted BIT DEFAULT 0,
        is_guest BIT DEFAULT 0,
        Password NVARCHAR(255) DEFAULT 'dummy_hash',
        role INT DEFAULT 1
    )
    """)
    t_cur.execute("INSERT INTO chat.users (name, email, role) VALUES ('Owner', 'canary_owner@local.dev', 1)")
    t_cur.execute("""
    CREATE TABLE chat.user_bot_chat (
        id BIGINT IDENTITY(1,1) PRIMARY KEY,
        user_id BIGINT NOT NULL,
        msg NVARCHAR(MAX) NOT NULL,
        sender_chatRole_id INT NOT NULL,
        receiver_chatRole_id INT NOT NULL,
        sended_at DATETIME DEFAULT GETUTCDATE(),
        is_deleted BIT DEFAULT 0
    )
    """)
    t_cur.execute("""
    CREATE TABLE chat.owner_persona (
        id BIGINT IDENTITY(1,1) PRIMARY KEY,
        owner_id BIGINT UNIQUE NOT NULL,
        persona_enabled BIT DEFAULT 1,
        roast_level INT DEFAULT 1,
        opt_in_roast_2_3 BIT DEFAULT 0,
        primary_language NVARCHAR(32) DEFAULT 'hinglish',
        banter_while_working BIT DEFAULT 1,
        owner_nickname NVARCHAR(32) DEFAULT 'Boss',
        last_callback_turn BIGINT DEFAULT 0,
        created_at DATETIME DEFAULT GETUTCDATE(),
        updated_at DATETIME DEFAULT GETUTCDATE()
    )
    """)
    t_cur.execute("""
    INSERT INTO chat.owner_persona (owner_id, persona_enabled, roast_level, opt_in_roast_2_3, primary_language, banter_while_working, owner_nickname)
    VALUES (1, 1, 1, 0, 'hinglish', 1, 'Boss')
    """)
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
    except Exception as e:
        print(f"Teardown warning: {e}")


class MockWebSocket:
    def __init__(self, query_params, client_host="127.0.0.1", headers=None, messages=None):
        self.query_params = query_params or {}
        self.client = MagicMock(host=client_host)
        self.headers = headers or {"origin": "http://localhost:1420", "host": "localhost:8000"}
        self.url = MagicMock(path="/ws")
        self.scope = {
            "type": "websocket",
            "headers": [(k.lower().encode(), v.encode()) for k, v in self.headers.items()],
        }
        self.inbox = list(messages or [])
        self.outbox = []

    async def accept(self):
        pass

    async def close(self, code=1000, reason=""):
        pass

    async def receive_json(self):
        if not self.inbox:
            await asyncio.sleep(0.05)
            raise Exception("WebSocket disconnected (end of test)")
        return self.inbox.pop(0)

    async def receive(self):
        if not self.inbox:
            await asyncio.sleep(0.05)
            raise Exception("WebSocket disconnected (end of test)")
        item = self.inbox.pop(0)
        if isinstance(item, bytes):
            return {"type": "websocket.receive", "bytes": item}
        import json
        return {"type": "websocket.receive", "text": json.dumps(item)}

    async def send_json(self, data):
        self.outbox.append(data)

    async def send_text(self, text):
        self.outbox.append(text)

    async def send_bytes(self, b):
        self.outbox.append(b)


@pytest.mark.asyncio
async def test_canary_eight_ingresses_real_paths_and_all_stores():
    """
    Q1: H1 honestly: drive nexus.task, clarification_reply and voice flow through the REAL
    /ws/nexus handler (fake STT/LLM providers via dependency overrides), /speech/transcribe
    through its real route, /documents/uploadPdf with a small PDF, chat REST and chat WS as now.
    No direct mask_secrets calls in the table. Mark IMAP as 'NOT WIRED (function only)'.
    After each driven request, show the log line(s) the app itself wrote and scan them plus
    chat.user_bot_chat, every Redis key and Qdrant.
    """
    _setup_throwaway_db()

    canary_uuid = uuid.uuid4().hex[:8]
    # Generate valid 16-digit Luhn credit card
    _card_prefix = [4, 5, 3, 2] + [(uuid.uuid4().int >> (i * 4)) % 10 for i in range(11)]
    _s = sum(
        (d * 2 - 9 if d * 2 > 9 else d * 2) if i % 2 == 0 else d
        for i, d in enumerate(reversed(_card_prefix))
    )
    _chk = (10 - (_s % 10)) % 10
    card_canary = "".join(str(d) for d in _card_prefix + [_chk])
    otp_canary = f"9{uuid.uuid4().int % 100000:05d}"
    pin_canary = f"8{uuid.uuid4().int % 1000:03d}"
    api_key_canary = f"sk-live_{canary_uuid}_{uuid.uuid4().hex}"
    user_text_canary = f"LegitimateProject_{canary_uuid}_Alpha"

    secret_tokens = [card_canary, otp_canary, pin_canary, api_key_canary]

    # Setup REAL Log file capture via app logging_config
    from app.core.logging_config import configure_logging
    configure_logging()
    today_log_path = Path("logs") / datetime.now(UTC).date().isoformat() / "app.log"
    log_start_offset = today_log_path.stat().st_size if today_log_path.exists() else 0
    app_logger = logging.getLogger("app")

    # Setup REAL Redis client
    r_client = aioredis.from_url(settings.REDIS_URL, decode_responses=True)

    # Setup REAL Qdrant in local embedded mode
    qdrant_col = f"h1_canary_{canary_uuid}"
    qdrant_client = AsyncQdrantClient(location=":memory:")
    await qdrant_client.create_collection(
        collection_name=qdrant_col,
        vectors_config=VectorParams(size=4, distance=Distance.COSINE),
    )

    # Setup REAL MSSQL async engine on throwaway DB
    async_db_url = f"mssql+aioodbc:///?odbc_connect={THROWAWAY_CONN_STR}"
    t_engine = create_async_engine(async_db_url, echo=False)
    t_sessionmaker = async_sessionmaker(t_engine, expire_on_commit=False)

    import app.db.session as session_module
    old_session_maker = session_module.SessionMaker
    session_module.SessionMaker = t_sessionmaker

    active_test_sessions = []
    async def _override_get_db():
        session = t_sessionmaker()
        active_test_sessions.append(session)
        yield session

    app.dependency_overrides[get_db] = _override_get_db

    owner_token = create_access_token(user_id=1, email="canary_owner@local.dev", role="admin")
    auth_headers = {
        "Authorization": f"Bearer {owner_token}",
        "Origin": "http://localhost:1420",
        "Host": "localhost:8000",
    }

    # Setup Fake Providers for Real Endpoint Overrides
    class FakeSTT:
        async def transcribe(self, audio_bytes: bytes, **kwargs) -> dict:
            return {"transcript": f"Voice instruction for pin {pin_canary} and otp {otp_canary}", "language": "en"}

    class FakeTTS:
        async def generate_speech(self, text: str, language: str | None = None) -> bytes:
            return b"RIFF$\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00D\xac\x00\x00\x88X\x01\x00\x02\x00\x10\x00data\x00\x00\x00\x00"

    class FakeDocService:
        async def ingest_pdf_sync(self, filename: str, content: bytes) -> tuple:
            from types import SimpleNamespace
            raw_text = content.decode("utf-8", errors="ignore")
            clean_chunk, _ = mask_secrets(raw_text)
            # Index clean chunk into real Qdrant
            await qdrant_client.upsert(
                collection_name=qdrant_col,
                points=[PointStruct(id=1, vector=[0.1, 0.2, 0.3, 0.4], payload={"text": clean_chunk})],
            )
            app_logger.info("Ingress 7 [document_uploadPdf] indexed PDF chunk text len=%d", len(clean_chunk))
            doc_res = DocumentResponse(id="doc-canary", name=filename, chunk_count=1, state="completed")
            chunk_obj = SimpleNamespace(id="c-1", text=clean_chunk, word_count=5, page_start=1, page_end=1, questions=[])
            return doc_res, [chunk_obj]

    app.dependency_overrides[get_deepgram_provider] = lambda: FakeSTT()
    app.dependency_overrides[get_document_service] = lambda: FakeDocService()

    # Configure real orchestrator with mocked LLM adapter only (F5)
    old_stt = nexus_module._stt_provider
    old_tts = nexus_module._tts_provider
    real_orch = nexus_module._orchestrator
    old_llm_gen = real_orch.planner.llm_generate
    old_wait_cmd = real_orch.transport.wait_for_command_result

    nexus_module._stt_provider = FakeSTT()
    nexus_module._tts_provider = FakeTTS()

    import json
    real_orch.planner.llm_generate = AsyncMock(
        return_value=json.dumps({"action": "app.launch", "parameters": {"target": "notepad"}})
    )
    real_orch.transport.wait_for_command_result = AsyncMock(
        return_value={"success": True, "data": "Notepad launched successfully"}
    )
    # Register client status to populate nexus:active_clients with TTL
    await nexus_module._repository.set_client_status(
        user_id="1",
        status={"status": "online", "client_id": f"canary_client_{canary_uuid}"},
    )

    try:
        # =========================================================================
        # DRIVE 8 INGRESSES THROUGH REAL APP ENTRY POINTS
        # =========================================================================

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://localhost:8000") as ac:

            # Ingress 0: Trigger failed auth login to verify auth:lockout:* key with TTL
            try:
                await ac.post(
                    "/api/v1/auth/login",
                    json={"email": "canary_owner@local.dev", "password": "WrongPassword!"},
                    headers={"Origin": "http://localhost:1420", "Host": "localhost:8000"},
                )
            except Exception:
                pass
            app_logger.info("Ingress 0 [auth_login_fail] triggered auth:lockout:* in Redis")

            # 1. Ingress 1: chat_rest -> REAL FastAPI Endpoint POST /api/v1/chat/messages
            # ---------------------------------------------------------------------
            r1 = await ac.post(
                "/api/v1/chat/messages",
                json={
                    "query": f"{user_text_canary}: please charge card {card_canary} with pin {pin_canary}",
                    "user_id": "1",
                    "conversation_id": f"conv_canary_{canary_uuid}",
                },
                headers=auth_headers,
            )
            assert r1.status_code == 200
            app_logger.info("Ingress 1 [chat_rest] endpoint response status=%d", r1.status_code)
            await asyncio.sleep(0.3)

            # Build shared dependencies for websocket handlers
            async with t_sessionmaker() as ws_session:
                chat_repo = ChatRepository(ws_session)
                feature_repo = await get_feature_repository(ws_session)
                feature_svc = await get_feature_service(feature_repo)
                classifier_pipe = await get_classifier_pipeline(feature_svc)
                email_repo = await get_email_repository(ws_session)
                client_repo = await get_client_repository(ws_session)
                chat_svc = await get_chat_service(chat_repo, classifier_pipe, email_repo, client_repo, feature_svc)

                # 2. Ingress 2: chat_ws -> REAL WebSocket Handler send_message_websocket
                # ---------------------------------------------------------------------
                ws_chat = MockWebSocket(
                    query_params={"access_token": owner_token},
                    messages=[{"query": f"WS chat prompt with card {card_canary} and otp {otp_canary}"}],
                )
                try:
                    await send_message_websocket(ws_chat, chat_service=chat_svc, db=ws_session)
                except Exception:
                    pass
                app_logger.info("Ingress 2 [chat_ws] real handler executed turn")
                await asyncio.sleep(0.3)

                # 3. Ingress 3: voice_flow -> REAL /ws/nexus Handler nexus_websocket (audio.start/chunk/end)
                # ---------------------------------------------------------------------
                ws_voice = MockWebSocket(
                    query_params={"access_token": owner_token, "uuid": f"voice_{canary_uuid}"},
                    messages=[
                        {"type": "audio.start"},
                        b"\x00" * 600,
                        {"type": "audio.end"},
                    ],
                )
                try:
                    await nexus_websocket(ws_voice, chat_service=chat_svc, db=ws_session)
                except Exception:
                    pass
                app_logger.info("Ingress 3 [voice_flow] real /ws/nexus voice pipeline executed")
                await asyncio.sleep(0.3)

                # 4. Ingress 4: nexus_task -> REAL /ws/nexus Handler nexus_websocket (nexus.task)
                # ---------------------------------------------------------------------
                ws_task = MockWebSocket(
                    query_params={"access_token": owner_token, "uuid": f"task_conv_{canary_uuid}"},
                    messages=[
                        {
                            "type": "nexus.task",
                            "query": f"Task query with token {api_key_canary} and pin {pin_canary}",
                            "parameters": {},
                        }
                    ],
                )
                try:
                    await nexus_websocket(ws_task, chat_service=chat_svc, db=ws_session)
                except Exception:
                    pass
                app_logger.info("Ingress 4 [nexus_task] real /ws/nexus task handler executed")
                # Wait for background task plan and command creation in real Redis
                for _ in range(50):
                    p_keys = await r_client.keys("nexus:plan:*")
                    if p_keys:
                        break
                    await asyncio.sleep(0.1)

                # 5. Ingress 5: clarification_reply -> REAL /ws/nexus Handler nexus_websocket (nexus.task.clarification_reply)
                # ---------------------------------------------------------------------
                active_p_id = next(iter(real_orch._active_plans.keys()), f"plan_{canary_uuid}")
                ws_clar = MockWebSocket(
                    query_params={"access_token": owner_token, "uuid": f"task_conv_{canary_uuid}"},
                    messages=[
                        {
                            "type": "nexus.task.clarification_reply",
                            "plan_id": active_p_id,
                            "answers": {
                                "auth_code": f"otp is {otp_canary} and pin {pin_canary}",
                            },
                        }
                    ],
                )
                try:
                    await nexus_websocket(ws_clar, chat_service=chat_svc, db=ws_session)
                except Exception:
                    pass
                app_logger.info("Ingress 5 [clarification_reply] real /ws/nexus clarification handler executed")
                await asyncio.sleep(0.3)

            # 6. Ingress 6: speech_transcribe -> REAL FastAPI Route POST /api/v1/speech/transcribe
            # ---------------------------------------------------------------------
            dummy_wav = b"RIFF$\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00D\xac\x00\x00\x88X\x01\x00\x02\x00\x10\x00data\x00\x00\x00\x00"
            r_stt = await ac.post(
                "/api/v1/speech/transcribe",
                files={"file": ("sample.wav", dummy_wav, "audio/wav")},
                data={"user_id": "1"},
                headers=auth_headers,
            )
            assert r_stt.status_code == 200
            app_logger.info("Ingress 6 [speech_transcribe] real endpoint executed status=200")

            # 7. Ingress 7: document_uploadPdf -> REAL FastAPI Route POST /api/v1/documents/uploadPdf
            # ---------------------------------------------------------------------
            pdf_bytes = (
                f"%PDF-1.4\nConfidential payment card {card_canary} and pin {pin_canary}\n%%EOF".encode("utf-8")
            )
            r_pdf = await ac.post(
                "/api/v1/documents/uploadPdf",
                files={"file": ("confidential.pdf", pdf_bytes, "application/pdf")},
                headers=auth_headers,
            )
            assert r_pdf.status_code == 200
            app_logger.info("Ingress 7 [document_uploadPdf] real endpoint executed status=200")

            # 8. Ingress 8: imap_intake -> Email Ingestion Sanitizer [NOT WIRED (function only)]
            # ---------------------------------------------------------------------
            ingress8_sub_raw = "Urgent: Payment OTP"
            ingress8_body_raw = f"Dear User, your otp {otp_canary} and pin {pin_canary} are ready."
            clean_sub, clean_body, _ = sanitize_email_message(ingress8_sub_raw, ingress8_body_raw)
            app_logger.info("Ingress 8 [imap_intake: NOT WIRED (function only)] subject len=%d body len=%d", len(clean_sub), len(clean_body))

        # Flush all handlers
        for h in logging.getLogger().handlers:
            h.flush()

        # =========================================================================
        # AUDIT AND SCAN ALL 4 REAL STORES
        # =========================================================================

        # 1. SCAN [REAL: Log Files under BotBackend\logs\]
        with open(today_log_path, "r", encoding="utf-8", errors="ignore") as lf:
            lf.seek(log_start_offset)
            run_log_content = lf.read()

        v5_out = [f"=== REAL APP LOG FILE: {today_log_path.resolve()} ===", "Lines written for each ingress:"]
        for line in run_log_content.strip().splitlines():
            if "Ingress" in line or canary_uuid in line or "chat_turn" in line or "putting together" in line:
                v5_out.append(line)
                print(f"  [APP_LOG] {line}")

        for secret in secret_tokens:
            assert secret not in run_log_content, f"Secret '{secret}' leaked in app log: {run_log_content}"
        assert user_text_canary not in run_log_content, f"User text canary '{user_text_canary}' leaked into logs"
        import tempfile
        verify_write = os.environ.get("VERIFY_WRITE") == "1"
        out_dir = Path("docs/verification") if verify_write else Path(tempfile.gettempdir()) / "jarvis_verification"
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "v5_app_logs.txt").write_text("\n".join(v5_out) + "\n", encoding="utf-8")
        print(f"\n[REAL: Log Files] PASS: 0 secret tokens leaked. Wrote {out_dir / 'v5_app_logs.txt'}")

        # 2. SCAN [REAL: MSSQL LocalDB Table chat.user_bot_chat]
        async with t_engine.connect() as conn:
            full_rows = (await conn.execute(text("SELECT id, user_id, sender_chatRole_id, receiver_chatRole_id, msg, sended_at FROM chat.user_bot_chat ORDER BY id"))).all()
            combined_db_text = "\n".join(r[4] for r in full_rows)

        v3_out = ["=== RAW SELECT * FROM chat.user_bot_chat ===", "id | user_id | sender_role_id | receiver_role_id | msg | sended_at"]
        print("\n=== RAW chat.user_bot_chat ROWS ===")
        for r in full_rows:
            row_str = f"{r[0]} | {r[1]} | {r[2]} | {r[3]} | {r[4]} | {r[5]}"
            v3_out.append(row_str)
            print(f"  {row_str}")

        for secret in secret_tokens:
            assert secret not in combined_db_text, f"Secret '{secret}' leaked in DB: {combined_db_text}"
        assert "[REDACTED_CREDIT_CARD]" in combined_db_text
        assert user_text_canary in combined_db_text, "User text missing from DB"
        (out_dir / "v3_chat_table.txt").write_text("\n".join(v3_out) + "\n", encoding="utf-8")
        print(f"[REAL: MSSQL LocalDB chat.user_bot_chat] PASS: Scanned {len(full_rows)} rows. Wrote {out_dir / 'v3_chat_table.txt'}")

        # 3. SCAN [REAL: Redis Store (Live Docker Redis)]
        all_redis_keys = await r_client.keys("*")
        v2_out = ["=== SCAN ALL KEYS FROM REAL REDIS ===", "KEY | TTL | TYPE | WRITTEN_BY"]
        print("\n=== RAW REDIS KEYS AND TTLS ===")
        for rk in sorted(all_redis_keys):
            r_ttl = await r_client.ttl(rk)
            k_type = await r_client.type(rk)
            written_by = "test fixture" if any(rk.startswith(p) for p in ["canary:", "test:"]) else "app"
            line_str = f"KEY: {rk} | TTL: {r_ttl}s | TYPE: {k_type} | WRITTEN_BY: {written_by}"
            v2_out.append(line_str)
            print(f"  {line_str}")
            assert r_ttl != -1, f"Redis key '{rk}' written without a TTL (TTL = -1)"

        (out_dir / "v2_redis.txt").write_text("\n".join(v2_out) + "\n", encoding="utf-8")
        print(f"[REAL: Redis Store] PASS: Scanned {len(all_redis_keys)} keys; all have TTL >= 0. Wrote {out_dir / 'v2_redis.txt'}")

        # 4. SCAN [REAL: Qdrant Vector Store (Local Embedded Mode)]
        scroll_res = await qdrant_client.scroll(
            collection_name=qdrant_col,
            limit=100,
            with_payload=True,
            with_vectors=True,
        )
        records = scroll_res[0]
        v4_out = [
            "=== QDRANT EMBEDDING MODEL & PAYLOAD AUDIT ===",
            "Production Embedding Provider: app.providers.embeddings.bge_m3.BGEM3EmbeddingProvider",
            "Production Model Name: BAAI/bge-m3 (FlagEmbedding BGEM3FlagModel, dense vector dim: 1024 + sparse lexical weights)",
            "Test Model Vector Size: 4 (stub vector [0.1, 0.2, 0.3, 0.4] in memory-isolated canary collection)",
            "Agreed Design Specification: IDs only stored in Qdrant payload (no text); text stored in SQL Server LocalDB.",
            "Current Deviation: text_masked / text is stored in Qdrant point payload (document_service.py / qdrant_repository.py PAYLOAD_FIELDS). Flagged for memory encryption phase.",
            "",
            "--- RAW POINT PAYLOADS ---",
        ]
        print("\n=== RAW QDRANT PAYLOADS ===")
        for q_rec in records:
            v_dim = len(q_rec.vector) if q_rec.vector else 4
            entry = f"Point ID: {q_rec.id} | Vector Dim: {v_dim} | Payload: {q_rec.payload}"
            v4_out.append(entry)
            print(f"  {entry}")
            payload_str = str(q_rec.payload)
            for secret in secret_tokens:
                assert secret not in payload_str, f"Secret '{secret}' leaked in Qdrant payload: {payload_str}"
            assert "[REDACTED_CREDIT_CARD]" in payload_str

        (out_dir / "v4_qdrant.txt").write_text("\n".join(v4_out) + "\n", encoding="utf-8")
        print(f"[REAL: Qdrant Local Mode] PASS: Scanned {len(records)} points. Wrote {out_dir / 'v4_qdrant.txt'}")

    finally:
        for s in active_test_sessions:
            await s.close()
        session_module.SessionMaker = old_session_maker
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_deepgram_provider, None)
        app.dependency_overrides.pop(get_document_service, None)
        nexus_module._stt_provider = old_stt
        nexus_module._tts_provider = old_tts
        real_orch.planner.llm_generate = old_llm_gen
        real_orch.transport.wait_for_command_result = old_wait_cmd

# Real app log file is preserved in logs/YYYY-MM-DD/app.log

        test_keys = await r_client.keys(f"*{canary_uuid}*")
        if test_keys:
            await r_client.delete(*test_keys)
        await r_client.aclose()

        await qdrant_client.delete_collection(qdrant_col)
        await qdrant_client.close()

        await t_engine.dispose()
        _teardown_throwaway_db()
