"""Password and JWT primitives used by every authentication entry point."""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone

from jose import JWTError, jwt

from app.config import settings
from app.core.exceptions import AuthError, TokenExpiredError
from app.core.sanitizer import mask_secrets

ALGORITHM = "HS256"
ROLE_CLAIM = "http://schemas.microsoft.com/ws/2008/06/identity/claims/role"
NAME_CLAIM = "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/name"
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**15, 8, 1


def hash_password(password: str) -> str:
    """Memory-hard scrypt password hash with a unique salt."""
    salt = os.urandom(16)
    derived = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P,
                             maxmem=64 * 1024 * 1024)
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${derived.hex()}"


def verify_password(password: str, stored: str) -> bool:
    """Constant-time verification, including the old PBKDF2 hashes."""
    try:
        if stored.startswith("scrypt$"):
            _, n, r, p, salt_hex, derived_hex = stored.split("$")
            expected = bytes.fromhex(derived_hex)
            actual = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt_hex),
                                    n=int(n), r=int(r), p=int(p), dklen=len(expected), maxmem=64 * 1024 * 1024)
            return hmac.compare_digest(actual, expected)
        salt_hex, derived_hex = stored.split("$")
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), 200_000)
        return hmac.compare_digest(actual.hex(), derived_hex)
    except (ValueError, TypeError):
        return False


def password_needs_rehash(stored: str) -> bool:
    return not stored.startswith("scrypt$")


def hash_refresh_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _encode(payload: dict, expires_in: timedelta) -> str:
    now = datetime.now(timezone.utc)
    payload.update({"iat": now, "nbf": now, "exp": now + expires_in,
                    "iss": settings.JWTISSUER, "aud": settings.AUDIENCE})
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=ALGORITHM)


def create_access_token(*, user_id: int, email: str, role: str | int = "user") -> str:
    return _encode({"sub": str(user_id), "UserId": str(user_id), "email": email,
                    "role": role, ROLE_CLAIM: role, NAME_CLAIM: email, "typ": "access"},
                   timedelta(seconds=settings.ACCESS_TOKEN_TTL_SECONDS))


def create_refresh_token(*, user_id: int) -> tuple[str, str, datetime]:
    jti = secrets.token_urlsafe(32)
    expires_at = datetime.now(timezone.utc) + timedelta(seconds=settings.REFRESH_TOKEN_TTL_SECONDS)
    token = _encode({"sub": str(user_id), "UserId": str(user_id), "jti": jti, "typ": "refresh"},
                    timedelta(seconds=settings.REFRESH_TOKEN_TTL_SECONDS))
    return token, jti, expires_at


def decode_token(token: str, *, expected_type: str | None = None) -> dict:
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[ALGORITHM],
                             issuer=settings.JWTISSUER, audience=settings.AUDIENCE)
    except jwt.ExpiredSignatureError as exc:
        raise TokenExpiredError("Token has expired") from exc
    except JWTError as exc:
        raise AuthError("Invalid token") from exc
    if expected_type and payload.get("typ") != expected_type:
        raise AuthError("Invalid token type")
    return payload
