"""Admin API for MCP Client & Server Manager (ULT-104)."""

from __future__ import annotations

import html
import json
import re
import shutil
import sys
from typing import Any

import httpx
from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import AdminDep
from app.services.mcp_manager import MCPManager, MCPServerConfig, get_mcp_manager
from app.services.mcp_oauth import (
    _token_help_for,
    complete_oauth_callback,
    remember_sign_in,
    discover_and_start_oauth,
)

router = APIRouter(prefix="/admin/mcp", tags=["Admin MCP"])

LOOPBACK_CLIENT_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}


def _verify_localhost(request: Request) -> None:
    """Strictly restrict MCP server management to local loopback requests."""
    client_host = request.client.host if request.client else ""
    if client_host not in LOOPBACK_CLIENT_HOSTS:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="MCP server management is strictly restricted to local loopback (localhost).",
        )


class MCPServersUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    servers: list[MCPServerConfig] = Field(default_factory=list)


class MCPToolToggleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None


class MCPImportJsonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    config_json: str = Field(..., min_length=2, max_length=65536)


class MCPAuthorizeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str | None = Field(default=None, max_length=8192)
    header_name: str = Field(default="Authorization", min_length=1, max_length=64)
    prefix: str = Field(default="Bearer ", max_length=32)
    env: dict[str, str] = Field(default_factory=dict)


def _needs_auth_challenge(status_err: str | None) -> bool:
    low = str(status_err or "").lower()
    return any(tok in low for tok in ("401", "403", "unauthorized", "authentication", "token", "api_key"))


def _oauth_callback_url(request: Request) -> str:
    base = str(request.base_url).rstrip("/")
    return f"{base}/api/v1/admin/mcp/oauth/callback"


@router.get("/servers")
async def get_mcp_servers(
    request: Request,
    _admin: AdminDep,
    manager: MCPManager = Depends(get_mcp_manager),
) -> dict[str, Any]:
    """Return configured MCP servers (secrets masked), discovered tools, and statuses."""
    _verify_localhost(request)
    return manager.get_snapshot()


@router.put("/servers")
async def put_mcp_servers(
    payload: MCPServersUpdateRequest,
    request: Request,
    _admin: AdminDep,
    manager: MCPManager = Depends(get_mcp_manager),
) -> dict[str, Any]:
    """Save MCP server configs (preserving untouched masked secrets) and reconnect enabled servers."""
    _verify_localhost(request)
    manager.save_servers(payload.servers)
    await manager.reconnect_all()
    return manager.get_snapshot()


_CURATED_MARKETPLACE: list[dict[str, Any]] = [
    {
        "id": "notion-mcp",
        "name": "Notion",
        "scope": "global",
        "source": "partner",
        "transport": "streamable_http",
        "url": "https://mcp.notion.com/mcp",
        "description": "Search, read, and update Notion pages & databases.",
    },
    {
        "id": "github-remote",
        "name": "GitHub",
        "scope": "global",
        "source": "partner",
        "transport": "streamable_http",
        "url": "https://api.githubcopilot.com/mcp/",
        "description": "Manage GitHub repos, issues, PRs, and code search (add Bearer token).",
    },
    {
        "id": "linear-mcp",
        "name": "Linear",
        "scope": "global",
        "source": "partner",
        "transport": "streamable_http",
        "url": "https://mcp.linear.app/mcp",
        "description": "Track Linear issues, projects, and team workflows.",
    },
    {
        "id": "playwright-browser",
        "name": "Playwright Browser",
        "scope": "local",
        "source": "official",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@playwright/mcp@latest"],
        "description": "Automate real browser navigation, forms, and screenshots.",
    },
    {
        "id": "fetch-web",
        "name": "Web Fetch",
        "scope": "global",
        "source": "official",
        "transport": "stdio",
        "command": "uvx" if shutil.which("uvx") else sys.executable,
        "args": ["mcp-server-fetch"] if shutil.which("uvx") else ["-m", "mcp_server_fetch"],
        "description": "Fetch and extract live webpages/APIs from the internet.",
    },
    {
        "id": "brave-search",
        "name": "Brave Search",
        "scope": "global",
        "source": "official",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-brave-search"],
        "description": "Global web search (set BRAVE_API_KEY in env).",
    },
    {
        "id": "filesystem",
        "name": "Local Filesystem",
        "scope": "local",
        "source": "official",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-filesystem", "c:\\Users\\hp\\Desktop\\ultron"],
        "description": "Read, write, and search local workspace files.",
    },
    {
        "id": "memory",
        "name": "Knowledge Graph Memory",
        "scope": "local",
        "source": "official",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-memory"],
        "description": "Persistent local entity/relation memory graph.",
    },
    {
        "id": "sequential-thinking",
        "name": "Sequential Thinking",
        "scope": "local",
        "source": "official",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-sequential-thinking"],
        "description": "Structured step-by-step reasoning tool.",
    },
]


