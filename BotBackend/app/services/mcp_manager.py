"""MCP Client & Server Manager for dynamic external tool discovery & execution (ULT-104)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Callable, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field

logger = logging.getLogger(__name__)

_SECRET_KEY_PATTERN = re.compile(
    r"(key|token|secret|pass|auth|bearer|cred|pwd|cookie|private|signature)",
    re.IGNORECASE,
)
_READ_ONLY_TOOL_PREFIXES = (
    "get_",
    "list_",
    "search_",
    "read_",
    "fetch_",
    "find_",
    "query_",
    "describe_",
    "check_",
    "inspect_",
    "view_",
    "show_",
)
_MUTATING_KEYWORDS = (
    "write",
    "create",
    "update",
    "edit",
    "delete",
    "remove",
    "exec",
    "run",
    "execute",
    "post",
    "put",
    "patch",
    "send",
    "drop",
    "set_",
    "modify",
    "kill",
)
_SAFE_IDENT_RE = re.compile(r"[^a-zA-Z0-9_-]+")


def _default_storage_path() -> Path:
    base_dir = Path(__file__).resolve().parent.parent.parent
    data_dir = base_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir / "mcp_servers.json"


def _is_secret_key(key: str) -> bool:
    return bool(_SECRET_KEY_PATTERN.search(key or ""))


# A plugin's secret is kept in .env; its config only holds a reference such as "${BRAVE_API_KEY}".
_ENV_REF = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)\}$")


def resolve_env_ref(value: Any) -> str:
    """Turn "${NAME}" into the current value of NAME from the environment; other values pass through."""
    text = str(value)
    match = _ENV_REF.match(text.strip())
    return os.environ.get(match.group(1), "") if match else text


def _dotenv_name(server_id: str, key: str, *, header: bool = False) -> str:
    if not header and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
        return key.upper()
    slug = re.sub(r"[^A-Za-z0-9]+", "_", f"MCP_{server_id}_{key}").strip("_").upper()
    return slug[:100]


def _write_plugin_secrets(values: dict[str, str]) -> None:
    """Store plugin keys/tokens: encrypted (Windows DPAPI, app/services/secret_store.py), else in .env."""
    from app.services import secret_store

    if secret_store.available():
        secret_store.save(values)
        return
    from app.services.env_manager import get_env_manager

    get_env_manager().update_env(custom_vars=values, reload_models=False)


def _referenced_names(servers: list["MCPServerConfig"]) -> set[str]:
    """The "${NAME}" references in the plugin configs."""
    return {
        m.group(1)
        for cfg in servers
        for mapping in (cfg.env, cfg.headers)
        for v in (mapping or {}).values()
        if (m := _ENV_REF.match(str(v).strip()))
    }


def _load_dotenv_secrets(servers: list["MCPServerConfig"]) -> dict[str, str]:
    """Plugin secrets still written in .env. Nothing else copies .env into os.environ (the settings
    class reads it for its own fields only), so without this "${NAME}" resolved to "" after a restart."""
    from app.services.env_manager import _parse_env_file, get_env_manager

    dotenv = _parse_env_file(get_env_manager().env_path)
    found = {n: dotenv[n] for n in _referenced_names(servers) if dotenv.get(n)}
    for name, value in found.items():
        os.environ.setdefault(name, value)
    return found


def _move_dotenv_secrets_to_store(servers: list["MCPServerConfig"]) -> None:
    """One-time move: plugin secrets that older versions wrote as plain text into .env go to the
    encrypted store, then leave .env (and .env.bak). Only names the plugin configs refer to move."""
    from app.services import secret_store

    in_dotenv = _load_dotenv_secrets(servers)
    if not secret_store.available():
        return  # off Windows .env stays the store
    stored = secret_store.read_all()
    to_move = {n: v for n, v in in_dotenv.items() if n.startswith("MCP_")}
    to_move.update({n: stored[n] for n in to_move if n in stored})  # the store wins: it is the newer copy
    if not to_move:
        return
    secret_store.save(to_move)
    if secret_store.read_all().keys() >= to_move.keys():  # only drop from .env once the copy reads back
        from app.services.env_manager import get_env_manager

        manager = get_env_manager()
        manager.update_env(delete_keys=sorted(to_move), reload_models=False)
        _drop_lines_from(manager.backup_path, set(to_move))  # .env.bak is the old .env: same lines
        os.environ.update(to_move)  # deleting a .env key also drops it from os.environ; the store has it now
        logger.info("Moved %d plugin secret(s) from .env to the encrypted store", len(to_move))


def _drop_lines_from(path: Path, names: set[str]) -> None:
    if not path.exists():
        return
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    kept = [line for line in lines if line.split("=", 1)[0].strip() not in names]
    if len(kept) != len(lines):
        path.write_text("".join(kept), encoding="utf-8")


def mask_secret_value(value: str) -> str:
    """Mask a secret string as '****last4' (never exposing full secret)."""
    if not value:
        return ""
    if len(value) <= 4:
        return "****"
    return f"****{value[-4:]}"


def _is_masked_value(value: str) -> bool:
    return isinstance(value, str) and value.startswith("****")


def _sanitize_ident(raw: str) -> str:
    cleaned = _SAFE_IDENT_RE.sub("_", (raw or "").strip()).strip("_")
    return cleaned or "unnamed"


def make_wire_name(server_id: str, tool_name: str, used_names: set[str] | None = None) -> str:
    """
    Build a sanitized wire_name `mcp__<server_id>__<tool_name>` with max 64 chars
    and deterministic collision suffixing if needed.
    """
    s_id = _sanitize_ident(server_id)
    t_name = _sanitize_ident(tool_name)
    base = f"mcp__{s_id}__{t_name}"
    if len(base) > 64:
        digest = hashlib.sha1(base.encode("utf-8")).hexdigest()[:6]
        base = f"{base[:57]}_{digest}"

    if used_names is None or base not in used_names:
        return base

    idx = 2
    while True:
        suffix = f"_{idx}"
        candidate = f"{base[: 64 - len(suffix)]}{suffix}"
        if candidate not in used_names:
            return candidate
        idx += 1


def classify_mcp_tool_risk(
    tool_name: str,
    annotations: dict[str, Any] | None = None,
    risk_override: str | None = None,
) -> tuple[str, bool]:
    """
    Map an MCP tool to (risk_tier, requires_confirmation).
    - read-only / get_* / list_* / search_* / read_* -> ("low", False)
    - mutating/write/delete/exec tools -> ("high", True), or ("medium", True) if risk_override == "medium"
    """
    ann = annotations or {}
    lower_name = (tool_name or "").strip().lower()

    is_read_only = bool(ann.get("readOnlyHint")) or (
        lower_name.startswith(_READ_ONLY_TOOL_PREFIXES)
        and not any(kw in lower_name for kw in _MUTATING_KEYWORDS)
    )

    if is_read_only:
        if risk_override == "high":
            return "high", True
        if risk_override == "medium":
            return "medium", True
        return "low", False

    # Mutating / unknown tool
    if risk_override == "low":
        return "low", False
    if risk_override == "medium":
        return "medium", True
    return "high", True


class MCPServerConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = Field(..., min_length=1, max_length=64)
    name: str = Field(default="", max_length=120)
    transport: Literal["stdio", "sse", "streamable_http"] = "stdio"
    enabled: bool = True
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    url: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    risk_override: Literal["low", "medium", "high"] | None = None
    disabled_tools: list[str] = Field(default_factory=list)
    timeout_seconds: float = Field(default=20.0, gt=0.0, le=120.0)


class MCPToolInfo(BaseModel):
    server_id: str
    name: str
    wire_name: str
    description: str = ""
    input_schema: dict[str, Any] = Field(default_factory=lambda: {"type": "object", "properties": {}})
    risk_tier: Literal["low", "medium", "high"] = "high"
    requires_confirmation: bool = True
    enabled: bool = True


class MCPServerStatus(BaseModel):
    server_id: str
    connected: bool = False
    error: str | None = None
    tool_count: int = 0
    latency_ms: float | None = None
    last_checked_at: float | None = None


class _MCPClientProtocolError(RuntimeError):
    pass


def _closed_reason(stderr: bytes) -> str:
    """Say what the plugin printed before it stopped, for example a missing API key."""
    from app.core.sanitizer import mask_secrets

    lines = [ln.strip() for ln in stderr.decode("utf-8", errors="replace").splitlines() if ln.strip()]
    said, _ = mask_secrets(" | ".join(lines[-3:])[:300])
    return f"The plugin stopped by itself: {said}" if said else "The plugin stopped by itself without a message"


class LightweightMCPClient:
    """
    Lightweight JSON-RPC 2.0 MCP client supporting:
    - stdio (subprocess stdin/stdout line-delimited JSON-RPC)
    - streamable_http (HTTP POST JSON-RPC with JSON or SSE response)
    - sse (HTTP SSE endpoint discovery + JSON-RPC POST)
    """

    def __init__(self, config: MCPServerConfig) -> None:
        self.config = config
        self._req_id = 0

    def _next_id(self) -> int:
        self._req_id += 1
        return self._req_id

    async def list_tools(self) -> list[dict[str, Any]]:
        if self.config.transport == "stdio":
            return await self._stdio_session(method="tools/list")
        if self.config.transport == "streamable_http":
            return await self._http_session(method="tools/list")
        if self.config.transport == "sse":
            return await self._sse_session(method="tools/list")
        raise _MCPClientProtocolError(f"Unsupported transport: {self.config.transport}")

    async def call_tool(self, tool_name: str, arguments: dict[str, Any] | None = None) -> Any:
        params = {"name": tool_name, "arguments": arguments or {}}
        if self.config.transport == "stdio":
            return await self._stdio_session(method="tools/call", params=params)
        if self.config.transport == "streamable_http":
            return await self._http_session(method="tools/call", params=params)
        if self.config.transport == "sse":
            return await self._sse_session(method="tools/call", params=params)
        raise _MCPClientProtocolError(f"Unsupported transport: {self.config.transport}")

    async def _stdio_session(self, method: str, params: dict[str, Any] | None = None) -> Any:
        if not self.config.command:
            raise _MCPClientProtocolError("stdio transport requires 'command'")

        proc_env = os.environ.copy()
        if self.config.env:
            proc_env.update({str(k): resolve_env_ref(v) for k, v in self.config.env.items()})

        resolved_cmd = shutil.which(self.config.command) or self.config.command

        try:
            proc = await asyncio.create_subprocess_exec(
                resolved_cmd,
                *self.config.args,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=proc_env,
            )
        except NotImplementedError:
            return await asyncio.to_thread(self._stdio_session_sync, resolved_cmd, proc_env, method, params)

        async def _send(payload: dict[str, Any]) -> None:
            assert proc.stdin is not None
            raw = (json.dumps(payload) + "\n").encode("utf-8")
            proc.stdin.write(raw)
            await proc.stdin.drain()

        async def _read_response(expected_id: int) -> dict[str, Any]:
            assert proc.stdout is not None
            deadline = time.monotonic() + self.config.timeout_seconds
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"MCP stdio timeout waiting for response id={expected_id}")
                line = await asyncio.wait_for(proc.stdout.readline(), timeout=remaining)
                if not line:
                    why = b""
                    if proc.stderr is not None:
                        try:
                            why = await asyncio.wait_for(proc.stderr.read(), timeout=2.0)
                        except asyncio.TimeoutError:
                            pass
                    raise _MCPClientProtocolError(_closed_reason(why))
                text = line.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                try:
                    msg = json.loads(text)
                except json.JSONDecodeError:
                    continue
                if isinstance(msg, dict) and msg.get("id") == expected_id:
                    if "error" in msg and msg["error"] is not None:
                        raise _MCPClientProtocolError(str(msg["error"]))
                    return msg

        try:
            init_id = self._next_id()
            await _send({
                "jsonrpc": "2.0",
                "id": init_id,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "ultron-nexus", "version": "1.0.0"},
                },
            })
            await _read_response(init_id)
            await _send({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})

            req_id = self._next_id()
            req_payload: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
            if params is not None:
                req_payload["params"] = params
            await _send(req_payload)
            resp = await _read_response(req_id)
            result = resp.get("result") or {}
            if method == "tools/list":
                return result.get("tools", [])
            return result
        finally:
            try:
                if proc.returncode is None:
                    proc.terminate()
                    await asyncio.wait_for(proc.wait(), timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def _stdio_session_sync(
        self,
        resolved_cmd: str,
        proc_env: dict[str, str],
        method: str,
        params: dict[str, Any] | None = None,
    ) -> Any:
        proc = subprocess.Popen(
            [resolved_cmd, *self.config.args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=proc_env,
        )

        def _send_sync(payload: dict[str, Any]) -> None:
            assert proc.stdin is not None
            proc.stdin.write((json.dumps(payload) + "\n").encode("utf-8"))
            proc.stdin.flush()

        def _read_sync(expected_id: int) -> dict[str, Any]:
            assert proc.stdout is not None
            deadline = time.monotonic() + self.config.timeout_seconds
            while True:
                if time.monotonic() > deadline:
                    raise TimeoutError(f"MCP stdio timeout waiting for response id={expected_id}")
                line = proc.stdout.readline()
                if not line:
                    why = proc.stderr.read() if proc.stderr is not None and proc.poll() is not None else b""
                    raise _MCPClientProtocolError(_closed_reason(why))
                text = line.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                try:
                    msg = json.loads(text)
                except json.JSONDecodeError:
                    continue
                if isinstance(msg, dict) and msg.get("id") == expected_id:
                    if "error" in msg and msg["error"] is not None:
                        raise _MCPClientProtocolError(str(msg["error"]))
                    return msg

        try:
            init_id = self._next_id()
            _send_sync({
                "jsonrpc": "2.0",
                "id": init_id,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "ultron-nexus", "version": "1.0.0"},
                },
            })
            _read_sync(init_id)
            _send_sync({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})

            req_id = self._next_id()
            req_payload: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
            if params is not None:
                req_payload["params"] = params
            _send_sync(req_payload)
            resp = _read_sync(req_id)
            result = resp.get("result") or {}
            if method == "tools/list":
                return result.get("tools", [])
            return result
        finally:
            try:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    @staticmethod
    def _parse_json_or_sse(resp: httpx.Response, expected_id: int) -> dict[str, Any]:
        content_type = (resp.headers.get("content-type") or "").lower()
        if "text/event-stream" in content_type:
            for line in resp.text.splitlines():
                if line.startswith("data:"):
                    raw_data = line[5:].strip()
                    if not raw_data or raw_data == "[DONE]":
                        continue
                    try:
                        msg = json.loads(raw_data)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(msg, dict) and msg.get("id") == expected_id:
                        if "error" in msg and msg["error"] is not None:
                            raise _MCPClientProtocolError(str(msg["error"]))
                        return msg
            raise _MCPClientProtocolError("No matching JSON-RPC response in SSE stream")

        data = resp.json()
        if isinstance(data, dict) and data.get("error") is not None:
            raise _MCPClientProtocolError(str(data["error"]))
        return data if isinstance(data, dict) else {}

    async def _http_session(self, method: str, params: dict[str, Any] | None = None) -> Any:
        if not self.config.url:
            raise _MCPClientProtocolError("HTTP transport requires 'url'")

        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if self.config.headers:
            headers.update({k: resolve_env_ref(v) for k, v in self.config.headers.items()})

        async with httpx.AsyncClient(timeout=self.config.timeout_seconds) as client:
            init_id = self._next_id()
            init_resp = await client.post(
                self.config.url,
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": init_id,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "ultron-nexus", "version": "1.0.0"},
                    },
                },
            )
            init_resp.raise_for_status()
            session_id = init_resp.headers.get("mcp-session-id")
            if session_id:
                headers["mcp-session-id"] = session_id

            req_id = self._next_id()
            payload: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
            if params is not None:
                payload["params"] = params
            resp = await client.post(self.config.url, headers=headers, json=payload)
            resp.raise_for_status()
            msg = self._parse_json_or_sse(resp, req_id)
            result = msg.get("result") or {}
            if method == "tools/list":
                return result.get("tools", [])
            return result

    async def _sse_session(self, method: str, params: dict[str, Any] | None = None) -> Any:
        if not self.config.url:
            raise _MCPClientProtocolError("SSE transport requires 'url'")
        # Attempt standard HTTP JSON-RPC POST fallback if SSE endpoint is also RPC-capable,
        # or discover POST endpoint from SSE stream.
        headers = {"Accept": "text/event-stream"}
        if self.config.headers:
            headers.update({k: resolve_env_ref(v) for k, v in self.config.headers.items()})

        post_url = self.config.url
        async with httpx.AsyncClient(timeout=self.config.timeout_seconds) as client:
            try:
                async with client.stream("GET", self.config.url, headers=headers) as sse_resp:
                    sse_resp.raise_for_status()
                    event_name = ""
                    async for line in sse_resp.aiter_lines():
                        if line.startswith("event:"):
                            event_name = line[6:].strip()
                        elif line.startswith("data:"):
                            data = line[5:].strip()
                            if event_name == "endpoint" and data:
                                if data.startswith("http://") or data.startswith("https://"):
                                    post_url = data
                                else:
                                    post_url = str(httpx.URL(self.config.url).join(data))
                                break
            except Exception:
                # Fall back to direct POST on config.url
                post_url = self.config.url

            rpc_headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
            if self.config.headers:
                rpc_headers.update({k: resolve_env_ref(v) for k, v in self.config.headers.items()})

            req_id = self._next_id()
            payload: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
            if params is not None:
                payload["params"] = params
            resp = await client.post(post_url, headers=rpc_headers, json=payload)
            resp.raise_for_status()
            msg = self._parse_json_or_sse(resp, req_id)
            result = msg.get("result") or {}
            if method == "tools/list":
                return result.get("tools", [])
            return result


class MCPManager:
    """
    Manages MCP server configurations, secret masking/preservation,
    dynamic tool discovery, risk tiering, and tool execution.
    """

    def __init__(
        self,
        storage_path: str | Path | None = None,
        env_writer: Callable[[dict[str, str]], None] | None = None,
    ) -> None:
        # Only the real app (default storage) writes plugin secrets into the real .env.
        self._env_writer = env_writer if env_writer is not None else (None if storage_path else _write_plugin_secrets)
        self.storage_path = Path(storage_path) if storage_path else _default_storage_path()
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        self._servers: dict[str, MCPServerConfig] = {}
        self._tools: dict[str, MCPToolInfo] = {}  # keyed by wire_name
        self._statuses: dict[str, MCPServerStatus] = {}
        self._retries: set[asyncio.Task[Any]] = set()
        self._load()
        if not storage_path and env_writer is None:  # the real app, not a test with its own files
            self._load_plugin_secrets()

    def _load_plugin_secrets(self) -> None:
        from app.services import secret_store

        try:
            secret_store.load_into_environ()
            _move_dotenv_secrets_to_store(list(self._servers.values()))
        except Exception as exc:  # plugins then just ask to sign in again
            logger.error("Could not load plugin secrets: %s", type(exc).__name__)

    async def _refresh_sign_in(self, cfg: MCPServerConfig) -> None:
        """Get a new sign-in token first when the saved one is about to run out (see mcp_oauth)."""
        from app.services.mcp_oauth import refresh_sign_in_if_due

        try:
            await refresh_sign_in_if_due(cfg)
        except Exception as exc:  # the old token is tried; a 401 then says to sign in again
            logger.warning("Sign-in refresh failed for %s: %s", cfg.id, type(exc).__name__)

    def _load(self) -> None:
        if not self.storage_path.exists():
            self._servers = {}
            return
        try:
            raw = json.loads(self.storage_path.read_text(encoding="utf-8"))
            items = raw.get("servers", []) if isinstance(raw, dict) else raw
            loaded: dict[str, MCPServerConfig] = {}
            for item in items:
                cfg = MCPServerConfig.model_validate(item)
                loaded[cfg.id] = cfg
            self._servers = loaded
        except Exception as exc:
            logger.error("Failed to load MCP server config from %s: %s", self.storage_path, type(exc).__name__)
            self._servers = {}

    def _move_secrets_out_of_config(self) -> None:
        """Put plugin keys/tokens in the secret store (encrypted; .env off Windows) and keep only
        "${NAME}" references in the plugin config file."""
        if self._env_writer is None:
            return
        pending: dict[str, str] = {}
        changes: list[tuple[MCPServerConfig, str, str, str]] = []
        for cfg in self._servers.values():
            for field_name, mapping in (("env", cfg.env), ("headers", cfg.headers)):
                for key, value in (mapping or {}).items():
                    text = str(value or "")
                    is_secret = _is_secret_key(key) or (field_name == "headers" and key.lower() == "authorization")
                    if not is_secret or not text.strip() or _ENV_REF.match(text.strip()):
                        continue
                    name = _dotenv_name(cfg.id, key, header=field_name == "headers")
                    pending[name] = text
                    changes.append((cfg, field_name, key, name))
        if not pending:
            return
        try:
            self._env_writer(pending)
        except Exception as exc:  # keep the key in the plugin config rather than lose it
            logger.warning("Could not store plugin secrets (%s); keeping them in the plugin config", type(exc).__name__)
            return
        for cfg, field_name, key, name in changes:
            mapping = dict(getattr(cfg, field_name))
            mapping[key] = "${" + name + "}"
            setattr(cfg, field_name, mapping)
            os.environ[name] = pending[name]

    def _save(self) -> None:
        self._move_secrets_out_of_config()
        payload = {"servers": [cfg.model_dump(mode="json") for cfg in self._servers.values()]}
        tmp_path = self.storage_path.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp_path.replace(self.storage_path)

    @staticmethod
    def _mask_server_config(cfg: MCPServerConfig) -> dict[str, Any]:
        data = cfg.model_dump(mode="json")
        data["env"] = {
            k: (mask_secret_value(v) if _is_secret_key(k) else v)
            for k, v in cfg.env.items()
        }
        data["headers"] = {
            k: (mask_secret_value(v) if _is_secret_key(k) or k.lower() in {"authorization", "x-api-key", "cookie"} else v)
            for k, v in cfg.headers.items()
        }
        return data

    @staticmethod
    def _preserve_masked_secrets(
        incoming: dict[str, str],
        existing: dict[str, str],
    ) -> dict[str, str]:
        resolved: dict[str, str] = {}
        for k, v in incoming.items():
            if _is_masked_value(v) and k in existing:
                old_val = existing[k]
                if v == mask_secret_value(old_val) or v == "****":
                    resolved[k] = old_val
                    continue
            resolved[k] = v
        return resolved

    def list_servers_masked(self) -> list[dict[str, Any]]:
        return [self._mask_server_config(cfg) for cfg in self._servers.values()]

    def list_tools(self, *, enabled_only: bool = False) -> list[dict[str, Any]]:
        tools = list(self._tools.values())
        if enabled_only:
            tools = [t for t in tools if t.enabled]
        return [t.model_dump(mode="json") for t in tools]

    def list_statuses(self) -> dict[str, dict[str, Any]]:
        return {sid: st.model_dump(mode="json") for sid, st in self._statuses.items()}

    def get_snapshot(self) -> dict[str, Any]:
        return {
            "servers": self.list_servers_masked(),
            "tools": self.list_tools(),
            "statuses": self.list_statuses(),
        }

    def save_servers(self, servers: list[MCPServerConfig | dict[str, Any]]) -> list[MCPServerConfig]:
        updated: dict[str, MCPServerConfig] = {}
        for item in servers:
            cfg = item if isinstance(item, MCPServerConfig) else MCPServerConfig.model_validate(item)
            existing = self._servers.get(cfg.id)
            if existing is not None:
                cfg.env = self._preserve_masked_secrets(cfg.env, existing.env)
                cfg.headers = self._preserve_masked_secrets(cfg.headers, existing.headers)
            if not cfg.name:
                cfg.name = cfg.id
            updated[cfg.id] = cfg

        self._servers = updated
        # Prune tools & statuses for removed servers
        self._tools = {wn: t for wn, t in self._tools.items() if t.server_id in updated}
        self._statuses = {sid: st for sid, st in self._statuses.items() if sid in updated}
        self._save()
        return list(self._servers.values())

    @staticmethod
    def parse_claude_mcp_json(raw: str | dict[str, Any]) -> list[MCPServerConfig]:
        """Parse Claude Desktop / Claude Code `mcpServers` JSON into MCPServerConfig objects."""
        data = json.loads(raw) if isinstance(raw, str) else raw
        if not isinstance(data, dict):
            raise ValueError("MCP JSON must be an object.")
        servers_obj = data.get("mcpServers") if "mcpServers" in data else data
        if not isinstance(servers_obj, dict) or not servers_obj:
            raise ValueError("Expected non-empty 'mcpServers' object.")

        parsed: list[MCPServerConfig] = []
        for key, entry in servers_obj.items():
            if not isinstance(entry, dict):
                continue
            sid = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(key).strip().lower()).strip("_") or "mcp_server"
            url = str(entry.get("url") or "").strip() or None
            command = str(entry.get("command") or "").strip() or None
            raw_type = str(entry.get("type") or entry.get("transport") or "").strip().lower()

            if url:
                if raw_type == "sse" or url.lower().endswith("/sse"):
                    transport: Literal["stdio", "sse", "streamable_http"] = "sse"
                else:
                    transport = "streamable_http"
            elif command:
                transport = "stdio"
            else:
                raise ValueError(f"Server '{key}' must define either 'command' (local stdio) or 'url' (remote HTTP/SSE).")

            args = [str(a) for a in (entry.get("args") or [])]
            env = {str(k): str(v) for k, v in (entry.get("env") or {}).items()}
            headers = {str(k): str(v) for k, v in (entry.get("headers") or {}).items()}
            parsed.append(
                MCPServerConfig(
                    id=sid[:64],
                    name=str(entry.get("name") or key)[:120],
                    transport=transport,
                    enabled=entry.get("enabled", not bool(entry.get("disabled", False))),
                    command=command,
                    args=args,
                    env=env,
                    url=url,
                    headers=headers,
                    timeout_seconds=float(entry.get("timeout_seconds") or 30.0),
                )
            )
        if not parsed:
            raise ValueError("No valid MCP server entries found in JSON.")
        return parsed

    def import_claude_json(self, raw: str | dict[str, Any]) -> list[MCPServerConfig]:
        """Upsert servers from Claude `mcpServers` JSON while preserving existing masked secrets."""
        incoming = self.parse_claude_mcp_json(raw)
        merged = dict(self._servers)
        for cfg in incoming:
            existing = merged.get(cfg.id)
            if existing is not None:
                cfg.env = self._preserve_masked_secrets(cfg.env, existing.env)
                cfg.headers = self._preserve_masked_secrets(cfg.headers, existing.headers)
            merged[cfg.id] = cfg
        return self.save_servers(list(merged.values()))

    def _register_discovered_tools(self, server: MCPServerConfig, raw_tools: list[dict[str, Any]]) -> list[MCPToolInfo]:
        # Remove old tools for this server
        self._tools = {wn: t for wn, t in self._tools.items() if t.server_id != server.id}
        used_names = set(self._tools.keys())
        disabled_set = set(server.disabled_tools)

        discovered: list[MCPToolInfo] = []
        for raw in raw_tools:
            t_name = str(raw.get("name") or "").strip()
            if not t_name:
                continue
            wire_name = make_wire_name(server.id, t_name, used_names=used_names)
            used_names.add(wire_name)

            risk_tier, requires_confirm = classify_mcp_tool_risk(
                t_name,
                annotations=raw.get("annotations"),
                risk_override=server.risk_override,
            )
            schema = raw.get("inputSchema") or raw.get("parameters") or {"type": "object", "properties": {}}
            info = MCPToolInfo(
                server_id=server.id,
                name=t_name,
                wire_name=wire_name,
                description=str(raw.get("description") or f"MCP tool {t_name} from {server.id}"),
                input_schema=schema,
                risk_tier=risk_tier,  # type: ignore[arg-type]
                requires_confirmation=requires_confirm,
                enabled=t_name not in disabled_set,
            )
            self._tools[wire_name] = info
            discovered.append(info)
        return discovered

    async def _renewed_after_401(self, cfg: MCPServerConfig, exc: Exception) -> bool:
        """The plugin refused the token (401): try one renewal. True when a new token was saved."""
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status != 401 and "401" not in str(exc):
            return False
        from app.services.mcp_oauth import refresh_sign_in_if_due

        try:
            return await refresh_sign_in_if_due(cfg, force=True)
        except Exception as renew_exc:
            logger.warning("Sign-in renewal after 401 failed for %s: %s", cfg.id, type(renew_exc).__name__)
            return False

    async def connect_server(self, server_id: str, *, _after_renewal: bool = False) -> MCPServerStatus:
        cfg = self._servers.get(server_id)
        if cfg is None:
            raise KeyError(f"Unknown MCP server: {server_id}")

        if not cfg.enabled:
            self._tools = {wn: t for wn, t in self._tools.items() if t.server_id != server_id}
            st = MCPServerStatus(server_id=server_id, connected=False, tool_count=0, last_checked_at=time.time())
            self._statuses[server_id] = st
            return st

        await self._refresh_sign_in(cfg)
        t0 = time.perf_counter()
        client = LightweightMCPClient(cfg)
        try:
            raw_tools = await client.list_tools()
            discovered = self._register_discovered_tools(cfg, raw_tools)
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            st = MCPServerStatus(
                server_id=server_id,
                connected=True,
                tool_count=len(discovered),
                latency_ms=latency_ms,
                last_checked_at=time.time(),
            )
            self._statuses[server_id] = st
            return st
        except Exception as exc:
            if not _after_renewal and await self._renewed_after_401(cfg, exc):
                return await self.connect_server(server_id, _after_renewal=True)
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            err_msg = str(exc) or type(exc).__name__
            logger.warning("MCP server '%s' connection failed: %s", server_id, type(exc).__name__)
            st = MCPServerStatus(
                server_id=server_id,
                connected=False,
                error=err_msg,
                tool_count=0,
                latency_ms=latency_ms,
                last_checked_at=time.time(),
            )
            self._statuses[server_id] = st
            return st

    def retry_failed_in_background(self, min_wait: float = 300.0) -> list[str]:
        """Try plugins again that were down (slow first start, network off). Returns the ids being retried."""
        now = time.time()
        due = [
            sid for sid, cfg in self._servers.items()
            if cfg.enabled
            and not (self._statuses.get(sid) and self._statuses[sid].connected)
            and now - ((self._statuses.get(sid) and self._statuses[sid].last_checked_at) or 0) > min_wait
        ]
        for sid in due:
            # Stamp first, so a second task does not start the same retry.
            self._statuses.setdefault(sid, MCPServerStatus(server_id=sid)).last_checked_at = now
            task = asyncio.create_task(self.connect_server(sid))
            self._retries.add(task)
            task.add_done_callback(self._retries.discard)
        return due

    async def reconnect_all(self) -> dict[str, MCPServerStatus]:
        server_ids = list(self._servers.keys())
        if not server_ids:
            return {}
        statuses = await asyncio.gather(*(self.connect_server(sid) for sid in server_ids))
        return {sid: st for sid, st in zip(server_ids, statuses)}

    async def test_server(self, server_id: str) -> dict[str, Any]:
        cfg = self._servers.get(server_id)
        if cfg is None:
            raise KeyError(f"Unknown MCP server: {server_id}")
        await self._refresh_sign_in(cfg)
        t0 = time.perf_counter()
        client = LightweightMCPClient(cfg)
        try:
            raw_tools = await client.list_tools()
            discovered = self._register_discovered_tools(cfg, raw_tools)
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            self._statuses[server_id] = MCPServerStatus(
                server_id=server_id,
                connected=True,
                tool_count=len(discovered),
                latency_ms=latency_ms,
                last_checked_at=time.time(),
            )
            return {
                "ok": True,
                "server_id": server_id,
                "latency_ms": latency_ms,
                "tools": [t.model_dump(mode="json") for t in discovered],
            }
        except Exception as exc:
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            err_msg = str(exc) or type(exc).__name__
            self._statuses[server_id] = MCPServerStatus(
                server_id=server_id,
                connected=False,
                error=err_msg,
                tool_count=0,
                latency_ms=latency_ms,
                last_checked_at=time.time(),
            )
            return {
                "ok": False,
                "server_id": server_id,
                "latency_ms": latency_ms,
                "tools": [],
                "error": err_msg,
            }

    def toggle_tool(self, server_id: str, tool_name: str, enabled: bool | None = None) -> bool:
        cfg = self._servers.get(server_id)
        if cfg is None:
            raise KeyError(f"Unknown MCP server: {server_id}")

        target_tool: MCPToolInfo | None = None
        for t in self._tools.values():
            if t.server_id == server_id and (t.name == tool_name or t.wire_name == tool_name):
                target_tool = t
                break

        raw_name = target_tool.name if target_tool else tool_name
        currently_disabled = raw_name in cfg.disabled_tools
        new_enabled = currently_disabled if enabled is None else bool(enabled)

        if new_enabled and raw_name in cfg.disabled_tools:
            cfg.disabled_tools.remove(raw_name)
        elif not new_enabled and raw_name not in cfg.disabled_tools:
            cfg.disabled_tools.append(raw_name)

        if target_tool is not None:
            target_tool.enabled = new_enabled

        self._save()
        return new_enabled

    def get_tool(self, wire_name: str) -> MCPToolInfo | None:
        return self._tools.get(wire_name)

    async def call_tool(self, wire_name: str, arguments: dict[str, Any] | None = None) -> Any:
        tool = self._tools.get(wire_name)
        if tool is None:
            raise KeyError(f"Unknown MCP tool: {wire_name}")
        if not tool.enabled:
            raise RuntimeError(f"MCP tool '{wire_name}' is disabled")
        cfg = self._servers.get(tool.server_id)
        if cfg is None or not cfg.enabled:
            raise RuntimeError(f"MCP server '{tool.server_id}' is not enabled")
        await self._refresh_sign_in(cfg)
        try:
            return await LightweightMCPClient(cfg).call_tool(tool.name, arguments or {})
        except Exception as exc:
            if await self._renewed_after_401(cfg, exc):
                return await LightweightMCPClient(cfg).call_tool(tool.name, arguments or {})
            raise


_mcp_manager_singleton: MCPManager | None = None


def get_mcp_manager() -> MCPManager:
    global _mcp_manager_singleton
    if _mcp_manager_singleton is None:
        _mcp_manager_singleton = MCPManager()
    return _mcp_manager_singleton


_PLUGIN_WORD = re.compile(r"\b(plugin|plug-in|mcp)\b|प्लगइन|प्लग इन", re.IGNORECASE)


# Plugin names that are also everyday words: they only count next to the word plugin/MCP.
_EVERYDAY_NAMES = {"time", "memory", "fetch", "filesystem", "file", "files", "sequential", "thinking", "search", "browser"}


def connected_tools_summary(max_tools_per_plugin: int = 8) -> str:
    """One line per connected plugin with its tool names, for prompts that must know what ULTRON can do now."""
    manager = get_mcp_manager()
    down = {sid for sid, st in manager.list_statuses().items() if st.get("error")}
    tools: dict[str, list[str]] = {}
    for t in manager.list_tools(enabled_only=True):
        if t["server_id"] not in down:
            tools.setdefault(t["server_id"], []).append(str(t.get("name") or t["wire_name"]))
    return "\n".join(
        f"- {server}: {', '.join(names[:max_tools_per_plugin])}" for server, names in sorted(tools.items())
    )


def named_plugins(text: str) -> dict[str, list[str]]:
    """Connected plugins the owner's request points at, with their tool wire names.

    A distinctive name is enough ("github pe mere repos dikhao", "notion mein note banao"); a name that is
    also an everyday word ("time", "memory", "fetch") needs the word plugin/MCP next to it."""
    if not text:
        return {}
    says_plugin = bool(_PLUGIN_WORD.search(text))
    manager = get_mcp_manager()
    down = {sid for sid, st in manager.list_statuses().items() if st.get("error")}
    tools: dict[str, list[str]] = {}
    for t in manager.list_tools(enabled_only=True):
        if t["server_id"] not in down:
            tools.setdefault(t["server_id"], []).append(t["wire_name"])
    lowered = text.lower()
    found: dict[str, list[str]] = {}
    for server_id, wires in tools.items():
        names = {server_id.lower()} | {p for p in re.split(r"[-_]", server_id.lower()) if len(p) >= 4 and p not in {"remote", "server", "browser", "mcp"}}
        if any(
            re.search(rf"\b{re.escape(n)}\b", lowered) and (says_plugin or n not in _EVERYDAY_NAMES)
            for n in names
        ):
            found[server_id] = wires
    if says_plugin and not found:
        logger.info("A plugin was mentioned but no connected one matches; connected: %s", ", ".join(tools) or "none")
    return found
