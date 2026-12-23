"""The owner's Google account: one sign-in for Gmail, Calendar, Drive, Docs, Sheets, Contacts and Tasks.

How it works:
1. The owner makes an OAuth client of type "Desktop app" in Google Cloud Console and gives ULTRON
   its client id and secret (Settings > Google account). `save_client()` keeps them.
2. `start_sign_in()` gives the Google sign-in address (PKCE). Google sends the owner back to
   /api/v1/google/callback on this laptop; `finish_sign_in()` swaps the code for tokens.
3. `access_token()` gives a working token to the tools in google_tools.py and renews it with the
   refresh token when it is about to run out.

Everything is kept in the encrypted secret store (secret_store.py), never in plain files:
GOOGLE_OAUTH_CLIENT_ID, GOOGLE_OAUTH_CLIENT_SECRET, GOOGLE_ACCOUNT (the tokens + email, as JSON).
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import time
from typing import Any
from urllib.parse import urlencode

import httpx

from app.services.mcp_oauth import make_pkce_pair

logger = logging.getLogger(__name__)

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"

# What ULTRON may do. Reading is free; sending mail and changing calendar/tasks need the owner's
# approval in the task loop (see the risk of each tool in nexus/application/registry.py).
SCOPES = [
    "openid",
    "email",
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.compose",  # drafts
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/drive.readonly",  # Drive search, and Docs read as text
    "https://www.googleapis.com/auth/spreadsheets.readonly",
    "https://www.googleapis.com/auth/contacts.readonly",
    "https://www.googleapis.com/auth/tasks",
]

CLIENT_ID_NAME = "GOOGLE_OAUTH_CLIENT_ID"
CLIENT_SECRET_NAME = "GOOGLE_OAUTH_CLIENT_SECRET"
ACCOUNT_NAME = "GOOGLE_ACCOUNT"
EXTRA_SCOPES_NAME = "GOOGLE_EXTRA_SCOPES"  # permissions other Google services asked for (google_any_api)
RENEW_BEFORE_SECONDS = 300
SIGN_IN_WAIT_SECONDS = 15 * 60

_pending: dict[str, dict[str, Any]] = {}  # state -> {verifier, redirect_uri, created_at}


class GoogleNotConnected(RuntimeError):
    """ULTRON has no Google sign-in (or Google refused the saved one)."""


def _store(values: dict[str, str], remove: list[str] | None = None) -> None:
    from app.services import secret_store

    if secret_store.available():
        secret_store.save(values, remove=remove)
        return
    from app.services.mcp_manager import _write_plugin_secrets  # off Windows: .env

    _write_plugin_secrets(values)
    for name in remove or []:
        os.environ.pop(name, None)


def _account() -> dict[str, Any]:
    raw = os.environ.get(ACCOUNT_NAME, "")
    return json.loads(raw) if raw else {}


def save_client(client_id: str = "", client_secret: str = "", client_json: str = "") -> None:
    """Keep the OAuth client. `client_json` is the file Google lets you download for the client."""
    if client_json.strip():
        data = json.loads(client_json)
        data = data.get("installed") or data.get("web") or data
        client_id, client_secret = data.get("client_id", ""), data.get("client_secret", "")
    client_id, client_secret = client_id.strip(), client_secret.strip()
    if not client_id.endswith(".apps.googleusercontent.com"):
        raise ValueError("This is not a Google OAuth client id (it ends with .apps.googleusercontent.com).")
    if not client_secret:
        raise ValueError("The client secret is missing.")
    _store({CLIENT_ID_NAME: client_id, CLIENT_SECRET_NAME: client_secret})


def _extra_scopes() -> list[str]:
    raw = os.environ.get(EXTRA_SCOPES_NAME, "")
    return json.loads(raw) if raw else []


def wanted_scopes() -> list[str]:
    return SCOPES + [s for s in _extra_scopes() if s not in SCOPES]


def ask_for_scopes(scopes: list[str]) -> None:
    """Remember permissions a Google service needs; the next Connect Google asks the owner for them."""
    extra = _extra_scopes()
    new = [s for s in scopes if s and s not in extra and s not in SCOPES]
    if new:
        _store({EXTRA_SCOPES_NAME: json.dumps(extra + new)})
        logger.info("A Google service needs %d more permission(s); the owner approves them with Connect Google", len(new))


def status() -> dict[str, Any]:
    """What the app shows. Never contains a token or the client secret."""
    account = _account()
    granted = set(account.get("scopes", []))
    return {
        # Asked for by a Google service but not approved yet: the app shows Connect Google again.
        "missing_scopes": [s for s in _extra_scopes() if s not in granted] if account else [],
        "client_saved": bool(os.environ.get(CLIENT_ID_NAME) and os.environ.get(CLIENT_SECRET_NAME)),
        "connected": bool(account.get("refresh_token")),
        "email": account.get("email", ""),
        "scopes": account.get("scopes", []),
        "connected_at": account.get("connected_at", 0),
    }


def start_sign_in(redirect_uri: str) -> str:
    """The Google sign-in address to open in the owner's browser."""
    client_id = os.environ.get(CLIENT_ID_NAME, "")
    if not client_id:
        raise GoogleNotConnected("Save the Google OAuth client id and secret first.")
    now = time.time()
    for state in [s for s, p in _pending.items() if now - p["created_at"] > SIGN_IN_WAIT_SECONDS]:
        _pending.pop(state, None)
    verifier, challenge = make_pkce_pair()
    state = secrets.token_urlsafe(24)
    _pending[state] = {"verifier": verifier, "redirect_uri": redirect_uri, "created_at": now}
    query = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(wanted_scopes()),
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "access_type": "offline",  # gives a refresh token
        "prompt": "consent",  # a refresh token every time, also on a second sign-in
        "include_granted_scopes": "true",
    }
    return f"{AUTH_URL}?{urlencode(query)}"