@router.get("/marketplace")
async def search_mcp_marketplace(
    request: Request,
    _admin: AdminDep,
    q: str = Query(default="", max_length=100),
    scope: str = Query(default="all"),
    manager: MCPManager = Depends(get_mcp_manager),
) -> dict[str, Any]:
    """Search curated connectors + live official MCP Registry (registry.modelcontextprotocol.io)."""
    _verify_localhost(request)
    query = q.strip().lower()
    installed_ids = {s["id"] for s in manager.list_servers_masked()}

    items: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for entry in _CURATED_MARKETPLACE:
        item = {**entry, "installed": entry["id"] in installed_ids}
        if query and query not in item["name"].lower() and query not in item["description"].lower():
            continue
        if scope in {"local", "global"} and item["scope"] != scope:
            continue
        items.append(item)
        seen_ids.add(item["id"])

    registry_online = False
    if scope != "local":
        try:
            params: dict[str, Any] = {"limit": 24}
            if query:
                params["search"] = q.strip()
            async with httpx.AsyncClient(timeout=6.0) as client:
                resp = await client.get("https://registry.modelcontextprotocol.io/v0/servers", params=params)
                if resp.status_code == 200:
                    registry_online = True
                    data = resp.json()
                    for row in data.get("servers") or []:
                        srv = row.get("server") or {}
                        meta = (row.get("_meta") or {}).get("io.modelcontextprotocol.registry/official") or {}
                        if meta.get("isLatest") is False:
                            continue
                        raw_name = str(srv.get("name") or "").strip()
                        if not raw_name:
                            continue
                        sid = re.sub(r"[^a-zA-Z0-9_-]+", "_", raw_name.lower()).strip("_")[:64]
                        if not sid or sid in seen_ids:
                            continue
                        remotes = srv.get("remotes") or []
                        packages = srv.get("packages") or []
                        transport = None
                        url = None
                        command = None
                        args: list[str] = []
                        if remotes and isinstance(remotes[0], dict):
                            url = str(remotes[0].get("url") or "").strip() or None
                            rtype = str(remotes[0].get("type") or "").lower()
                            transport = "sse" if rtype == "sse" else "streamable_http"
                        elif packages and isinstance(packages[0], dict):
                            pkg = packages[0]
                            reg_type = str(pkg.get("registryType") or "").lower()
                            ident = str(pkg.get("identifier") or "").strip()
                            if ident and reg_type == "npm":
                                transport = "stdio"
                                command = "npx"
                                args = ["-y", ident]
                            elif ident and reg_type == "pypi":
                                transport = "stdio"
                                command = "uvx"
                                args = [ident]
                        if not transport:
                            continue
                        seen_ids.add(sid)
                        items.append({
                            "id": sid,
                            "name": str(srv.get("title") or raw_name)[:80],
                            "scope": "global" if url else "local",
                            "source": "registry.modelcontextprotocol.io",
                            "transport": transport,
                            "url": url,
                            "command": command,
                            "args": args,
                            "website_url": srv.get("websiteUrl"),
                            "description": str(srv.get("description") or "")[:220],
                            "installed": sid in installed_ids,
                        })
        except Exception:
            registry_online = False

    return {"items": items, "registry_online": registry_online}


