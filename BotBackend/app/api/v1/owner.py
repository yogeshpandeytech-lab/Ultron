import logging
import time
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import DbDep
from app.core.middleware.jwt_handler import require_role
from app.core.redis_client import get_redis
from app.core.vault import MemoryVault, derive_kek, unwrap_dek
from app.db.tables import OwnerVault

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/owner", tags=["Owner Vault"])

# In-memory fallback lockout for vault unlock attempts when Redis is down
_fallback_vault_lockouts: dict[str, tuple[int, float]] = {}


class UnlockRequest(BaseModel):
    passphrase: str | None = Field(default=None, description="Master passphrase")
    recovery_code: str | None = Field(default=None, description="One-time recovery code")


def _verify_localhost(request: Request) -> None:
    client_host = request.client.host if request.client else ""
    if client_host not in {"127.0.0.1", "::1", "localhost", "testclient"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Owner vault unlock is strictly restricted to local loopback (localhost).",
        )


@router.get("/status")
async def get_owner_status(request: Request, db: DbDep):
    _verify_localhost(request)
    vault = MemoryVault.get_instance()
    result = await db.execute(select(OwnerVault).limit(1))
    owner_vault = result.scalar_one_or_none()
    return {
        "owner_configured": owner_vault is not None,
        "is_unlocked": vault.is_unlocked(),
        "idle_timeout_seconds": vault.idle_timeout_seconds,
    }


@router.post("/unlock")
async def unlock_owner_vault(
    request: Request,
    payload: UnlockRequest,
    db: DbDep,
    current_user: dict = Depends(require_role("admin")),
):
    _verify_localhost(request)
    client_ip = request.client.host if request.client else "127.0.0.1"
    user_identifier = current_user.get("user_id") or "owner"
    lock_key = f"auth:vault_lockout:{user_identifier}:{client_ip}"
    redis = get_redis()
    attempts = 0
    now = time.time()
    ttl_remaining = 300

    try:
        raw = await redis.get(lock_key)
        if raw is not None:
            attempts = int(raw)
            ttl = await redis.ttl(lock_key)
            if ttl > 0:
                ttl_remaining = ttl
    except Exception:
        if lock_key in _fallback_vault_lockouts:
            cnt, exp = _fallback_vault_lockouts[lock_key]
            if now < exp:
                attempts = cnt
                ttl_remaining = max(1, int(exp - now))
            else:
                _fallback_vault_lockouts.pop(lock_key, None)

    if attempts >= 5:
        ttl_mins = max(1, ttl_remaining // 60)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Vault unlock locked due to repeated failed attempts. Try again in {ttl_mins} minutes.",
        )

    if not payload.passphrase and not payload.recovery_code:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Must provide either passphrase or recovery_code to unlock vault.",
        )

    result = await db.execute(select(OwnerVault).limit(1))
    vault_record = result.scalar_one_or_none()
    if not vault_record:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Owner vault has not been initialized. Please run 'python -m app.cli create-owner'.",
        )

    dek: bytes | None = None
    failed = False
    fail_detail = "Invalid master passphrase."

    if payload.passphrase:
        salt = bytes.fromhex(vault_record.salt)
        kek = derive_kek(payload.passphrase, salt)
        try:
            dek = unwrap_dek(kek, vault_record.dek_nonce, vault_record.wrapped_dek)
        except Exception as e:
            logger.exception(f"unwrap_dek failed with passphrase: {e}")
            failed = True
            fail_detail = "Invalid master passphrase."
    elif payload.recovery_code:
        clean_code = payload.recovery_code.strip().upper()
        salt = bytes.fromhex(vault_record.recovery_salt)
        kek = derive_kek(clean_code, salt)
        try:
            dek = unwrap_dek(kek, vault_record.recovery_nonce, vault_record.wrapped_dek_recovery)
        except Exception:
            failed = True
            fail_detail = "Invalid recovery code."

    if failed or dek is None:
        new_attempts = attempts + 1
        backoff_seconds = min(900, 300 * (2 ** max(0, new_attempts - 5)))
        try:
            await redis.set(lock_key, str(new_attempts), ex=backoff_seconds)
        except Exception:
            _fallback_vault_lockouts[lock_key] = (new_attempts, now + backoff_seconds)
        if new_attempts >= 5:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Vault unlock locked due to repeated failed attempts. Try again in 5 minutes.",
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=fail_detail,
        )

    # Success: clear lockout
    try:
        await redis.delete(lock_key)
    except Exception:
        pass
    _fallback_vault_lockouts.pop(lock_key, None)

    MemoryVault.get_instance().set_dek(dek)
    logger.info("Owner vault unlocked successfully into memory.")
    return {"success": True, "message": "Owner vault unlocked successfully.", "is_unlocked": True}


@router.post("/lock")
async def lock_owner_vault(
    request: Request,
    current_user: dict = Depends(require_role("admin")),
):
    _verify_localhost(request)
    MemoryVault.get_instance().lock()
    logger.info("Owner vault locked. DEK purged from memory.")
    return {"success": True, "message": "Owner vault locked successfully.", "is_unlocked": False}


class PrivacySettingsPayload(BaseModel):
    allowlist: list[str | dict[str, str]] = Field(default_factory=list)  # "app" or {process, title_regex}
    denylist: list[str] = Field(default_factory=list)


