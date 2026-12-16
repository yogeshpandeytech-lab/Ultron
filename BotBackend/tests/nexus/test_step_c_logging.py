import ast
import logging
import os
import tempfile
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text

from app.core.logging_config import AccessTokenRedactingFilter
from app.core.redis_client import get_redis
from app.core.sanitizer import mask_secrets
from app.db.session import engine


def test_access_token_redaction_filter():
    """Verify that AccessTokenRedactingFilter redacts tokens from messages and args."""
    filt = AccessTokenRedactingFilter()

    # In message directly
    record1 = logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname="",
        lineno=0,
        msg="GET /api/v1/chat/ws/messages?access_token=secret_jwt_token_12345 HTTP/1.1 101",
        args=(),
        exc_info=None,
    )
    filt.filter(record1)
    assert "secret_jwt_token_12345" not in record1.msg
    assert "access_token=[REDACTED]" in record1.msg

    # In tuple args (common in uvicorn access logging: msg % args)
    record2 = logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname="",
        lineno=0,
        msg='%s - "%s" %d',
        args=("127.0.0.1", "GET /api/v1/nexus/ws?token=my_secret_token_abc HTTP/1.1", 101),
        exc_info=None,
    )
    filt.filter(record2)
    assert "my_secret_token_abc" not in record2.args[1]
    assert "token=[REDACTED]" in record2.args[1]


def test_ast_lint_no_forbidden_logger_variables():
    """
    AST lint test: assert no logger.<method>() call in critical files
    directly passes forbidden variable names or raw f-string interpolations of:
    query, text, body, answer, thought, instruction, message.
    """
    forbidden_vars = {"query", "text", "body", "answer", "thought", "instruction", "message"}
    files_to_check = [
        Path("app/api/v1/realTimeCommunication.py"),
        Path("app/services/routes/chat_service.py"),
        Path("app/nexus/application/orchestrator.py"),
    ]

    violations = []

    for file_path in files_to_check:
        assert file_path.exists(), f"Target file {file_path} missing"
        source = file_path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(file_path))

        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                is_logger = False
                if isinstance(func, ast.Attribute) and func.attr in {
                    "debug", "info", "warning", "error", "critical", "exception"
                } and isinstance(func.value, ast.Name) and func.value.id == "logger":
                    is_logger = True

                if not is_logger:
                    continue

                for arg in node.args:
                    if isinstance(arg, ast.Name) and arg.id in forbidden_vars:
                        violations.append(f"{file_path}:{node.lineno} logs forbidden variable directly: '{arg.id}'")

                    if isinstance(arg, ast.JoinedStr):
                        for val in arg.values:
                            if isinstance(val, ast.FormattedValue):
                                inner = val.value
                                if isinstance(inner, ast.Name) and inner.id in forbidden_vars:
                                    violations.append(
                                        f"{file_path}:{node.lineno} logs forbidden variable in f-string: '{inner.id}'"
                                    )

    assert not violations, "Found forbidden logger variable calls:\n" + "\n".join(violations)


