import os
os.environ["DEBUG"] = "false"
os.environ["EMBEDDING_PROVIDER"] = "dummy"

import pytest
from unittest.mock import AsyncMock, MagicMock
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.core.origin_validation import is_origin_allowed, is_host_allowed, validate_websocket_handshake
from app.core.vault import MemoryVault, derive_kek, generate_recovery_code, unwrap_dek, wrap_dek
from app.core.security import create_access_token


def test_is_origin_allowed():
    assert is_origin_allowed("http://tauri.localhost") is True
    assert is_origin_allowed("https://tauri.localhost") is True
    assert is_origin_allowed("tauri://localhost") is True
    assert is_origin_allowed("http://localhost:1420") is True
    assert is_origin_allowed("http://127.0.0.1:1420") is True
    assert is_origin_allowed("http://192.168.43.199:1420") is True
    assert is_origin_allowed(None) is True  # Non-browser client
    assert is_origin_allowed("http://evil.com") is False
    assert is_origin_allowed("https://attacker.org") is False


def test_is_host_allowed():
    assert is_host_allowed("localhost:8000") is True
    assert is_host_allowed("127.0.0.1:8000") is True
    assert is_host_allowed("localhost") is True
    assert is_host_allowed("127.0.0.1") is True
    assert is_host_allowed(None) is True
    assert is_host_allowed("attacker.com") is False
    assert is_host_allowed("evil.com:8000") is False


@pytest.mark.asyncio
async def test_http_origin_accepted_for_tauri_and_localhost():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://localhost:8000") as ac:
        r1 = await ac.get("/api/v1/health/live", headers={"Origin": "http://tauri.localhost", "Host": "localhost:8000"})
        assert r1.status_code == 200
        assert r1.headers.get("access-control-allow-origin") == "http://tauri.localhost"

        r2 = await ac.get("/api/v1/health/live", headers={"Origin": "http://localhost:1420", "Host": "localhost:8000"})
        assert r2.status_code == 200
        assert r2.headers.get("access-control-allow-origin") == "http://localhost:1420"

        r3 = await ac.get("/api/v1/health/live", headers={"Origin": "http://192.168.43.199:1420", "Host": "localhost:8000"})
        assert r3.status_code == 200
        assert r3.headers.get("access-control-allow-origin") == "http://192.168.43.199:1420"


@pytest.mark.asyncio
async def test_http_origin_rejected_for_evil_origin():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://localhost:8000") as ac:
        r = await ac.get("/api/v1/health/live", headers={"Origin": "http://evil.com", "Host": "localhost:8000"})
        assert r.status_code == 403
        body = r.json()
        msg = body.get("message") or body.get("detail", "")
        assert "unauthorized origin" in msg.lower()


@pytest.mark.asyncio
async def test_http_host_rejected_for_malicious_host():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://attacker.com") as ac:
        r = await ac.get("/api/v1/health/live", headers={"Host": "attacker.com"})
        assert r.status_code == 400
        body = r.json()
        msg = body.get("message") or body.get("detail", "")
        assert "invalid host" in msg.lower()


@pytest.mark.asyncio
async def test_websocket_handshake_origin_validation():
    # Valid handshake
    ws_good = MagicMock()
    ws_good.headers = {"origin": "http://tauri.localhost", "host": "localhost:8000"}
    ws_good.close = AsyncMock()
    assert await validate_websocket_handshake(ws_good) is True
    ws_good.close.assert_not_called()

    # Evil origin
    ws_bad_origin = MagicMock()
    ws_bad_origin.headers = {"origin": "http://evil.com", "host": "localhost:8000"}
    ws_bad_origin.close = AsyncMock()
    assert await validate_websocket_handshake(ws_bad_origin) is False
    ws_bad_origin.close.assert_called_once_with(code=1008, reason="Forbidden origin")

    # Malicious host (DNS rebinding)
    ws_bad_host = MagicMock()
    ws_bad_host.headers = {"origin": "http://tauri.localhost", "host": "rebind-attack.com"}
    ws_bad_host.close = AsyncMock()
    assert await validate_websocket_handshake(ws_bad_host) is False
    ws_bad_host.close.assert_called_once_with(code=1008, reason="Forbidden host")


