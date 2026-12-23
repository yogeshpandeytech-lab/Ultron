"""Registration, login, refresh rotation and logout business rules."""
import hashlib
import secrets
import time
from dataclasses import dataclass

from sqlalchemy.exc import IntegrityError

from app.core.exceptions import AuthError, ConflictError
from app.core.password_policy import validate_password_strength
from app.schemas.auth import UserRole
from app.core.security import (create_access_token, create_refresh_token,
                               decode_token, hash_password, hash_refresh_token,
                               password_needs_rehash, verify_password)
from app.config import settings
from app.core.redis_client import get_redis
from app.db.tables import User
from app.repository.sql.user_repo import UserRepository


@dataclass(frozen=True)
class AuthResult:
    access_token: str
    refresh_token: str
    user: User


# In-memory fallback lockout store when Redis is unavailable.
# Maps lock_key -> (failed_attempts: int, expires_at: float)
# Prevents failing open on Redis outage while allowing valid credentials to authenticate.
_fallback_lockouts: dict[str, tuple[int, float]] = {}
# In-memory fallback reset tokens: token_hash -> (user_id, expires_at)
_fallback_reset_tokens: dict[str, tuple[int, float]] = {}
# In-memory fallback OTPs: email -> (otp_code, expires_at)
_fallback_otps: dict[str, tuple[str, float]] = {}
_fallback_clearances: dict[str, float] = {}  # email -> expiry, when Redis is down


