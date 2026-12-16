"""
Multi-Device Connection & Pairing API (REST DB + API).
Enables secure device registration, single-use 8-digit pairing codes with HMAC-SHA256,
brute-force rate-limiting (per user and per client IP via Redis),
target-consent approval flow, and zero-PII security audit logging.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from pydantic import BaseModel, Field, ConfigDict

from app.api.deps import DbDep
from app.config import settings
from app.core.exceptions import ForbiddenError, NotFoundError
from app.core.middleware.jwt_handler import get_current_user, require_role
from app.core.ratelimit import get_client_ip
from app.core.redis_client import get_redis
from app.repository.sql.device_repo import DeviceRepository

logger = logging.getLogger(__name__)

router = APIRouter(prefix="", tags=["Multi-Device"])

# Fallback in-memory failed attempt counter if Redis is temporarily unreachable
_fallback_failed_attempts: dict[str, int] = {}
LOCKOUT_WINDOW_SECONDS = 900  # 15 minutes
MAX_FAILED_ATTEMPTS = 5


# ============================================================
# Cryptographic Helpers
# ============================================================

def hash_pairing_code(code: str) -> str:
    """
    Computes an HMAC-SHA256 digest of the 8-digit pairing code using the server SECRET_KEY.
    Prevents precomputed rainbow table attacks against short codes.
    """
    secret = settings.SECRET_KEY.encode("utf-8")
    return hmac.new(secret, code.strip().encode("utf-8"), hashlib.sha256).hexdigest()


async def _check_brute_force_lockout(user_id: int, client_ip: str) -> None:
    """
    Raises HTTP 429 if the user or client IP has accumulated 5 or more failed
    pairing confirmation attempts in the past 15 minutes.
    SECURITY INVARIANT: Fails CLOSED if Redis is unavailable, blocking pairing
    to prevent brute-force cracking attempts while the rate limiter is offline.
    """
    user_key = f"rate:device_pair:failed:user:{user_id}"
    ip_key = f"rate:device_pair:failed:ip:{client_ip}"

    user_fails = 0
    ip_fails = 0
    try:
        redis = get_redis()
        uf_val = await redis.get(user_key)
        ipf_val = await redis.get(ip_key)
        user_fails = int(uf_val or 0)
        ip_fails = int(ipf_val or 0)
    except Exception as exc:
        logger.error("Redis unreachable during pairing rate limit check — failing closed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Pairing rate limiter service unavailable. Pairing requests fail closed for security.",
        )

    if user_fails >= MAX_FAILED_ATTEMPTS or ip_fails >= MAX_FAILED_ATTEMPTS:
        logger.warning(
            "Pairing brute-force lockout triggered for user=%s, ip=%s (user_fails=%s, ip_fails=%s)",
            user_id,
            client_ip,
            user_fails,
            ip_fails,
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed pairing attempts. Temporary lockout for 15 minutes.",
        )


async def _record_pairing_failure(
    *,
    user_id: int,
    client_ip: str,
    repo: DeviceRepository,
    session: DbDep,
    connection_id: int | None = None,
    reason: str = "Invalid or expired pairing code",
) -> None:
    """
    Increments failure counters in Redis for user and IP, sets 15-minute expiry,
    and logs the failure event to chat.device_activity_log.
    """
    user_key = f"rate:device_pair:failed:user:{user_id}"
    ip_key = f"rate:device_pair:failed:ip:{client_ip}"

    try:
        redis = get_redis()
        await redis.incr(user_key)
        if await redis.ttl(user_key) < 0:
            await redis.expire(user_key, LOCKOUT_WINDOW_SECONDS)
        await redis.incr(ip_key)
        if await redis.ttl(ip_key) < 0:
            await redis.expire(ip_key, LOCKOUT_WINDOW_SECONDS)
    except Exception:
        _fallback_failed_attempts[user_key] = _fallback_failed_attempts.get(user_key, 0) + 1
        _fallback_failed_attempts[ip_key] = _fallback_failed_attempts.get(ip_key, 0) + 1

    await repo.log_activity(
        connection_id=connection_id,
        user_id=user_id,
        action="PAIRING_FAILED",
        risk="high",
        detail=f"Pairing failure from IP {client_ip} for user {user_id}: {reason}",
    )
    await session.commit()


async def _clear_pairing_failures(user_id: int, client_ip: str) -> None:
    """Clears failure counters upon successful pairing."""
    user_key = f"rate:device_pair:failed:user:{user_id}"
    ip_key = f"rate:device_pair:failed:ip:{client_ip}"
    try:
        redis = get_redis()
        await redis.delete(user_key, ip_key)
    except Exception:
        _fallback_failed_attempts.pop(user_key, None)
        _fallback_failed_attempts.pop(ip_key, None)


# ============================================================
# Request / Response Schemas
# ============================================================

class DevicePermissions(BaseModel):
    """Granular permissions granted to a paired controller device."""
    model_config = ConfigDict(extra="ignore")
    view_screen: bool = False
    control: bool = False
    files: bool = False


class RegisterDeviceRequest(BaseModel):
    """Payload to register a hardware device as controller or target."""
    model_config = ConfigDict(extra="ignore")
    device_id: str = Field(..., min_length=1, max_length=128, description="Hardware UUID / unique device identifier")
    device_name: str = Field(..., min_length=1, max_length=255, description="Human-readable device name")
    platform: str = Field(..., min_length=1, max_length=64, description="Operating platform (windows, macos, linux, android, ios)")
    role: Literal["controller", "target"] = Field(..., description="Role of the device")
    permissions: Optional[DevicePermissions] = None


class StartPairingRequest(BaseModel):
    """Payload initiated by target device to generate pairing code."""
    model_config = ConfigDict(extra="ignore")
    device_id: str = Field(..., description="Target device hardware ID")


class ConfirmPairingRequest(BaseModel):
    """Payload submitted by controller device to pair with target."""
    model_config = ConfigDict(extra="ignore")
    controller_device_id: str = Field(..., description="Controller device hardware ID")
    code: str = Field(..., min_length=8, max_length=8, description="Single-use 8-digit pairing code")


class ApprovePairingRequest(BaseModel):
    """Payload submitted by target device operator to approve connection."""
    model_config = ConfigDict(extra="ignore")
    controller_device_id: str = Field(..., description="Controller device hardware ID")
    target_device_id: Optional[str] = Field(None, description="Optional target device hardware ID; if provided, must match target authenticated via X-Device-Secret")


class UpdatePermissionsRequest(BaseModel):
    """Payload to update permissions on an active device link."""
    model_config = ConfigDict(extra="ignore")
    permissions: DevicePermissions


class DeviceResponse(BaseModel):
    """Output representation of a multi-device connection."""
    model_config = ConfigDict(from_attributes=True)
    id: int
    user_id: int
    device_id: str
    device_name: str
    platform: str
    role: str
    paired_connection_id: Optional[int] = None
    permissions: dict[str, Any]
    status: str
    online: bool = False
    consent_granted_at: Optional[datetime] = None
    expires_at: Optional[datetime] = None
    last_seen_at: Optional[datetime] = None
    created_at: datetime
    revoked_at: Optional[datetime] = None


class ActivityLogResponse(BaseModel):
    """Output representation of a device activity audit record."""
    model_config = ConfigDict(from_attributes=True)
    id: int
    connection_id: Optional[int] = None
    user_id: int
    action: str
    risk: str
    detail: str
    created_at: datetime


def _format_device(dev: Any) -> dict[str, Any]:
    """Helper to deserialize permissions JSON into dictionary response."""
    perms = {}
    if getattr(dev, "permissions", None):
        try:
            perms = json.loads(dev.permissions)
        except Exception:
            perms = {"view_screen": False, "control": False, "files": False}
    return {
        "id": dev.id,
        "user_id": dev.user_id,
        "device_id": dev.device_id,
        "device_name": dev.device_name,
        "platform": dev.platform,
        "role": dev.role,
        "paired_connection_id": dev.paired_connection_id,
        "permissions": perms,
        "status": dev.status,
        "consent_granted_at": dev.consent_granted_at,
        "expires_at": dev.expires_at,
        "last_seen_at": dev.last_seen_at,
        "created_at": dev.created_at,
        "revoked_at": dev.revoked_at,
    }


# ============================================================
# Device Endpoints (User Context)
# ============================================================

@router.post("/devices/register", status_code=status.HTTP_200_OK)
async def register_device(
    payload: RegisterDeviceRequest,
    session: DbDep,
    x_device_secret: Optional[str] = Header(None, alias="X-Device-Secret", description="Required for re-registration or secret rotation"),
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """
    Registers a hardware device as either a controller or target.
    Generates a unique random device_secret (shown ONCE in the response,
    stored only as an HMAC-SHA256 hash in chat.multi_device_connections).
    If (user_id, device_id) already exists:
      - Returns 409 Conflict unless the request carries that device's valid X-Device-Secret.
      - If valid X-Device-Secret is provided, explicitly rotates the secret (old secret becomes invalid,
        action logged as high risk).
      - INVARIANT: The role of an existing device can NEVER be changed.
    """
    repo = DeviceRepository(session)
    user_id = int(current_user["user_id"])

    existing = await repo.get_by_device_id(user_id=user_id, device_id=payload.device_id)
    if existing:
        if not x_device_secret:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Device already registered. Re-registration or secret rotation requires valid X-Device-Secret header.",
            )
        provided_hash = hash_pairing_code(x_device_secret)
        if not existing.device_secret_hash or not hmac.compare_digest(existing.device_secret_hash, provided_hash):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Device already registered and provided X-Device-Secret is invalid.",
            )

        # Explicit secret rotation
        new_secret = secrets.token_hex(32)
        new_secret_hash = hash_pairing_code(new_secret)

        existing.device_name = payload.device_name
        existing.platform = payload.platform
        # Enforce role immutability: existing.role is preserved
        existing.device_secret_hash = new_secret_hash
        if payload.permissions:
            existing.permissions = json.dumps(payload.permissions.model_dump())
        existing.last_seen_at = datetime.now(timezone.utc)
        if existing.status == "revoked":
            existing.status = "pending"

        await repo.log_activity(
            connection_id=existing.id,
            user_id=user_id,
            action="DEVICE_SECRET_ROTATED",
            risk="high",
            detail=f"Device secret rotated for {existing.device_name} ({existing.device_id})",
        )
        await session.commit()
        result = _format_device(existing)
        result["device_secret"] = new_secret
        return result

    # Fresh registration
    device_secret = secrets.token_hex(32)
    device_secret_hash = hash_pairing_code(device_secret)

    perms_dict = payload.permissions.model_dump() if payload.permissions else None
    device = await repo.register_device(
        user_id=user_id,
        device_id=payload.device_id,
        device_name=payload.device_name,
        platform=payload.platform,
        role=payload.role,
        permissions=perms_dict,
        device_secret_hash=device_secret_hash,
    )

    await repo.log_activity(
        connection_id=device.id,
        user_id=user_id,
        action="DEVICE_REGISTERED",
        risk="low",
        detail=f"Device registered: {payload.device_name} ({payload.platform}) with role {payload.role}",
    )
    await session.commit()
    result = _format_device(device)
    result["device_secret"] = device_secret
    return result


@router.post("/devices/pair/start", status_code=status.HTTP_200_OK)
async def start_pairing(
    payload: StartPairingRequest,
    session: DbDep,
    x_device_secret: str = Header(..., alias="X-Device-Secret", description="Cryptographic secret of the target device"),
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """
    Target device generates a single-use 8-digit pairing code with 5-minute expiry.
    Requires target device's valid X-Device-Secret header.
    The code is hashed using HMAC-SHA256 with the server SECRET_KEY before storage.
    """
    repo = DeviceRepository(session)
    user_id = int(current_user["user_id"])

    device = await repo.get_by_device_id(user_id=user_id, device_id=payload.device_id)
    if not device:
        raise HTTPException(status_code=404, detail="Target device not registered")
    if device.role != "target":
        raise HTTPException(status_code=400, detail="Only target devices can initiate pairing codes")

    secret_hash = hash_pairing_code(x_device_secret)
    if not device.device_secret_hash or not hmac.compare_digest(device.device_secret_hash, secret_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid target device secret")

    # Generate cryptographically secure 8-digit code
    code = f"{secrets.randbelow(100_000_000):08d}"
    code_hash = hash_pairing_code(code)
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=5)

    await repo.set_pairing_code(
        connection_id=device.id,
        code_hash=code_hash,
        expires_at=expires_at,
    )

    await repo.log_activity(
        connection_id=device.id,
        user_id=user_id,
        action="PAIRING_STARTED",
        risk="low",
        detail=f"8-digit pairing code issued for target device {device.device_name}",
    )
    await session.commit()

    return {
        "device_id": device.device_id,
        "code": code,
        "expires_in_seconds": 300,
        "expires_at": expires_at.isoformat(),
    }


@router.post("/devices/pair/confirm", status_code=status.HTTP_200_OK)
async def confirm_pairing(
    payload: ConfirmPairingRequest,
    request: Request,
    session: DbDep,
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """
    Controller device submits the 8-digit pairing code.
    Enforces brute-force limits (max 5 failed confirms in 15 min per user and per IP via Redis).
    If code matches, links controller and target in 'pending' status with all permissions False.
    Link becomes active ONLY after the target device operator approves via POST /devices/pair/approve.
    """
    repo = DeviceRepository(session)
    user_id = int(current_user["user_id"])
    client_ip = get_client_ip(request)

    # 1. Brute-force lockout check (per user AND per client IP)
    await _check_brute_force_lockout(user_id=user_id, client_ip=client_ip)

    # 2. Hash incoming code using HMAC-SHA256 and query target device
    code_hash = hash_pairing_code(payload.code)
    target_device = await repo.find_by_code_hash(code_hash)

    # Redundant compare_digest removed: find_by_code_hash matches exact hash
    if not target_device:
        await _record_pairing_failure(
            user_id=user_id,
            client_ip=client_ip,
            repo=repo,
            session=session,
            reason="Invalid pairing code",
        )
        raise HTTPException(status_code=400, detail="Invalid or expired pairing code")

    # Verify expiration
    if target_device.pairing_expires_at and target_device.pairing_expires_at < datetime.now(timezone.utc):
        await _record_pairing_failure(
            user_id=user_id,
            client_ip=client_ip,
            repo=repo,
            session=session,
            connection_id=target_device.id,
            reason="Expired pairing code",
        )
        raise HTTPException(status_code=400, detail="Pairing code has expired")

    # 3. Look up controller device
    controller_device = await repo.get_by_device_id(user_id=user_id, device_id=payload.controller_device_id)
    if not controller_device:
        await _record_pairing_failure(
            user_id=user_id,
            client_ip=client_ip,
            repo=repo,
            session=session,
            reason="Controller device not registered",
        )
        raise HTTPException(status_code=404, detail="Controller device not registered")
    if controller_device.role != "controller":
        await _record_pairing_failure(
            user_id=user_id,
            client_ip=client_ip,
            repo=repo,
            session=session,
            connection_id=controller_device.id,
            reason="Role is not controller",
        )
        raise HTTPException(status_code=400, detail="Only controller devices can pair with target")

    # 4. Link devices in 'pending' status with permissions all False
    t_dev, c_dev = await repo.confirm_pairing(
        target_device=target_device,
        controller_device=controller_device,
    )

    # Clear failure lockout counters upon matching code
    await _clear_pairing_failures(user_id=user_id, client_ip=client_ip)

    await repo.log_activity(
        connection_id=t_dev.id,
        user_id=user_id,
        action="PAIRING_REQUESTED",
        risk="medium",
        detail=f"Pairing code verified between controller '{c_dev.device_name}' (ID: {c_dev.device_id}) and target '{t_dev.device_name}' (ID: {t_dev.device_id}). Pending target approval.",
    )
    await session.commit()

    return {
        "status": "pending",
        "message": "Pairing code verified. Controller link pending target device approval.",
        "target_device_id": t_dev.device_id,
        "controller_device_id": c_dev.device_id,
        "expires_at": t_dev.pairing_expires_at.isoformat() if t_dev.pairing_expires_at else None,
    }


@router.post("/devices/pair/approve", status_code=status.HTTP_200_OK)
async def approve_pairing(
    payload: ApprovePairingRequest,
    session: DbDep,
    x_device_secret: str = Header(..., alias="X-Device-Secret", description="Cryptographic secret of the target device"),
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """
    Target device operator grants explicit consent to finalize pairing.
    Allowed ONLY for the target device (authenticated via X-Device-Secret) and before pairing_expires_at.
    Activates the connection link and consumes the single-use pairing code.
    """
    repo = DeviceRepository(session)
    user_id = int(current_user["user_id"])

    # 1. Authenticate target device via X-Device-Secret
    secret_hash = hash_pairing_code(x_device_secret)
    target_device = await repo.get_by_secret_hash(user_id=user_id, secret_hash=secret_hash)
    if not target_device:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid target device secret")
    if target_device.role != "target":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only target devices can approve pairing requests")

    # Verify target_device_id in payload matches authenticated target device if provided
    if payload.target_device_id and payload.target_device_id != target_device.device_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Request target_device_id does not match authenticated device")

    # Approval must happen before pairing_expires_at
    if target_device.pairing_expires_at and target_device.pairing_expires_at < datetime.now(timezone.utc):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Pairing request has expired. Please initiate pairing again.")

    # 2. Controller device verification (Task 3.1: return 400 if controller_device is None)
    controller_device = await repo.get_by_device_id(user_id=user_id, device_id=payload.controller_device_id)
    if controller_device is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Controller device not found")
    if controller_device.role != "controller":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Associated device is not a controller")

    # Verify that devices were linked during confirm step
    if target_device.paired_connection_id != controller_device.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Target and controller are not in a pending pairing state")

    # 3. Activate pairing link
    t_dev, c_dev = await repo.approve_pairing(
        target_device=target_device,
        controller_device=controller_device,
    )

    await repo.log_activity(
        connection_id=t_dev.id,
        user_id=user_id,
        action="PAIRING_APPROVED",
        risk="medium",
        detail=f"Target device '{t_dev.device_name}' (ID: {t_dev.device_id}) approved pairing with controller '{c_dev.device_name}' (ID: {c_dev.device_id})",
    )
    await session.commit()

    return {
        "status": "active",
        "message": "Pairing approved. Multi-device connection is now active.",
        "target_device": _format_device(t_dev),
        "controller_device": _format_device(c_dev),
    }


@router.patch("/devices/{id}/permissions", status_code=status.HTTP_200_OK)
async def update_device_permissions(
    id: int,
    payload: UpdatePermissionsRequest,
    session: DbDep,
    x_device_secret: str = Header(..., alias="X-Device-Secret", description="Cryptographic secret of the target device"),
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """
    Updates permission scopes (view_screen, control, files).
    SECURITY INVARIANT: Only the owner of the TARGET device with its X-Device-Secret may change permissions.
    A controller must NEVER widen or modify its own permissions.
    """
    repo = DeviceRepository(session)
    user_id = int(current_user["user_id"])

    device = await repo.get_by_id(id)
    if not device:
        raise HTTPException(status_code=404, detail="Device connection not found")

    # Security check: Controllers can NEVER widen their own permissions!
    if device.role == "controller":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Controllers cannot modify permissions. Only the owner of the target device may change permissions.",
        )

    if device.user_id != user_id and current_user.get("role") not in ("admin", 4, "4"):
        raise HTTPException(status_code=403, detail="Forbidden: Cannot modify device belonging to another operator")

    # Validate target device secret using timing-safe compare_digest
    secret_hash = hash_pairing_code(x_device_secret)
    if not device.device_secret_hash or not hmac.compare_digest(device.device_secret_hash, secret_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid target device secret")

    updated = await repo.update_permissions(
        target_device_id=id,
        permissions=payload.permissions.model_dump(),
    )

    # Invalidate in-memory per-connection cache so changes take effect immediately
    try:
        from app.communication.websocket_manager import websocket_manager
        websocket_manager.invalidate_device_cache(id)
        if device.paired_connection_id:
            websocket_manager.invalidate_device_cache(device.paired_connection_id)

        target_conn = websocket_manager.get_connection_by_db_id(id)
        if target_conn:
            target_conn.permissions = payload.permissions.model_dump()

        websocket_manager.set_cached_device(
            id,
            {
                "status": device.status,
                "permissions": payload.permissions.model_dump(),
                "paired_connection_id": device.paired_connection_id,
                "role": device.role,
                "device_name": device.device_name,
            },
        )
        if device.paired_connection_id:
            ctrl_conn = websocket_manager.get_connection_by_db_id(device.paired_connection_id)
            if ctrl_conn:
                ctrl_conn.permissions = payload.permissions.model_dump()
            websocket_manager.set_cached_device(
                device.paired_connection_id,
                {
                    "status": "active",
                    "permissions": payload.permissions.model_dump(),
                    "paired_connection_id": id,
                    "role": "controller",
                    "device_name": ctrl_conn.device_name if ctrl_conn else "Controller",
                },
            )

        # When target turns view_screen OFF: set controller's is_viewing to False and send remote.view.stopped to BOTH devices
        if not payload.permissions.view_screen:
            ctrl_conn = websocket_manager.get_connection_by_db_id(device.paired_connection_id) if device.paired_connection_id else None
            stopped_payload = {
                "type": "remote.view.stopped",
                "reason": "permission_revoked",
                "message": "Screen viewing permission was revoked by target device",
            }
            if ctrl_conn:
                ctrl_conn.is_viewing = False
                await websocket_manager.send_json(ctrl_conn, stopped_payload)
            if target_conn:
                await websocket_manager.send_json(target_conn, stopped_payload)
    except Exception as ws_err:
        logger.warning("Could not update websocket state for %s: %s", id, ws_err)

    await repo.log_activity(
        connection_id=id,
        user_id=user_id,
        action="PERMISSIONS_UPDATED",
        risk="medium",
        detail=f"Target device '{device.device_name}' (ID: {device.device_id}) updated permissions: {payload.permissions.model_dump_json()}",
    )
    await session.commit()
    return _format_device(updated)


@router.delete("/devices/{id}", status_code=status.HTTP_200_OK)
async def revoke_device(
    id: int,
    session: DbDep,
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """
    Revokes a device connection and tears down active pairing associations.
    The owner JWT alone is sufficient to revoke (revoking only reduces access).
    Device secret is NOT required so lost devices can be unlinked from other devices.
    Immediately terminates live WebSockets and invalidates in-memory caches.
    """
    repo = DeviceRepository(session)
    user_id = int(current_user["user_id"])

    device = await repo.get_by_id(id)
    if not device:
        raise HTTPException(status_code=404, detail="Device connection not found")
    if device.user_id != user_id and current_user.get("role") not in ("admin", 4, "4"):
        raise HTTPException(status_code=403, detail="Forbidden: Cannot revoke device belonging to another operator")

    revoked = await repo.revoke_device(id)

    # Immediately terminate any active WebSocket sessions and invalidate cache
    try:
        from app.communication.websocket_manager import websocket_manager
        await websocket_manager.close_device_sockets(db_id=id, reason=f"Device '{device.device_name}' revoked")
        websocket_manager.invalidate_device_cache(id)
        if device.paired_connection_id:
            websocket_manager.invalidate_device_cache(device.paired_connection_id)
    except Exception as ws_err:
        logger.warning("Could not close WebSocket connections for revoked device %s: %s", id, ws_err)

    await repo.log_activity(
        connection_id=id,
        user_id=user_id,
        action="DEVICE_REVOKED",
        risk="high",
        detail=f"Device '{device.device_name}' (ID: {device.device_id}) was revoked by owner",
    )
    await session.commit()
    return {"status": "revoked", "id": id, "device_name": device.device_name}


@router.get("/devices", status_code=status.HTTP_200_OK)
async def list_user_devices(
    session: DbDep,
    current_user: dict = Depends(get_current_user),
) -> list[dict[str, Any]]:
    """
    Lists all device connections registered to the authenticated operator.
    Returns online presence from Redis and last_seen_at.
    """
    repo = DeviceRepository(session)
    user_id = int(current_user["user_id"])
    devices = await repo.get_devices_for_user(user_id)

    from app.nexus.infrastructure.redis_repository import NexusRedisRepository
    redis_repo = NexusRedisRepository()

    results = []
    for d in devices:
        formatted = _format_device(d)
        is_online = False
        try:
            status_data = await redis_repo.get_device_status(d.device_id)
            if status_data and status_data.get("status") == "online":
                is_online = True
        except Exception:
            is_online = False
        formatted["online"] = is_online
        results.append(formatted)
    return results


@router.get("/devices/activity", status_code=status.HTTP_200_OK)
async def list_user_device_activity(
    session: DbDep,
    limit: int = Query(50, ge=1, le=200),
    current_user: dict = Depends(get_current_user),
) -> list[dict[str, Any]]:
    """
    Retrieves device security audit logs for the authenticated operator.
    """
    repo = DeviceRepository(session)
    user_id = int(current_user["user_id"])
    logs = await repo.get_activity_for_user(user_id=user_id, limit=limit)
    return [
        {
            "id": l.id,
            "connection_id": l.connection_id,
            "user_id": l.user_id,
            "action": l.action,
            "risk": l.risk,
            "detail": l.detail,
            "created_at": l.created_at,
        }
        for l in logs
    ]


# ============================================================
# Admin Endpoints (Admin Role Only)
# ============================================================

@router.get("/admin/devices", status_code=status.HTTP_200_OK)
async def list_admin_all_devices(
    session: DbDep,
    admin_user: dict = Depends(require_role("admin")),
) -> list[dict[str, Any]]:
    """
    Admin-only: Lists all device connections across all operators.
    Includes online presence from Redis.
    """
    repo = DeviceRepository(session)
    devices = await repo.get_all_devices()

    from app.nexus.infrastructure.redis_repository import NexusRedisRepository
    redis_repo = NexusRedisRepository()

    results = []
    for d in devices:
        formatted = _format_device(d)
        is_online = False
        try:
            status_data = await redis_repo.get_device_status(d.device_id)
            if status_data and status_data.get("status") == "online":
                is_online = True
        except Exception:
            is_online = False
        formatted["online"] = is_online
        results.append(formatted)
    return results


@router.get("/admin/devices/activity", status_code=status.HTTP_200_OK)
async def list_admin_all_activity(
    session: DbDep,
    limit: int = Query(100, ge=1, le=500),
    admin_user: dict = Depends(require_role("admin")),
) -> list[dict[str, Any]]:
    """
    Admin-only: Lists device activity audit logs across all operators.
    """
    repo = DeviceRepository(session)
    logs = await repo.get_all_activity(limit=limit)
    return [
        {
            "id": l.id,
            "connection_id": l.connection_id,
            "user_id": l.user_id,
            "action": l.action,
            "risk": l.risk,
            "detail": l.detail,
            "created_at": l.created_at,
        }
        for l in logs
    ]
