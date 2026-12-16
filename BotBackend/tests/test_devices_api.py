"""
Unit tests for multi-device connection & pairing API endpoints.
All tests execute strictly with mocked AsyncSession fixtures — NEVER touching the production DB.
Covers HMAC-SHA256 8-digit codes, target secret (X-Device-Secret) enforcement,
dual brute-force lockout, fail-closed Redis protection, and controller permission restrictions.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.api.deps import get_db
from app.api.v1.devices import (
    _fallback_failed_attempts,
    hash_pairing_code,
    LOCKOUT_WINDOW_SECONDS,
    MAX_FAILED_ATTEMPTS,
)
from app.config import settings
from app.core.middleware.jwt_handler import get_current_user, require_role
from app.db.tables import DeviceActivityLog, MultiDeviceConnection
from app.main import create_app


def get_error_msg(res) -> str:
    """Helper to extract error message from standard or custom exception handler payload."""
    data = res.json()
    return str(data.get("detail") or data.get("message") or "")


@pytest.fixture(autouse=True)
def mock_redis():
    """Mock Redis client so unit tests are hermetic and independent of external Redis daemon."""
    store: dict[str, str] = {}
    redis_mock = AsyncMock()

    async def mock_get(key: str):
        return store.get(key)

    async def mock_incr(key: str):
        store[key] = str(int(store.get(key, 0)) + 1)
        return int(store[key])

    async def mock_ttl(key: str):
        return 900 if key in store else -2

    async def mock_expire(key: str, seconds: int):
        return 1

    async def mock_delete(*keys: str):
        for k in keys:
            store.pop(k, None)
        return 1

    redis_mock.get = AsyncMock(side_effect=mock_get)
    redis_mock.incr = AsyncMock(side_effect=mock_incr)
    redis_mock.ttl = AsyncMock(side_effect=mock_ttl)
    redis_mock.expire = AsyncMock(side_effect=mock_expire)
    redis_mock.delete = AsyncMock(side_effect=mock_delete)

    _fallback_failed_attempts.clear()
    with patch("app.api.v1.devices.get_redis", return_value=redis_mock):
        yield store
    _fallback_failed_attempts.clear()


@pytest.fixture
def mock_db_session():
    """Mocked SQLAlchemy AsyncSession ensuring zero database touches."""
    session = AsyncMock()
    mock_res = MagicMock()
    mock_res.scalar_one_or_none.return_value = None
    mock_res.scalars.return_value.all.return_value = []
    session.execute = AsyncMock(return_value=mock_res)
    session.add = MagicMock()
    session.flush = AsyncMock()
    session.commit = AsyncMock()
    session.rollback = AsyncMock()
    return session


@pytest.fixture
def user_operator():
    """Standard authenticated operator (user role)."""
    return {"user_id": "360", "name": "Sovereign Owner", "role": "user"}


@pytest.fixture
def admin_operator():
    """Admin authenticated operator."""
    return {"user_id": "360", "name": "Sovereign Owner", "role": "admin"}


@pytest.fixture
def test_app(mock_db_session, user_operator):
    """Test app with overridden dependencies."""
    app = create_app()
    app.dependency_overrides[get_db] = lambda: mock_db_session
    app.dependency_overrides[get_current_user] = lambda: user_operator
    return app


@pytest.mark.asyncio
async def test_register_device_creates_secret_shown_once(test_app, mock_db_session, user_operator):
    """Verify device registration generates a unique device_secret shown once in response."""
    mock_db_session.execute.return_value.scalar_one_or_none.return_value = None

    async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://127.0.0.1:8000") as client:
        res = await client.post(
            "/api/v1/devices/register",
            json={
                "device_id": "controller-uuid-1",
                "device_name": "Workstation Main HUD",
                "platform": "windows",
                "role": "controller",
                "permissions": {"view_screen": True, "control": True, "files": False},
            },
        )
        assert res.status_code == 200
        data = res.json()
        assert data["device_id"] == "controller-uuid-1"
        assert data["role"] == "controller"
        assert data["permissions"]["view_screen"] is True
        assert data["status"] == "pending"
        # Device secret must be returned once
        assert "device_secret" in data
        assert len(data["device_secret"]) == 64
        assert mock_db_session.add.call_count >= 1
        assert mock_db_session.commit.call_count >= 1


@pytest.mark.asyncio
async def test_start_pairing_generates_8_digit_hmac_code(test_app, mock_db_session, user_operator):
    """Verify target device generates 8-digit single-use code and stores HMAC-SHA256 hash with secret enforcement."""
    target_secret = "a" * 64
    target_secret_hash = hash_pairing_code(target_secret)

    target_dev = MultiDeviceConnection(
        id=10,
        user_id=360,
        device_id="target-device-1",
        device_name="Target Workstation",
        platform="windows",
        role="target",
        device_secret_hash=target_secret_hash,
        permissions='{"view_screen":false,"control":false,"files":false}',
        status="pending",
        created_at=datetime.now(timezone.utc),
    )
    mock_res = MagicMock()
    mock_res.scalar_one_or_none.return_value = target_dev
    mock_db_session.execute = AsyncMock(return_value=mock_res)

    async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://127.0.0.1:8000") as client:
        # Case 1: Missing X-Device-Secret header -> 422 Unprocessable Entity
        res_missing = await client.post(
            "/api/v1/devices/pair/start",
            json={"device_id": "target-device-1"},
        )
        assert res_missing.status_code == 422

        # Case 2: Invalid secret -> 401 Unauthorized
        res_invalid = await client.post(
            "/api/v1/devices/pair/start",
            headers={"X-Device-Secret": "wrong_secret_123"},
            json={"device_id": "target-device-1"},
        )
        assert res_invalid.status_code == 401
        assert "Invalid target device secret" in get_error_msg(res_invalid)

        # Case 3: Valid secret -> 200 OK with single-use 8-digit code
        res = await client.post(
            "/api/v1/devices/pair/start",
            headers={"X-Device-Secret": target_secret},
            json={"device_id": "target-device-1"},
        )
        assert res.status_code == 200
        data = res.json()
        assert "code" in data
        assert len(data["code"]) == 8
        assert data["code"].isdigit()
        assert data["expires_in_seconds"] == 300

        # Verify HMAC-SHA256 was used for the stored hash
        code = data["code"]
        expected_hash = hash_pairing_code(code)
        assert target_dev.pairing_code_hash == expected_hash
        assert target_dev.pairing_expires_at is not None


@pytest.mark.asyncio
async def test_confirm_pairing_and_target_secret_approval_flow(test_app, mock_db_session, user_operator):
    """
    Verify:
    1. Controller confirms pairing code -> link stays pending with all permissions False.
    2. Controller using only owner JWT CANNOT approve (requires target's X-Device-Secret).
    3. Controller trying to approve using its own secret gets 403 Forbidden.
    4. Target device using its X-Device-Secret CAN approve, transitioning link to active.
    """
    code = "12345678"
    code_hash = hash_pairing_code(code)

    target_secret = "a" * 64
    target_secret_hash = hash_pairing_code(target_secret)

    controller_secret = "b" * 64
    controller_secret_hash = hash_pairing_code(controller_secret)

    target_dev = MultiDeviceConnection(
        id=10,
        user_id=360,
        device_id="target-device-1",
        device_name="Target Workstation",
        platform="windows",
        role="target",
        pairing_code_hash=code_hash,
        device_secret_hash=target_secret_hash,
        pairing_expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        permissions='{"view_screen":false,"control":false,"files":false}',
        status="pending",
        created_at=datetime.now(timezone.utc),
    )
    controller_dev = MultiDeviceConnection(
        id=11,
        user_id=360,
        device_id="controller-device-1",
        device_name="Mobile Controller",
        platform="android",
        role="controller",
        device_secret_hash=controller_secret_hash,
        permissions='{"view_screen":false,"control":false,"files":false}',
        status="pending",
        created_at=datetime.now(timezone.utc),
    )

    def mock_execute(query, *args, **kwargs):
        res = MagicMock()
        try:
            params = query.compile().params
        except Exception:
            params = {}
        q_str = str(query)

        if "pairing_code_hash =" in q_str:
            res.scalar_one_or_none.return_value = target_dev
        elif "device_secret_hash =" in q_str:
            param_hash = params.get("device_secret_hash_1")
            if param_hash == target_secret_hash:
                res.scalar_one_or_none.return_value = target_dev
            elif param_hash == controller_secret_hash:
                res.scalar_one_or_none.return_value = controller_dev
            else:
                res.scalar_one_or_none.return_value = None
        elif "device_id =" in q_str:
            dev_id = params.get("device_id_1")
            if dev_id == "target-device-1":
                res.scalar_one_or_none.return_value = target_dev
            else:
                res.scalar_one_or_none.return_value = controller_dev
        else:
            res.scalar_one_or_none.return_value = target_dev
        return res

    mock_db_session.execute = AsyncMock(side_effect=mock_execute)

    async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://127.0.0.1:8000") as client:
        # Step 1: Controller confirms with 8-digit code -> link stays pending
        res_confirm = await client.post(
            "/api/v1/devices/pair/confirm",
            json={
                "controller_device_id": "controller-device-1",
                "code": code,
            },
        )
        assert res_confirm.status_code == 200
        confirm_data = res_confirm.json()
        assert confirm_data["status"] == "pending"
        assert target_dev.status == "pending"
        assert controller_dev.status == "pending"
        assert json.loads(target_dev.permissions) == {"view_screen": False, "control": False, "files": False}

        # Step 2: Controller tries to approve without X-Device-Secret header -> 422
        target_dev.paired_connection_id = controller_dev.id
        controller_dev.paired_connection_id = target_dev.id

        res_no_sec = await client.post(
            "/api/v1/devices/pair/approve",
            json={"controller_device_id": "controller-device-1"},
        )
        assert res_no_sec.status_code == 422

        # Step 3: Controller tries to approve using its own secret (role="controller") -> 403
        res_ctrl_sec = await client.post(
            "/api/v1/devices/pair/approve",
            headers={"X-Device-Secret": controller_secret},
            json={"controller_device_id": "controller-device-1"},
        )
        assert res_ctrl_sec.status_code == 403
        assert "Only target devices can approve" in get_error_msg(res_ctrl_sec)

        # Step 4: Target device approves using its valid X-Device-Secret -> 200 Active
        res_target_sec = await client.post(
            "/api/v1/devices/pair/approve",
            headers={"X-Device-Secret": target_secret},
            json={"controller_device_id": "controller-device-1"},
        )
        assert res_target_sec.status_code == 200
        approve_data = res_target_sec.json()
        assert approve_data["status"] == "active"
        assert target_dev.status == "active"
        assert controller_dev.status == "active"
        assert target_dev.consent_granted_at is not None
        assert target_dev.pairing_code_hash is None


@pytest.mark.asyncio
async def test_approve_pairing_controller_none_returns_400(test_app, mock_db_session, user_operator):
    """Verify approve_pairing returns 400 if controller_device is None (Task 3.1)."""
    target_secret = "a" * 64
    target_secret_hash = hash_pairing_code(target_secret)

    target_dev = MultiDeviceConnection(
        id=10,
        user_id=360,
        device_id="target-device-1",
        device_name="Target Workstation",
        platform="windows",
        role="target",
        device_secret_hash=target_secret_hash,
        status="pending",
        created_at=datetime.now(timezone.utc),
    )

    def mock_execute(query, *args, **kwargs):
        res = MagicMock()
        q_str = str(query)
        if "device_secret_hash =" in q_str:
            res.scalar_one_or_none.return_value = target_dev
        else:
            # Controller not found in database -> return None
            res.scalar_one_or_none.return_value = None
        return res

    mock_db_session.execute = AsyncMock(side_effect=mock_execute)

    async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://127.0.0.1:8000") as client:
        res = await client.post(
            "/api/v1/devices/pair/approve",
            headers={"X-Device-Secret": target_secret},
            json={"controller_device_id": "non-existent-controller"},
        )
        assert res.status_code == 400
        assert "Controller device not found" in get_error_msg(res)


@pytest.mark.asyncio
async def test_patch_permissions_controller_forbidden_target_with_secret_allowed(test_app, mock_db_session, user_operator):
    """
    Verify permission patching:
    - Controller cannot modify permissions (403 Forbidden).
    - Target with invalid secret cannot modify permissions (401 Unauthorized).
    - Target with valid secret modifies permissions successfully (200 OK).
    """
    target_secret = "dummy_sample_secret" * 2
    target_secret_hash = hash_pairing_code(target_secret)

    controller_dev = MultiDeviceConnection(
        id=21,
        user_id=360,
        device_id="controller-dev-21",
        device_name="Controller Pad",
        platform="android",
        role="controller",
        permissions='{"view_screen":false,"control":false,"files":false}',
        status="active",
        created_at=datetime.now(timezone.utc),
    )
    target_dev = MultiDeviceConnection(
        id=20,
        user_id=360,
        device_id="target-dev-20",
        device_name="Host PC",
        platform="windows",
        role="target",
        paired_connection_id=21,
        device_secret_hash=target_secret_hash,
        permissions='{"view_screen":false,"control":false,"files":false}',
        status="active",
        created_at=datetime.now(timezone.utc),
    )

    async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://127.0.0.1:8000") as client:
        # Case A: Controller device attempts to modify permissions -> 403 Forbidden
        mock_db_session.execute.return_value.scalar_one_or_none.return_value = controller_dev
        res_ctrl = await client.patch(
            "/api/v1/devices/21/permissions",
            headers={"X-Device-Secret": target_secret},
            json={"permissions": {"view_screen": True, "control": True, "files": True}},
        )
        assert res_ctrl.status_code == 403
        assert "Controllers cannot modify permissions" in get_error_msg(res_ctrl)

        # Case B: Target device with wrong secret -> 401 Unauthorized
        mock_db_session.execute.return_value.scalar_one_or_none.return_value = target_dev
        res_wrong_sec = await client.patch(
            "/api/v1/devices/20/permissions",
            headers={"X-Device-Secret": "wrong_secret"},
            json={"permissions": {"view_screen": True, "control": True, "files": False}},
        )
        assert res_wrong_sec.status_code == 401
        assert "Invalid target device secret" in get_error_msg(res_wrong_sec)

        # Case C: Target device with valid secret -> 200 OK
        def mock_target_execute(query, *args, **kwargs):
            res = MagicMock()
            q_str = str(query)
            if "21" in q_str:
                res.scalar_one_or_none.return_value = controller_dev
            else:
                res.scalar_one_or_none.return_value = target_dev
            return res

        mock_db_session.execute = AsyncMock(side_effect=mock_target_execute)
        res_target = await client.patch(
            "/api/v1/devices/20/permissions",
            headers={"X-Device-Secret": target_secret},
            json={"permissions": {"view_screen": True, "control": True, "files": False}},
        )
        assert res_target.status_code == 200
        assert json.loads(target_dev.permissions)["view_screen"] is True
        assert json.loads(target_dev.permissions)["control"] is True


@pytest.mark.asyncio
async def test_brute_force_lockout_and_fail_closed_on_redis_down(test_app, mock_db_session, user_operator):
    """
    Verify:
    1. Dual brute-force lockout (5 failed attempts -> 429).
    2. Redis-down fails CLOSED (503 Service Unavailable) for pairing security.
    """
    mock_db_session.execute.return_value.scalar_one_or_none.return_value = None

    async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://127.0.0.1:8000") as client:
        # Submit 5 invalid attempts (i=0..4)
        for i in range(5):
            res = await client.post(
                "/api/v1/devices/pair/confirm",
                json={
                    "controller_device_id": "controller-device-1",
                    "code": f"0000000{i}",
                },
            )
            assert res.status_code == 400

        # 6th attempt triggers 429 Too Many Requests
        res_locked = await client.post(
            "/api/v1/devices/pair/confirm",
            json={
                "controller_device_id": "controller-device-1",
                "code": "99999999",
            },
        )
        assert res_locked.status_code == 429
        assert "Too many failed pairing attempts" in get_error_msg(res_locked)

        # Verify fail-closed when Redis is unreachable
        with patch("app.api.v1.devices.get_redis", side_effect=Exception("Redis connection refused")):
            res_down = await client.post(
                "/api/v1/devices/pair/confirm",
                json={
                    "controller_device_id": "controller-device-1",
                    "code": "11223344",
                },
            )
            assert res_down.status_code == 503
            assert "fail closed" in get_error_msg(res_down).lower()


@pytest.mark.asyncio
async def test_admin_device_and_activity_endpoints_with_role_enforcement(mock_db_session, admin_operator, user_operator):
    """Verify that /admin/devices and /admin/devices/activity require admin role."""
    app = create_app()
    app.dependency_overrides[get_db] = lambda: mock_db_session

    # Case 1: Non-admin operator receives 403 Forbidden
    app.dependency_overrides[get_current_user] = lambda: user_operator
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8000") as client:
        res_user = await client.get("/api/v1/admin/devices")
        assert res_user.status_code == 403

    # Case 2: Admin operator succeeds
    app.dependency_overrides[get_current_user] = lambda: admin_operator
    mock_res = MagicMock()
    mock_res.scalars.return_value.all.return_value = []
    mock_db_session.execute = AsyncMock(return_value=mock_res)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8000") as client:
        res_admin = await client.get("/api/v1/admin/devices")
        assert res_admin.status_code == 200
        assert isinstance(res_admin.json(), list)

        res_act = await client.get("/api/v1/admin/devices/activity")
        assert res_act.status_code == 200
        assert isinstance(res_act.json(), list)


@pytest.mark.asyncio
async def test_register_conflict_and_secret_rotation(test_app, mock_db_session, user_operator):
    """
    Verify registration security:
    1. A controller with only owner JWT registering the target's device_id gets 409
       and the target's secret hash is unchanged.
    2. Registering with invalid secret gets 409 and secret hash is unchanged.
    3. Target device with valid secret explicitly rotates secret (gets new secret),
       and the device role is NEVER changed.
    """
    initial_secret = "dummy_initial_secret" * 2
    initial_secret_hash = hash_pairing_code(initial_secret)

    existing_target = MultiDeviceConnection(
        id=50,
        user_id=360,
        device_id="target-device-50",
        device_name="Target Workstation",
        platform="windows",
        role="target",
        device_secret_hash=initial_secret_hash,
        permissions='{"view_screen":false,"control":false,"files":false}',
        status="active",
        created_at=datetime.now(timezone.utc),
    )

    mock_db_session.execute.return_value.scalar_one_or_none.return_value = existing_target

    async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://127.0.0.1:8000") as client:
        # 1. Controller with only owner JWT (no secret) attempts registration -> 409 Conflict
        res_no_sec = await client.post(
            "/api/v1/devices/register",
            json={
                "device_id": "target-device-50",
                "device_name": "Rogue Controller Impersonating Target",
                "platform": "windows",
                "role": "controller",
            },
        )
        assert res_no_sec.status_code == 409
        assert "Device already registered" in get_error_msg(res_no_sec)
        assert existing_target.device_secret_hash == initial_secret_hash
        assert existing_target.role == "target"

        # 2. Registration with invalid secret -> 409 Conflict
        res_bad_sec = await client.post(
            "/api/v1/devices/register",
            headers={"X-Device-Secret": "invalid_secret_key"},
            json={
                "device_id": "target-device-50",
                "device_name": "Rogue Impersonation",
                "platform": "windows",
                "role": "controller",
            },
        )
        assert res_bad_sec.status_code == 409
        assert "Device already registered" in get_error_msg(res_bad_sec)
        assert existing_target.device_secret_hash == initial_secret_hash
        assert existing_target.role == "target"

        # 3. Valid secret -> explicit rotation, role NEVER changes
        res_rotate = await client.post(
            "/api/v1/devices/register",
            headers={"X-Device-Secret": initial_secret},
            json={
                "device_id": "target-device-50",
                "device_name": "Target Workstation Renamed",
                "platform": "windows",
                "role": "controller",  # Attacker tries to downgrade/change role
            },
        )
        assert res_rotate.status_code == 200
        data = res_rotate.json()
        assert "device_secret" in data
        assert data["device_secret"] != initial_secret
        # Role must remain target!
        assert data["role"] == "target"
        assert existing_target.role == "target"
        assert existing_target.device_secret_hash == hash_pairing_code(data["device_secret"])


@pytest.mark.asyncio
async def test_revoke_lost_controller_with_jwt_only(test_app, mock_db_session, user_operator):
    """Verify that a lost controller can be revoked from another device with owner JWT alone."""
    controller_dev = MultiDeviceConnection(
        id=77,
        user_id=360,
        device_id="lost-controller-77",
        device_name="Lost Controller Tablet",
        platform="android",
        role="controller",
        device_secret_hash=hash_pairing_code("secret77"),
        status="active",
        created_at=datetime.now(timezone.utc),
    )

    mock_db_session.execute.return_value.scalar_one_or_none.return_value = controller_dev

    async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://127.0.0.1:8000") as client:
        # Owner revokes without X-Device-Secret header
        res = await client.delete("/api/v1/devices/77")
        assert res.status_code == 200
        data = res.json()
        assert data["status"] == "revoked"
        assert data["id"] == 77
        assert controller_dev.status == "revoked"
        assert controller_dev.revoked_at is not None


@pytest.mark.asyncio
async def test_get_devices_returns_online_and_last_seen(test_app, mock_db_session, user_operator):
    """Verify GET /devices returns online presence (from Redis) and last_seen_at."""
    target_dev = MultiDeviceConnection(
        id=88,
        user_id=360,
        device_id="online-device-88",
        device_name="Host Workstation",
        platform="windows",
        role="target",
        device_secret_hash=hash_pairing_code("sec88"),
        permissions='{"view_screen":true,"control":false,"files":false}',
        status="active",
        last_seen_at=datetime.now(timezone.utc),
        created_at=datetime.now(timezone.utc),
    )

    mock_res = MagicMock()
    mock_res.scalars.return_value.all.return_value = [target_dev]
    mock_db_session.execute = AsyncMock(return_value=mock_res)

    with patch("app.nexus.infrastructure.redis_repository.NexusRedisRepository.get_device_status", new_callable=AsyncMock) as mock_st:
        mock_st.return_value = {"status": "online", "role": "target"}
        async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://127.0.0.1:8000") as client:
            res = await client.get("/api/v1/devices")
            assert res.status_code == 200
            devices = res.json()
            assert len(devices) == 1
            d = devices[0]
            assert d["device_id"] == "online-device-88"
            assert d["online"] is True
            assert d["last_seen_at"] is not None


@pytest.mark.asyncio
async def test_real_shaped_jwt_claims_and_role_mapping():
    """Verify that get_current_user correctly normalizes real-shaped claims (e.g. Role: 4)."""
    from app.core.middleware.jwt_handler import get_current_user
    from app.core.security import create_access_token

    # Create real JWT token with integer claim Role: 4 (Admin)
    token = create_access_token(
        user_id=101,
        email="admin@jarvis.local",
        role=4,
    )

    creds = MagicMock()
    creds.credentials = token
    user = get_current_user(creds)
    assert user["user_id"] == "101"
    assert user["role"] == "admin"
    assert user["name"] == "admin@jarvis.local"