class AuthService:
    def __init__(self, users: UserRepository) -> None:
        self._users = users

    async def register(
        self,
        *,
        email: str,
        password: str,
        name: str | None = None,
        role: UserRole = UserRole.USER,
        is_guest: bool = True,
    ) -> User:
        if await self._users.get_by_email(email):
            raise ConflictError("Email already registered")
        try:
            user = await self._users.create_user(
                email=email,
                password_hash=hash_password(password),
                name=name,
                role=int(role),
                is_guest=is_guest,
            )
        except IntegrityError as exc:
            # The database unique index is the final authority under concurrent requests.
            raise ConflictError("Email already registered") from exc
        await self._users.commit()
        return user

    async def login(self, *, email: str, password: str, client_ip: str = "127.0.0.1") -> AuthResult:
        lock_key = f"auth:lockout:{email.lower().strip()}:{client_ip}"
        redis = get_redis()
        attempts = 0
        now = time.time()
        ttl_remaining = 300

        try:
            attempts_raw = await redis.get(lock_key)
            if attempts_raw is not None:
                attempts = int(attempts_raw)
                current_ttl = await redis.ttl(lock_key)
                if current_ttl > 0:
                    ttl_remaining = current_ttl
        except Exception:
            # Redis is down: check in-memory fallback lockout
            if lock_key in _fallback_lockouts:
                cnt, exp = _fallback_lockouts[lock_key]
                if now < exp:
                    attempts = cnt
                    ttl_remaining = max(1, int(exp - now))
                else:
                    _fallback_lockouts.pop(lock_key, None)

        if attempts >= 5:
            ttl_mins = max(1, ttl_remaining // 60)
            raise AuthError(f"Account locked due to multiple failed login attempts. Try again in {ttl_mins} minutes.")

        user = await self._users.get_by_email(email)
        if user is None or not verify_password(password, user.Password):
            new_attempts = attempts + 1
            backoff_seconds = min(900, 300 * (2 ** max(0, new_attempts - 5)))
            try:
                await redis.set(lock_key, str(new_attempts), ex=backoff_seconds)
            except Exception:
                # Update in-memory fallback so we NEVER fail open even if Redis is unreachable
                _fallback_lockouts[lock_key] = (new_attempts, now + backoff_seconds)
            if new_attempts >= 5:
                raise AuthError("Account locked due to multiple failed login attempts. Try again in 5 minutes.")
            raise AuthError("Invalid email or password")

        if user.is_guest:
            raise AuthError("Your account is pending admin approval. Please ask an admin to approve your account.")

        # On successful login, clear lockout key for this username+IP
        try:
            await redis.delete(lock_key)
        except Exception:
            pass
        _fallback_lockouts.pop(lock_key, None)

        if password_needs_rehash(user.Password):
            await self._users.update_password_hash(user, hash_password(password))
        return await self._issue_tokens(user)

    async def create_password_reset_token(self, *, email: str) -> str | None:
        user = await self._users.get_by_email(email)
        if user is None:
            return None
        token = secrets.token_urlsafe(48)
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        expires_at = time.time() + settings.PASSWORD_RESET_TTL_SECONDS
        try:
            await get_redis().set(
                f"auth:password-reset:{token_hash}",
                str(user.id),
                ex=settings.PASSWORD_RESET_TTL_SECONDS,
            )
        except Exception:
            _fallback_reset_tokens[token_hash] = (user.id, expires_at)
        return token

    async def reset_password(self, *, token: str, password: str) -> None:
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        key = f"auth:password-reset:{token_hash}"
        user_id: int | str | None = None
        now = time.time()
        try:
            redis = get_redis()
            user_id = await redis.get(key)
            if user_id is not None:
                await redis.delete(key)
        except Exception:
            user_id = None

        if user_id is None:
            if token_hash in _fallback_reset_tokens:
                uid, exp = _fallback_reset_tokens.pop(token_hash)
                if now <= exp:
                    user_id = uid

        if user_id is None:
            raise AuthError("Invalid or expired password reset link")
        user = await self._users.get_by_id(int(user_id))
        if user is None:
            raise AuthError("Invalid or expired password reset link")

        validate_password_strength(password)
        await self._users.update_password_hash(user, hash_password(password))
        await self._users.revoke_all_refresh_tokens_for_user(user.id)
        await self._users.commit()

    async def change_password_by_old_password(
        self, *, email: str, old_password: str, new_password: str
    ) -> User:
        user = await self._users.get_by_email(email)
        if user is None or not verify_password(old_password, user.Password):
            raise AuthError("Current password is incorrect")
        validate_password_strength(new_password)
        if old_password == new_password:
            raise AuthError("New password cannot be the same as your current password")
        await self._users.update_password_hash(user, hash_password(new_password))
        await self._users.revoke_all_refresh_tokens_for_user(user.id)
        await self._users.commit()
        return user

    async def create_email_otp(self, *, email: str, ttl_seconds: int = 600) -> str:
        user = await self._users.get_by_email(email)
        if user is None:
            raise AuthError("No account found with this email address")
        otp = f"{secrets.randbelow(900000) + 100000}"
        redis = get_redis()
        key = f"auth:otp:{email.lower().strip()}"
        try:
            await redis.set(key, otp, ex=ttl_seconds)
        except Exception:
            _fallback_otps[email.lower().strip()] = (otp, time.time() + ttl_seconds)
        return otp

    async def verify_email_otp(self, *, email: str, otp: str) -> bool:
        norm_email = email.lower().strip()
        key = f"auth:otp:{norm_email}"
        redis = get_redis()
        try:
            stored_otp = await redis.get(key)
            if stored_otp and stored_otp == otp.strip():
                await redis.delete(key)
                await self._grant_otp_clearance(norm_email)
                return True
        except Exception:
            pass
        if norm_email in _fallback_otps:
            code, exp = _fallback_otps[norm_email]
            if time.time() <= exp and code == otp.strip():
                _fallback_otps.pop(norm_email, None)
                await self._grant_otp_clearance(norm_email)
                return True
        return False

    # A correct OTP allows ONE password change for that email within 10 minutes. Without this, /UpdatePassword
    # changed anyone's password from just an email address.
    _OTP_CLEARANCE_SECONDS = 600

    async def _grant_otp_clearance(self, norm_email: str) -> None:
        try:
            await get_redis().set(f"auth:otp_ok:{norm_email}", "1", ex=self._OTP_CLEARANCE_SECONDS)
        except Exception:
            _fallback_clearances[norm_email] = time.time() + self._OTP_CLEARANCE_SECONDS

    async def _take_otp_clearance(self, norm_email: str) -> bool:
        try:
            if await get_redis().delete(f"auth:otp_ok:{norm_email}"):
                return True
        except Exception:
            pass
        expires = _fallback_clearances.pop(norm_email, 0)
        return time.time() <= expires

    async def update_password_direct(self, *, email: str, new_password: str) -> User:
        if not await self._take_otp_clearance(email.lower().strip()):
            raise AuthError("Verify the OTP sent to this email first")
        user = await self._users.get_by_email(email)
        if user is None:
            raise AuthError("User not found")
        validate_password_strength(new_password)
        await self._users.update_password_hash(user, hash_password(new_password))
        await self._users.revoke_all_refresh_tokens_for_user(user.id)
        await self._users.commit()
        return user

    async def refresh(self, refresh_token: str) -> AuthResult:
        payload = decode_token(refresh_token, expected_type="refresh")
        try:
            user_id, jti = int(payload["sub"]), payload["jti"]
        except (KeyError, TypeError, ValueError) as exc:
            raise AuthError("Invalid refresh token") from exc
        record = await self._users.consume_refresh_token(jti=jti, token_hash=hash_refresh_token(refresh_token))
        if record is None or record.user_id != user_id:
            raise AuthError("Invalid or revoked refresh token")
        user = await self._users.get_by_id(user_id)
        if user is None:
            raise AuthError("Invalid refresh token")
        return await self._issue_tokens(user)

    async def logout(self, refresh_token: str) -> None:
        payload = decode_token(refresh_token, expected_type="refresh")
        try:
            await self._users.revoke_refresh_token(jti=payload["jti"], user_id=int(payload["sub"]))
        except (KeyError, TypeError, ValueError) as exc:
            raise AuthError("Invalid refresh token") from exc

    async def _issue_tokens(self, user: User) -> AuthResult:
        refresh_token, jti, expires_at = create_refresh_token(user_id=user.id)
        await self._users.save_refresh_token(jti=jti, user_id=user.id,
                                             token_hash=hash_refresh_token(refresh_token), expires_at=expires_at)
        await self._users.commit()
        return AuthResult(access_token=create_access_token(user_id=user.id, email=user.email, role=user.role),
                          refresh_token=refresh_token, user=user)