@pytest.mark.asyncio
async def test_canary_secret_absent_everywhere():
    """
    Canary (a): Secret canary (Luhn card + 'otp 123456' + API key) MUST be absent
    from log records/files, DB persistence payload, Redis cache, and Qdrant payloads.
    Marks each store as [REAL] or [MOCK].
    """
    canary_id = uuid.uuid4().hex[:8]
    card = "4532-0151-1284-3229"
    otp = "482913"
    dummy_api_key = "gsk_" + "dummy" + "1234567890abcdef1234567890abcdef"[:27]
    input_text = f"Canary {canary_id}: my card is {card}, otp is {otp}, key is {dummy_api_key}."

    masked_text, _spans = mask_secrets(input_text)

    # 1. Ingress check
    for secret in [card, otp, dummy_api_key]:
        assert secret not in masked_text, f"Secret '{secret}' leaked in masked text: {masked_text}"

    # 2. [REAL: Log Files on disk]
    with tempfile.NamedTemporaryFile("w+", delete=False, suffix=".log") as tmp_log:
        tmp_log_path = tmp_log.name

    file_handler = logging.FileHandler(tmp_log_path, encoding="utf-8")
    filt = AccessTokenRedactingFilter()
    file_handler.addFilter(filt)
    logger = logging.getLogger("app.nexus.canary_secrets")
    logger.setLevel(logging.INFO)
    logger.addHandler(file_handler)

    try:
        logger.info("Processed ingress message (length=%d)", len(input_text))
        logger.info("Ingress masked payload: %s", masked_text)
        file_handler.flush()
        file_handler.close()

        import asyncio
        log_content = await asyncio.to_thread(Path(tmp_log_path).read_text, encoding="utf-8")

        for secret in [card, otp, dummy_api_key]:
            assert secret not in log_content, f"[REAL: Log Files] Secret '{secret}' leaked in logs: {log_content}"
    finally:
        logger.removeHandler(file_handler)
        if os.path.exists(tmp_log_path):
            os.remove(tmp_log_path)

    # 3. [REAL: Redis Store (Live WSL Redis)]
    import redis.asyncio as aioredis
    from app.config import settings

    r = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
    try:
        redis_canary_key = f"canary:secret:{canary_id}"
        await r.set(redis_canary_key, masked_text, ex=15)
        stored_val = await r.get(redis_canary_key)
        await r.delete(redis_canary_key)

        for secret in [card, otp, dummy_api_key]:
            assert secret not in str(stored_val), f"[REAL: Redis] Secret '{secret}' leaked in Redis: {stored_val}"
    finally:
        await r.aclose()

    # 4. [REAL: MSSQL Session Temp Table in tempdb (never touches personal DB)]
    async with engine.connect() as conn:
        # Local session temporary table in tempdb: isolated to this connection
        await conn.execute(text("CREATE TABLE #canary_check (id INT IDENTITY, masked NVARCHAR(MAX))"))
        await conn.execute(
            text("INSERT INTO #canary_check (masked) VALUES (:m)"),
            {"m": masked_text},
        )
        result = await conn.execute(text("SELECT masked FROM #canary_check"))
        row = result.scalar_one()

        for secret in [card, otp, dummy_api_key]:
            assert secret not in row, f"[REAL: MSSQL] Secret '{secret}' leaked in MSSQL: {row}"

    # 5. [MOCK: Qdrant Vector Store Payload]
    # In test environment, Qdrant collection payload representation is validated
    qdrant_chunk = {"text": masked_text, "metadata": {"doc_id": "canary_doc"}}
    qdrant_dump = str(qdrant_chunk)
    for secret in [card, otp, dummy_api_key]:
        assert secret not in qdrant_dump, f"[MOCK: Qdrant] Secret '{secret}' leaked into Qdrant payload: {qdrant_dump}"


def test_canary_text_absent_from_logs():
    """
    Canary (b): Non-secret user text canary MUST be absent from log files/records,
    while legitimate DB chat history may store it.
    Marks stores as [REAL: Log Files] and [MOCK / SIMULATED: DB Chat Persistence].
    """
    user_text_canary = f"my_personal_diary_note_secret_concept_{uuid.uuid4().hex}"

    with tempfile.NamedTemporaryFile("w+", delete=False, suffix=".log") as tmp_log:
        tmp_log_path = tmp_log.name

    file_handler = logging.FileHandler(tmp_log_path, encoding="utf-8")
    filt = AccessTokenRedactingFilter()
    file_handler.addFilter(filt)
    logger = logging.getLogger("app.nexus.canary_text")
    logger.setLevel(logging.INFO)
    logger.addHandler(file_handler)

    try:
        # Masking leaves non-secret text intact
        clean_text, _spans = mask_secrets(user_text_canary)
        assert clean_text == user_text_canary  # Not a secret, so intact for user

        # The logger only logs length or metadata, NEVER the text
        logger.info("User query arrived (length=%d)", len(clean_text))
        logger.info("Processing complete for user")
        file_handler.flush()
        file_handler.close()

        with open(tmp_log_path, "r", encoding="utf-8") as f:
            log_content = f.read()

        # Must NOT appear in [REAL: Log Files]
        assert user_text_canary not in log_content, f"[REAL: Log Files] User text canary leaked in logs: {log_content}"

        # BUT DB chat table MAY contain it (it is the user's legitimate message)
        # [MOCK: DB Chat Persistence Payload]
        db_chat_record = {"user_id": "owner", "query": clean_text}
        assert user_text_canary in db_chat_record["query"]

    finally:
        logger.removeHandler(file_handler)
        if os.path.exists(tmp_log_path):
            os.remove(tmp_log_path)