@router.post("/marketplace/connect")
async def connect_marketplace_server(
    payload: MCPServerConfig,
    request: Request,
    _admin: AdminDep,
    manager: MCPManager = Depends(get_mcp_manager),
) -> dict[str, Any]:
    """One-click install & connect a marketplace MCP server."""
    _verify_localhost(request)
    if (
        payload.transport == "stdio"
        and payload.command == "uvx"
        and payload.args == ["mcp-server-fetch"]
        and not shutil.which("uvx")
    ):
        payload.command = sys.executable
        payload.args = ["-m", "mcp_server_fetch"]
    existing = {s["id"]: MCPServerConfig.model_validate(s) for s in manager.list_servers_masked()}
    existing[payload.id] = payload
    manager.save_servers(list(existing.values()))
    conn_status = await manager.connect_server(payload.id)
    snapshot = manager.get_snapshot()

    if conn_status is not None and not conn_status.connected:
        if payload.transport in {"streamable_http", "sse"} and payload.url and _needs_auth_challenge(conn_status.error):
            snapshot["oauth"] = await discover_and_start_oauth(
                server_id=payload.id,
                server_name=payload.name or payload.id,
                url=payload.url,
                redirect_uri=_oauth_callback_url(request),
            )
        elif payload.id == "brave-search" and not (payload.env or {}).get("BRAVE_API_KEY"):
            help_url, hint = _token_help_for(payload.id, payload.url)
            snapshot["oauth"] = {
                "server_id": payload.id,
                "server_name": payload.name or payload.id,
                "supported": False,
                "auth_mode": "env_key",
                "env_key": "BRAVE_API_KEY",
                "auth_help_url": help_url,
                "hint": hint,
            }
    return snapshot


@router.post("/servers/{server_id}/oauth/start")
async def start_mcp_server_oauth(
    server_id: str,
    request: Request,
    _admin: AdminDep,
    manager: MCPManager = Depends(get_mcp_manager),
) -> dict[str, Any]:
    """Discover OAuth 2.0 + PKCE metadata (or Bearer token fallback) for an MCP server."""
    _verify_localhost(request)
    cfg = manager._servers.get(server_id)
    if cfg is None:
        raise HTTPException(status_code=404, detail=f"Unknown MCP server: {server_id}")
    if cfg.transport in {"streamable_http", "sse"} and cfg.url:
        return await discover_and_start_oauth(
            server_id=cfg.id,
            server_name=cfg.name or cfg.id,
            url=cfg.url,
            redirect_uri=_oauth_callback_url(request),
        )
    help_url, hint = _token_help_for(cfg.id, cfg.url)
    return {
        "server_id": cfg.id,
        "server_name": cfg.name or cfg.id,
        "supported": False,
        "auth_mode": "env_key" if cfg.transport == "stdio" else "bearer_token",
        "env_key": "BRAVE_API_KEY" if "brave" in cfg.id.lower() else "API_KEY",
        "auth_help_url": help_url,
        "hint": hint,
    }


@router.get("/oauth/callback", response_class=HTMLResponse)
async def mcp_oauth_callback(
    request: Request,
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
    manager: MCPManager = Depends(get_mcp_manager),
) -> HTMLResponse:
    """Handle loopback OAuth redirect, exchange PKCE code, persist Bearer token, and connect live."""
    _verify_localhost(request)
    if error:
        safe_err = html.escape(error)
        return HTMLResponse(
            f"<html><body style='font-family:sans-serif;background:#0b1120;color:#e2e8f0;padding:32px'>"
            f"<h2>Authorization Cancelled</h2><p>{safe_err}</p>"
            f"<script>if(window.opener){{window.opener.postMessage({{type:'ultron-mcp-oauth-complete',ok:false,error:{json.dumps(error)}}},'*');}}</script>"
            f"</body></html>",
            status_code=400,
        )
    if not code or not state:
        raise HTTPException(status_code=400, detail="Missing OAuth code or state parameter.")

    try:
        tok = await complete_oauth_callback(code=code, state=state)
        server_id = tok["server_id"]
        cfg = manager._servers.get(server_id)
        if cfg is None:
            raise ValueError(f"Server '{server_id}' no longer exists.")
        updated_headers = dict(cfg.headers or {})
        updated_headers["Authorization"] = f"Bearer {tok['access_token']}"
        cfg.headers = updated_headers
        cfg.enabled = True
        manager.save_servers(list(manager._servers.values()))
        remember_sign_in(server_id, tok)  # lets ULTRON renew the token itself later
        status_res = await manager.connect_server(server_id)
        safe_name = html.escape(tok.get("server_name") or server_id)
        connected_flag = "true" if status_res.connected else "false"
        tool_cnt = status_res.tool_count or 0
        return HTMLResponse(
            f"<html><body style='font-family:sans-serif;background:#0b1120;color:#e2e8f0;padding:36px;text-align:center'>"
            f"<h2 style='color:#38bdf8'>ULTRON Connected: {safe_name}</h2>"
            f"<p>Status: {'Connected (' + str(tool_cnt) + ' live tools)' if status_res.connected else 'Saved token (retrying connection)'}.</p>"
            f"<p style='color:#94a3b8'>You can close this window now and return to ULTRON.</p>"
            f"<script>"
            f"if(window.opener){{window.opener.postMessage({{type:'ultron-mcp-oauth-complete',ok:{connected_flag},server_id:{json.dumps(server_id)}}},'*');}}"
            f"setTimeout(function(){{window.close();}},1200);"
            f"</script></body></html>"
        )
    except Exception as exc:
        safe_err = html.escape(str(exc))
        return HTMLResponse(
            f"<html><body style='font-family:sans-serif;background:#0b1120;color:#fca5a5;padding:32px'>"
            f"<h2>Authorization Failed</h2><p>{safe_err}</p></body></html>",
            status_code=400,
        )