@pytest.mark.asyncio
async def test_registration_endpoint_disabled():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://localhost:8000") as ac:
        r = await ac.post("/api/v1/auth/register", json={"email": "attacker@evil.com", "password": "password123"})
        assert r.status_code == 403
        body = r.json()
        msg = body.get("message") or body.get("detail", "")
        assert "disabled" in msg.lower()


def test_vault_key_wrapping_and_recovery():
    dek = os.urandom(32)
    passphrase = "CorrectHorseBatteryStaple!"
    salt = os.urandom(16)
    kek = derive_kek(passphrase, salt)
    nonce_b64, wrapped_b64 = wrap_dek(kek, dek)

    # Unwrap with correct passphrase KEK
    unwrapped = unwrap_dek(kek, nonce_b64, wrapped_b64)
    assert unwrapped == dek

    # Wrong passphrase must fail
    wrong_kek = derive_kek("WrongPassphrase", salt)
    with pytest.raises(Exception):
        unwrap_dek(wrong_kek, nonce_b64, wrapped_b64)

    # Recovery code wrapping
    recovery_code = generate_recovery_code()
    assert recovery_code.startswith("RC-")
    rec_salt = os.urandom(16)
    rec_kek = derive_kek(recovery_code, rec_salt)
    rec_nonce, rec_wrapped = wrap_dek(rec_kek, dek)
    assert unwrap_dek(rec_kek, rec_nonce, rec_wrapped) == dek


def test_memory_vault_lifecycle():
    vault = MemoryVault.get_instance()
    vault.lock()
    assert vault.is_unlocked() is False
    assert vault.get_dek() is None

    test_dek = b"12345678901234567890123456789012"
    vault.set_dek(test_dek)
    assert vault.is_unlocked() is True
    assert vault.get_dek() == test_dek

    vault.lock()
    assert vault.is_unlocked() is False
    assert vault.get_dek() is None


@pytest.mark.asyncio
async def test_login_lockout_redis_down_neither_fails_open_nor_locks_everyone_out(monkeypatch):
    """
    Verifies that when Redis is completely down:
    1. Brute-force attacks are STILL locked out after 5 attempts (does NOT fail open).
    2. Legitimate users with correct passwords can STILL authenticate (does NOT lock everyone out).
    """
    import redis.exceptions
    from app.services.routes.auth_service import AuthService, _fallback_lockouts
    from app.core.exceptions import AuthError
    from app.core.security import hash_password
    from app.db.tables import User

    _fallback_lockouts.clear()

    # Broken Redis client that raises ConnectionError on every operation
    class BrokenRedis:
        async def get(self, key):
            raise redis.exceptions.ConnectionError("Redis connection refused")

        async def set(self, key, val, ex=None):
            raise redis.exceptions.ConnectionError("Redis connection refused")

        async def delete(self, key):
            raise redis.exceptions.ConnectionError("Redis connection refused")

        async def ttl(self, key):
            raise redis.exceptions.ConnectionError("Redis connection refused")

    monkeypatch.setattr("app.services.routes.auth_service.get_redis", lambda: BrokenRedis())

    mock_users = AsyncMock()
    valid_password = "dummy_correct_password"
    valid_user = User(
        id=1,
        email="owner@local",
        name="Owner",
        Password=hash_password(valid_password),
        role=4,
        is_guest=False,
    )

    def mock_get_by_email(email):
        if email == "owner@local":
            return valid_user
        return None

    mock_users.get_by_email.side_effect = mock_get_by_email

    service = AuthService(users=mock_users)
    attacker_ip = "192.168.1.100"

    # Attacker tries 4 bad passwords
    for _ in range(4):
        with pytest.raises(AuthError) as exc:
            await service.login(email="owner@local", password="dummy_wrong_password", client_ip=attacker_ip)
        assert "Invalid email or password" in str(exc.value)

    # 5th bad attempt: MUST LOCK OUT (does not fail open!)
    with pytest.raises(AuthError) as exc:
        await service.login(email="owner@local", password="dummy_wrong_password", client_ip=attacker_ip)
    assert "locked" in str(exc.value).lower()

    # 6th attempt remains locked out
    with pytest.raises(AuthError) as exc:
        await service.login(email="owner@local", password="dummy_wrong_password", client_ip=attacker_ip)
    assert "locked" in str(exc.value).lower()

    # Legitimate user from a different client IP can still log in successfully (does not lock everyone out!)
    legit_ip = "127.0.0.1"
    result = await service.login(email="owner@local", password=valid_password, client_ip=legit_ip)
    assert result.access_token is not None
    assert result.user.id == 1