async def finish_sign_in(code: str, state: str) -> dict[str, Any]:
    pending = _pending.pop(state, None)
    if not pending:
        raise ValueError("This sign-in has expired. Click Connect Google again in ULTRON.")
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(TOKEN_URL, data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": pending["redirect_uri"],
            "client_id": os.environ.get(CLIENT_ID_NAME, ""),
            "client_secret": os.environ.get(CLIENT_SECRET_NAME, ""),
            "code_verifier": pending["verifier"],
        })
        resp.raise_for_status()
        tok = resp.json()
        info = await client.get(USERINFO_URL, headers={"Authorization": f"Bearer {tok['access_token']}"})
        email = info.json().get("email", "") if info.status_code == 200 else ""
    if not tok.get("refresh_token"):
        raise ValueError("Google gave no refresh token. Remove ULTRON at myaccount.google.com/permissions and connect again.")
    account = {
        "access_token": tok["access_token"],
        "refresh_token": tok["refresh_token"],
        "expires_at": time.time() + float(tok.get("expires_in") or 3600),
        "scopes": str(tok.get("scope") or "").split(),
        "email": email,
        "connected_at": int(time.time()),
    }
    _store({ACCOUNT_NAME: json.dumps(account)})
    logger.info("Google account connected (%d permissions)", len(account["scopes"]))
    return status()


async def access_token() -> str:
    """A working access token; renewed first when it runs out within RENEW_BEFORE_SECONDS."""
    account = _account()
    if not account.get("refresh_token"):
        raise GoogleNotConnected("Google is not connected. Connect it in ULTRON Settings > Google account.")
    if account.get("expires_at", 0) - time.time() > RENEW_BEFORE_SECONDS:
        return account["access_token"]
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(TOKEN_URL, data={
            "grant_type": "refresh_token",
            "refresh_token": account["refresh_token"],
            "client_id": os.environ.get(CLIENT_ID_NAME, ""),
            "client_secret": os.environ.get(CLIENT_SECRET_NAME, ""),
        })
    if resp.status_code in (400, 401):  # revoked, or the password changed: a new sign-in is needed
        raise GoogleNotConnected("Google refused the saved sign-in. Connect Google again in ULTRON Settings.")
    resp.raise_for_status()
    tok = resp.json()
    account["access_token"] = tok["access_token"]
    account["expires_at"] = time.time() + float(tok.get("expires_in") or 3600)
    _store({ACCOUNT_NAME: json.dumps(account)})
    return account["access_token"]


async def sign_out() -> None:
    """Forget the Google sign-in here and ask Google to cancel it. The OAuth client stays saved."""
    account = _account()
    token = account.get("refresh_token") or account.get("access_token")
    if token:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await client.post(REVOKE_URL, data={"token": token})
        except httpx.HTTPError as exc:
            logger.warning("Could not reach Google to cancel the sign-in: %s", type(exc).__name__)
    _store({}, remove=[ACCOUNT_NAME])
