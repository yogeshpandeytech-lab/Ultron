import logging

from fastapi import Depends, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

from app.core.exceptions import ForbiddenError, TokenExpiredError, UnauthorizedError
from app.core.security import NAME_CLAIM, ROLE_CLAIM, decode_token

logger = logging.getLogger(__name__)

ROLE_MAP = {
    "2": "user",
    "4": "admin",
    2: "user",
    4: "admin",
    "user": "user",
    "admin": "admin",
}
security = HTTPBearer(auto_error=False)


def _decode_token(token: str) -> dict:
    # Legacy .NET access tokens have no `typ` claim; accept those while never
    # allowing a refresh token to be presented as an access token.
    payload = decode_token(token)
    if payload.get("typ") not in (None, "access"):
        raise UnauthorizedError("Invalid token type")
    return payload


def _bearer_token(authorization_header: str | None) -> str | None:
    if not authorization_header:
        return None
    scheme, _, token = authorization_header.partition(" ")
    return token.strip() if scheme.lower() == "bearer" and token.strip() else None


def get_user_id_from_bearer(request: Request) -> str | None:
    token = _bearer_token(request.headers.get("Authorization"))
    if token is None:
        return None
    try:
        return str(_decode_token(token).get("UserId"))
    except TokenExpiredError:
        raise
    except UnauthorizedError:
        return None


def get_current_user(credentials: HTTPAuthorizationCredentials | None = Depends(security)) -> dict:
    if credentials is None:
        raise UnauthorizedError("Not authenticated")
    try:
        payload = _decode_token(credentials.credentials)
    except TokenExpiredError:
        raise
    except UnauthorizedError:
        raise UnauthorizedError("Invalid token")

    role_raw = payload.get(ROLE_CLAIM, payload.get("role"))
    role = ROLE_MAP.get(role_raw, role_raw)
    user_id = payload.get("UserId")
    if role not in {"user", "admin"} or user_id is None:
        raise UnauthorizedError("Token claims are invalid")
    return {"user_id": str(user_id), "name": payload.get(NAME_CLAIM), "role": role}


def require_role(*allowed_roles: str):
    def checker(user: dict = Depends(get_current_user)) -> dict:
        if user["role"] not in allowed_roles:
            raise ForbiddenError("Insufficient permissions for this action")
        return user
    return checker