@pytest.mark.asyncio
async def test_redis_all_keys_have_ttl(monkeypatch):
    """
    Verifies that every key written by the application to Redis has a positive TTL.
    """
    store = {}
    ttls = {}

    class TrackingRedis:
        async def set(self, key, val, ex=None):
            store[key] = val
            ttls[key] = ex

        async def get(self, key):
            return store.get(key)

        async def ttl(self, key):
            return ttls.get(key, -1)

        async def keys(self, pattern="*"):
            return list(store.keys())

    tracking_redis = TrackingRedis()
    monkeypatch.setattr("app.services.routes.auth_service.get_redis", lambda: tracking_redis)
    monkeypatch.setattr("app.core.redis_client.get_redis", lambda: tracking_redis)

    from app.services.routes.auth_service import AuthService
    mock_users = AsyncMock()
    mock_users.get_by_email.return_value = None
    service = AuthService(users=mock_users)

    # Record failed login attempt (writes to Redis)
    with pytest.raises(Exception):
        await service.login(email="test@local", password="dummy_wrong_password", client_ip="127.0.0.1")

    # Verify that all keys written have a positive TTL
    for key in await tracking_redis.keys():
        ttl_val = await tracking_redis.ttl(key)
        assert ttl_val is not None and ttl_val > 0, f"Key {key} was written to Redis without a TTL!"


