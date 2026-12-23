"""MCP Remote OAuth 2.0 + PKCE + Dynamic Client Registration (RFC 9728 / RFC 8414 / RFC 7591)."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import secrets
import time
from typing import Any
from urllib.parse import urlencode, urlparse

import httpx

logger = logging.getLogger(__name__)

_STATE_TTL_SECONDS = 600.0
_PENDING_OAUTH: dict[str, dict[str, Any]] = {}

_KNOWN_TOKEN_HELP: dict[str, tuple[str, str]] = {
    "github": (
        "https://github.com/settings/tokens?type=beta",
        "Generate a fine-grained GitHub Personal Access Token and paste it below.",
    ),
    "brave": (
        "https://api-dashboard.search.brave.com/app/keys",
        "Create a Brave Search API key (BRAVE_API_KEY) and paste it below.",
    ),
    "linear": (
        "https://linear.app/settings/api",
        "Create a Linear Personal API key and paste it below.",
    ),
    "slack": (
        "https://api.slack.com/apps",
        "Create a Slack App Bot Token (xoxb-...) and paste it below.",
    ),
    "notion": (
        "https://www.notion.so/profile/integrations",
        "Authorize via Notion OAuth or paste an internal integration secret.",
    ),
    "openai": (
        "https://platform.openai.com/api-keys",
        "Paste your API Bearer token below.",
    ),
}


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def make_pkce_pair() -> tuple[str, str]:
    verifier = _b64url(secrets.token_bytes(32))
    challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
    return verifier, challenge


def _purge_expired_states() -> None:
    now = time.time()
    stale = [k for k, v in _PENDING_OAUTH.items() if now - v.get("created_at", 0) > _STATE_TTL_SECONDS]
    for k in stale:
        _PENDING_OAUTH.pop(k, None)


def _token_help_for(server_id: str, url: str | None) -> tuple[str, str]:
    key = f"{server_id} {url or ''}".lower()
    for needle, pair in _KNOWN_TOKEN_HELP.items():
        if needle in key:
            return pair
    if url:
        parsed = urlparse(url)
        return f"{parsed.scheme}://{parsed.netloc}", "Paste an Authorization Bearer token for this remote MCP server."
    return "", "Provide the required API key or Bearer token for this server."


async def discover_and_start_oauth(
    *,
    server_id: str,
    server_name: str,
    url: str,
    redirect_uri: str,
) -> dict[str, Any]:
    """
    Perform RFC 9728 + RFC 8414 discovery + Dynamic Client Registration (RFC 7591)
    to generate a 1-click PKCE authorization URL (like Google Sign-In).
    Falls back cleanly to bearer_token guidance when DCR/OAuth is unavailable.
    """
    _purge_expired_states()
    parsed = urlparse(url)
    origin = f"{parsed.scheme}://{parsed.netloc}"

    resource_meta_url: str | None = None
    suggested_scope: str | None = None

    async with httpx.AsyncClient(timeout=8.0, follow_redirects=True) as client:
        # 1. Probe MCP endpoint to extract WWW-Authenticate metadata if present
        try:
            probe = await client.post(
                url,
                json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream"},
            )
            www_auth = probe.headers.get("www-authenticate") or ""
            rm_match = re.search(r'resource_metadata="([^"]+)"', www_auth)
            if rm_match:
                resource_meta_url = rm_match.group(1)
            sc_match = re.search(r'scope="([^"]+)"', www_auth)
            if sc_match:
                suggested_scope = sc_match.group(1)
        except Exception as exc:
            logger.debug("OAuth probe for %s skipped: %s", server_id, exc)

        # 2. Resolve Protected Resource Metadata (RFC 9728) -> Authorization Server issuer
        auth_bases: list[str] = []
        pr_candidates = [u for u in [resource_meta_url, f"{origin}/.well-known/oauth-protected-resource"] if u]
        for pr_url in pr_candidates:
            try:
                r = await client.get(pr_url)
                if r.status_code == 200:
                    data = r.json()
                    for srv in data.get("authorization_servers") or []:
                        if isinstance(srv, str) and srv.startswith(("http://", "https://")):
                            auth_bases.append(srv.rstrip("/"))
                    if not suggested_scope and isinstance(data.get("scopes_supported"), list):
                        suggested_scope = " ".join(str(s) for s in data["scopes_supported"][:4])
                    if auth_bases:
                        break
            except Exception:
                continue

        if origin not in auth_bases:
            auth_bases.append(origin)

        # 3. Fetch Authorization Server Metadata (RFC 8414)
        as_meta: dict[str, Any] | None = None
        for base in auth_bases:
            for meta_url in (
                f"{base}/.well-known/oauth-authorization-server",
                f"{base}/.well-known/openid-configuration",
            ):
                try:
                    r = await client.get(meta_url)
                    if r.status_code == 200:
                        cand = r.json()
                        if cand.get("authorization_endpoint") and cand.get("token_endpoint"):
                            as_meta = cand
                            break
                except Exception:
                    continue
            if as_meta:
                break

        if not as_meta:
            help_url, hint = _token_help_for(server_id, url)
            return {
                "server_id": server_id,
                "server_name": server_name,
                "supported": False,
                "auth_mode": "bearer_token",
                "auth_help_url": help_url,
                "hint": hint,
            }

        auth_endpoint = str(as_meta["authorization_endpoint"])
        token_endpoint = str(as_meta["token_endpoint"])
        reg_endpoint = str(as_meta.get("registration_endpoint") or "").strip()

        if not reg_endpoint:
            help_url, hint = _token_help_for(server_id, url)
            return {
                "server_id": server_id,
                "server_name": server_name,
                "supported": False,
                "auth_mode": "bearer_token",
                "auth_help_url": help_url,
                "hint": hint,
            }

        # 4. Dynamic Client Registration (RFC 7591)
        try:
            reg_resp = await client.post(
                reg_endpoint,
                json={
                    "client_name": "ULTRON Desktop Assistant",
                    "redirect_uris": [redirect_uri],
                    "grant_types": ["authorization_code", "refresh_token"],
                    "response_types": ["code"],
                    "token_endpoint_auth_method": "none",
                },
            )
            reg_resp.raise_for_status()
            reg_data = reg_resp.json()
            client_id = str(reg_data.get("client_id") or "").strip()
            client_secret = str(reg_data.get("client_secret") or "").strip() or None
            if not client_id:
                raise ValueError("Missing client_id from registration endpoint")
        except Exception as exc:
            logger.warning("Dynamic client registration failed for %s: %s", server_id, exc)
            help_url, hint = _token_help_for(server_id, url)
            return {
                "server_id": server_id,
                "server_name": server_name,
                "supported": False,
                "auth_mode": "bearer_token",
                "auth_help_url": help_url,
                "hint": hint,
            }

    verifier, challenge = make_pkce_pair()
    state = secrets.token_urlsafe(24)
    _PENDING_OAUTH[state] = {
        "server_id": server_id,
        "server_name": server_name,
        "token_endpoint": token_endpoint,
        "client_id": client_id,
        "client_secret": client_secret,
        "code_verifier": verifier,
        "redirect_uri": redirect_uri,
        "created_at": time.time(),
    }

    query_params: dict[str, str] = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    if suggested_scope:
        query_params["scope"] = suggested_scope

    sep = "&" if "?" in auth_endpoint else "?"
    auth_url = f"{auth_endpoint}{sep}{urlencode(query_params)}"
    return {
        "server_id": server_id,
        "server_name": server_name,
        "supported": True,
        "auth_mode": "oauth",
        "auth_url": auth_url,
        "state": state,
    }


async def complete_oauth_callback(*, code: str, state: str) -> dict[str, Any]:
    """Exchange OAuth authorization code + PKCE verifier for an access token."""
    _purge_expired_states()
    pending = _PENDING_OAUTH.pop(state, None)
    if not pending:
        raise ValueError("Invalid or expired OAuth state. Please click Authorize again in ULTRON.")

    form_data: dict[str, str] = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": pending["redirect_uri"],
        "client_id": pending["client_id"],
        "code_verifier": pending["code_verifier"],
    }
    if pending.get("client_secret"):
        form_data["client_secret"] = pending["client_secret"]

    async with httpx.AsyncClient(timeout=12.0) as client:
        tok_resp = await client.post(
            pending["token_endpoint"],
            data=form_data,
            headers={"Accept": "application/json"},
        )
        tok_resp.raise_for_status()
        tok_json = tok_resp.json()

    access_token = str(tok_json.get("access_token") or "").strip()
    if not access_token:
        raise ValueError("OAuth token endpoint did not return an access_token.")

    return {
        "server_id": pending["server_id"],
        "server_name": pending["server_name"],
        "access_token": access_token,
        "token_type": str(tok_json.get("token_type") or "Bearer"),
        # Kept so the token can be renewed without the owner signing in again (refresh_sign_in_if_due).
        "refresh_token": str(tok_json.get("refresh_token") or ""),
        "expires_in": tok_json.get("expires_in"),
        "token_endpoint": pending["token_endpoint"],
        "client_id": pending["client_id"],
        "client_secret": pending.get("client_secret") or "",
    }


# --- Renewing a sign-in --------------------------------------------------------------------------
# After sign-in the plugin's Authorization header holds "${MCP_<ID>_AUTHORIZATION}" (the token, in
# the secret store). Next to it the store keeps "MCP_<ID>_OAUTH": what is needed to renew the token.

RENEW_BEFORE_SECONDS = 300  # renew when less than 5 minutes are left


def _sign_in_record_name(server_id: str) -> str:
    from app.services.mcp_manager import _dotenv_name

    return _dotenv_name(server_id, "OAUTH", header=True)


def _expires_at(expires_in: Any) -> float:
    try:
        return time.time() + float(expires_in) if expires_in else 0.0  # 0 = the server did not say
    except (TypeError, ValueError):
        return 0.0


def remember_sign_in(server_id: str, tok: dict[str, Any]) -> None:
    """Save how to renew this sign-in. Nothing to save when the server gave no refresh token."""
    if not tok.get("refresh_token"):
        return
    from app.services.mcp_manager import _write_plugin_secrets

    record = {
        "refresh_token": tok["refresh_token"],
        "token_endpoint": tok["token_endpoint"],
        "client_id": tok["client_id"],
        "client_secret": tok.get("client_secret") or "",
        "expires_at": _expires_at(tok.get("expires_in")),
    }
    _write_plugin_secrets({_sign_in_record_name(server_id): json.dumps(record)})


async def refresh_sign_in_if_due(cfg: Any, *, force: bool = False) -> bool:
    """Renew the plugin's token when it runs out within RENEW_BEFORE_SECONDS (or when forced).

    Returns True when a new token was saved. A server that gave no expiry time is renewed only on force."""
    import os

    from app.services.mcp_manager import _ENV_REF, _write_plugin_secrets

    raw = os.environ.get(_sign_in_record_name(cfg.id), "")
    if not raw:
        return False
    record = json.loads(raw)
    expires_at = float(record.get("expires_at") or 0)
    if not force and (not expires_at or expires_at - time.time() > RENEW_BEFORE_SECONDS):
        return False
    ref = _ENV_REF.match(str((cfg.headers or {}).get("Authorization") or "").strip())
    if not ref:
        return False
    form = {"grant_type": "refresh_token", "refresh_token": record["refresh_token"], "client_id": record["client_id"]}
    if record.get("client_secret"):
        form["client_secret"] = record["client_secret"]
    async with httpx.AsyncClient(timeout=12.0) as client:
        resp = await client.post(record["token_endpoint"], data=form, headers={"Accept": "application/json"})
        resp.raise_for_status()
        tok_json = resp.json()
    access_token = str(tok_json.get("access_token") or "").strip()
    if not access_token:
        raise ValueError("The token endpoint gave no access_token on renewal.")
    record["refresh_token"] = str(tok_json.get("refresh_token") or record["refresh_token"])  # some servers rotate it
    record["expires_at"] = _expires_at(tok_json.get("expires_in"))
    _write_plugin_secrets({ref.group(1): f"Bearer {access_token}", _sign_in_record_name(cfg.id): json.dumps(record)})
    logger.info("Renewed the sign-in token for plugin %s", cfg.id)
    return True