@router.post("/servers/{server_id}/authorize")
async def authorize_mcp_server(
    server_id: str,
    payload: MCPAuthorizeRequest,
    request: Request,
    _admin: AdminDep,
    manager: MCPManager = Depends(get_mcp_manager),
) -> dict[str, Any]:
    """Save Bearer token / env key in 1 step, enable server, and connect live."""
    _verify_localhost(request)
    cfg = manager._servers.get(server_id)
    if cfg is None:
        raise HTTPException(status_code=404, detail=f"Unknown MCP server: {server_id}")

    if payload.token and payload.token.strip():
        clean_tok = payload.token.strip()
        if payload.prefix and not clean_tok.lower().startswith(payload.prefix.strip().lower()):
            clean_tok = f"{payload.prefix}{clean_tok}"
        headers = dict(cfg.headers or {})
        headers[payload.header_name] = clean_tok
        cfg.headers = headers

    if payload.env:
        env = dict(cfg.env or {})
        for k, v in payload.env.items():
            if v and v.strip():
                env[k.strip()] = v.strip()
        cfg.env = env

    cfg.enabled = True
    manager.save_servers(list(manager._servers.values()))
    await manager.connect_server(server_id)
    return manager.get_snapshot()


@router.post("/servers/{server_id}/test")
async def test_mcp_server(
    server_id: str,
    request: Request,
    _admin: AdminDep,
    manager: MCPManager = Depends(get_mcp_manager),
) -> dict[str, Any]:
    """Probe an MCP server and return { ok, server_id, latency_ms, tools, error? }."""
    _verify_localhost(request)
    try:
        return await manager.test_server(server_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/servers/{server_id}/tools/{tool_name}/toggle")
async def toggle_mcp_tool(
    server_id: str,
    tool_name: str,
    request: Request,
    _admin: AdminDep,
    payload: MCPToolToggleRequest | None = Body(default=None),
    manager: MCPManager = Depends(get_mcp_manager),
) -> dict[str, Any]:
    """Enable or disable a discovered MCP tool."""
    _verify_localhost(request)
    try:
        enabled = manager.toggle_tool(
            server_id=server_id,
            tool_name=tool_name,
            enabled=payload.enabled if payload is not None else None,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"enabled": enabled}


@router.post("/import-json")
async def import_claude_mcp_json(
    payload: MCPImportJsonRequest,
    request: Request,
    _admin: AdminDep,
    manager: MCPManager = Depends(get_mcp_manager),
) -> dict[str, Any]:
    """Import Claude-style `mcpServers` JSON (local stdio & remote HTTP/SSE) and connect enabled servers."""
    _verify_localhost(request)
    try:
        manager.import_claude_json(payload.config_json)
    except (ValueError, Exception) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await manager.reconnect_all()
    return manager.get_snapshot()