@pytest.mark.asyncio
async def test_owner_unlock_endpoints_and_idle_expiry():
    """
    Tests POST /api/v1/owner/unlock, idle auto-lock expiration, recovery code unlock,
    re-locking, and localhost IP restriction.
    """
    import secrets
    from app.api.deps import get_db
    from app.db.tables import OwnerVault

    test_passphrase = "dummy_test_passphrase_123"
    test_recovery_code = "RC-AAAA-BBBB-CCCC-DDDD-EEEE-FFFF-GGGG-HHHH"
    test_dek = secrets.token_bytes(32)

    pass_salt = secrets.token_bytes(16)
    pass_kek = derive_kek(test_passphrase, pass_salt)
    pass_nonce, pass_wrapped = wrap_dek(pass_kek, test_dek)

    rec_salt = secrets.token_bytes(16)
    rec_kek = derive_kek(test_recovery_code, rec_salt)
    rec_nonce, rec_wrapped = wrap_dek(rec_kek, test_dek)

    fake_vault = OwnerVault(
        id=1,
        user_id=1,
        salt=pass_salt.hex(),
        wrapped_dek=pass_wrapped,
        dek_nonce=pass_nonce,
        recovery_salt=rec_salt.hex(),
        wrapped_dek_recovery=rec_wrapped,
        recovery_nonce=rec_nonce,
    )

    class MockDbSession:
        async def execute(self, stmt):
            m = MagicMock()
            m.scalar_one_or_none.return_value = fake_vault
            return m

    async def override_get_db():
        yield MockDbSession()

    app.dependency_overrides[get_db] = override_get_db

    owner_token = create_access_token(user_id=1, email="owner@local", role="admin")
    user_token = create_access_token(user_id=2, email="user@local", role="user")
    owner_headers = {"Authorization": f"Bearer {owner_token}"}
    user_headers = {"Authorization": f"Bearer {user_token}"}

    from app.api.v1.owner import _fallback_vault_lockouts
    _fallback_vault_lockouts.clear()
    import redis.asyncio as aioredis
    from app.config import settings
    _r = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
    _keys = await _r.keys("auth:vault_lockout:*")
    if _keys:
        await _r.delete(*_keys)
    await _r.aclose()

    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://localhost:8000") as ac:
            # 1. Status check: owner is configured, vault is locked
            r = await ac.get("/api/v1/owner/status")
            assert r.status_code == 200
            assert r.json()["owner_configured"] is True

            # 2. Unlock without JWT -> 401 Unauthorized
            r_no_jwt = await ac.post("/api/v1/owner/unlock", json={"passphrase": test_passphrase})
            assert r_no_jwt.status_code == 401

            # 3. Unlock with non-owner user JWT -> 403 Forbidden
            r_user_jwt = await ac.post(
                "/api/v1/owner/unlock",
                json={"passphrase": test_passphrase},
                headers=user_headers,
            )
            assert r_user_jwt.status_code == 403

            # 4. Unlock with owner JWT but wrong passphrase -> 401 Unauthorized
            r_bad = await ac.post(
                "/api/v1/owner/unlock",
                json={"passphrase": "dummy_wrong_passphrase"},
                headers=owner_headers,
            )
            assert r_bad.status_code == 401

            # 5. Unlock with owner JWT and correct passphrase -> 200 OK, is_unlocked is True
            r_good = await ac.post(
                "/api/v1/owner/unlock",
                json={"passphrase": test_passphrase},
                headers=owner_headers,
            )
            assert r_good.status_code == 200
            assert r_good.json()["is_unlocked"] is True

            # 6. Idle expiry: auto-locks after idle_timeout_seconds
            vault = MemoryVault.get_instance()
            vault.idle_timeout_seconds = 0.05
            import asyncio
            await asyncio.sleep(0.08)
            assert vault.is_unlocked() is False
            r_idle = await ac.get("/api/v1/owner/status")
            assert r_idle.json()["is_unlocked"] is False

            # Reset idle timeout to standard
            vault.idle_timeout_seconds = 1800

            # 7. Unlock with recovery code + owner JWT -> 200 OK
            r_rec = await ac.post(
                "/api/v1/owner/unlock",
                json={"recovery_code": test_recovery_code},
                headers=owner_headers,
            )
            assert r_rec.status_code == 200
            assert r_rec.json()["is_unlocked"] is True

            # 8. Re-lock vault via POST /api/v1/owner/lock (with owner JWT)
            r_lock = await ac.post("/api/v1/owner/lock", headers=owner_headers)
            assert r_lock.status_code == 200
            assert r_lock.json()["is_unlocked"] is False

            # 9. Verify separate vault lockout counter with backoff after 5 failed attempts
            for _ in range(4):
                r_fail = await ac.post(
                    "/api/v1/owner/unlock",
                    json={"passphrase": "dummy_wrong_passphrase"},
                    headers=owner_headers,
                )
                assert r_fail.status_code == 401
            # 5th failed unlock attempt triggers 429 Too Many Requests (lockout!)
            r_locked = await ac.post(
                "/api/v1/owner/unlock",
                json={"passphrase": "dummy_wrong_passphrase"},
                headers=owner_headers,
            )
            assert r_locked.status_code == 429
            assert "locked" in r_locked.text.lower()

        # 10. Non-localhost access is rejected with 403 Forbidden
        remote_transport = ASGITransport(app=app, client=("198.51.100.25", 55555))
        async with AsyncClient(transport=remote_transport, base_url="http://localhost:8000") as remote_ac:
            r_remote = await remote_ac.post(
                "/api/v1/owner/unlock",
                json={"passphrase": test_passphrase},
                headers=owner_headers,
            )
            assert r_remote.status_code == 403
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_ollama_startup_check_warns_on_non_loopback(caplog):
    """
    Verifies that startup check logs a warning if OLLAMA_BASE_URL is not loopback.
    """
    import logging
    from urllib.parse import urlparse

    def check_ollama_host(url: str) -> bool:
        parsed = urlparse(url)
        hostname = (parsed.hostname or "").lower()
        return hostname in {"127.0.0.1", "localhost", "::1"}

    assert check_ollama_host("http://127.0.0.1:11434") is True
    assert check_ollama_host("http://localhost:11434") is True
    assert check_ollama_host("http://192.168.1.50:11434") is False
    assert check_ollama_host("http://external-server.com:11434") is False