@router.get("/privacy-settings")
async def get_privacy_settings(
    request: Request,
    db: DbDep,
    current_user: dict = Depends(require_role("admin")),
):
    import json
    from app.db.tables import OwnerPrivacySettings
    user_id = int(current_user.get("user_id") or current_user.get("sub") or 1)
    result = await db.execute(select(OwnerPrivacySettings).where(OwnerPrivacySettings.user_id == user_id))
    entry = result.scalar_one_or_none()
    if not entry:
        return {"allowlist": [], "denylist": []}
    return {
        "allowlist": json.loads(entry.allowlist or "[]"),
        "denylist": json.loads(entry.denylist or "[]"),
    }


@router.put("/privacy-settings")
async def update_privacy_settings(
    body: PrivacySettingsPayload,
    request: Request,
    db: DbDep,
    current_user: dict = Depends(require_role("admin")),
):
    import json
    from app.db.tables import OwnerPrivacySettings
    user_id = int(current_user.get("user_id") or current_user.get("sub") or 1)
    result = await db.execute(select(OwnerPrivacySettings).where(OwnerPrivacySettings.user_id == user_id))
    entry = result.scalar_one_or_none()

    allow_clean: list[str | dict[str, str]] = []
    for item in body.allowlist:
        process = (item.get("process", "") if isinstance(item, dict) else item).strip().lower()
        if not process:
            continue
        title_regex = item.get("title_regex", "").strip() if isinstance(item, dict) else ""
        if isinstance(item, dict):
            allow_clean.append({"process": process, **({"title_regex": title_regex} if title_regex else {})})
        else:
            allow_clean.append(process)
    deny_clean = [str(x).strip().lower() for x in body.denylist if str(x).strip()]

    if not entry:
        entry = OwnerPrivacySettings(
            user_id=user_id,
            allowlist=json.dumps(allow_clean),
            denylist=json.dumps(deny_clean),
        )
        db.add(entry)
    else:
        entry.allowlist = json.dumps(allow_clean)
        entry.denylist = json.dumps(deny_clean)

    await db.commit()
    from app.core.owner_privacy import set_denylist

    set_denylist(deny_clean)
    return {"status": "ok", "allowlist": allow_clean, "denylist": deny_clean}


# ============================================================
# OWNER PERSONA SETTINGS (Phase 1)
# ============================================================

from app.persona.models import PersonaSettings, PersonaLanguage
from app.db.tables import OwnerPersona


@router.get("/persona")
async def get_owner_persona(
    request: Request,
    db: DbDep,
    current_user: dict = Depends(require_role("admin")),
):
    user_id = int(current_user.get("user_id") or current_user.get("sub") or 1)
    result = await db.execute(select(OwnerPersona).where(OwnerPersona.owner_id == user_id))
    entry = result.scalar_one_or_none()
    if not entry:
        return PersonaSettings()

    return PersonaSettings(
        enabled=entry.persona_enabled,
        roast_level=entry.roast_level,
        opt_in_roast_2_3=entry.opt_in_roast_2_3,
        primary_language=PersonaLanguage(entry.primary_language),
        banter_while_working=entry.banter_while_working,
        owner_nickname=entry.owner_nickname,
    )


@router.put("/persona")
async def update_owner_persona(
    payload: PersonaSettings,
    request: Request,
    db: DbDep,
    current_user: dict = Depends(require_role("admin")),
):
    user_id = int(current_user.get("user_id") or current_user.get("sub") or 1)

    # Invariant: Roast level 2 & 3 strictly require explicit opt-in
    if payload.roast_level in (2, 3) and not payload.opt_in_roast_2_3:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Roast levels 2 and 3 require opt_in_roast_2_3 to be enabled explicitly.",
        )

    result = await db.execute(select(OwnerPersona).where(OwnerPersona.owner_id == user_id))
    entry = result.scalar_one_or_none()

    lang_val = payload.primary_language.value if hasattr(payload.primary_language, "value") else str(payload.primary_language)

    if not entry:
        entry = OwnerPersona(
            owner_id=user_id,
            persona_enabled=payload.enabled,
            roast_level=payload.roast_level,
            opt_in_roast_2_3=payload.opt_in_roast_2_3,
            primary_language=lang_val,
            banter_while_working=payload.banter_while_working,
            owner_nickname=payload.owner_nickname,
        )
        db.add(entry)
    else:
        entry.persona_enabled = payload.enabled
        entry.roast_level = payload.roast_level
        entry.opt_in_roast_2_3 = payload.opt_in_roast_2_3
        entry.primary_language = lang_val
        entry.banter_while_working = payload.banter_while_working
        entry.owner_nickname = payload.owner_nickname

    await db.commit()
    return {"status": "ok", "settings": payload.model_dump()}


@router.post("/persona/reset-tone")
async def reset_owner_persona_tone(
    request: Request,
    db: DbDep,
    current_user: dict = Depends(require_role("admin")),
):
    """Emergency reset to roast_level = 0 (Serious)."""
    user_id = int(current_user.get("user_id") or current_user.get("sub") or 1)
    result = await db.execute(select(OwnerPersona).where(OwnerPersona.owner_id == user_id))
    entry = result.scalar_one_or_none()

    if not entry:
        entry = OwnerPersona(
            owner_id=user_id,
            persona_enabled=True,
            roast_level=0,
            opt_in_roast_2_3=False,
            primary_language="hinglish",
            banter_while_working=True,
            owner_nickname="Boss",
        )
        db.add(entry)
    else:
        entry.roast_level = 0

    await db.commit()
    return {"status": "ok", "message": "Tone reset to serious (roast_level = 0).", "roast_level": 0}
