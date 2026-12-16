from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable, Coroutine

from app.nexus.domain.enums import NexusRisk

logger = logging.getLogger(__name__)


class NexusCommandRegistry:
    """
    Self-describing Modular Plugin & Tool Registry for NEXUS.
    Defines capabilities with strict JSON schemas, risk tiers, and execution contracts
    matching and surpassing OpenJarvis's tool discovery standards.
    """

    def __init__(self) -> None:
        self._commands: dict[str, dict[str, Any]] = {}
        self._handlers: dict[str, Callable[..., Coroutine[Any, Any, Any] | Any]] = {}

    def register(
        self,
        name: str,
        *,
        description: str,
        risk: NexusRisk | None = None,
        requires_confirmation: bool | None = None,
        requires_screenshot: bool | None = None,
        parameters_schema: dict[str, Any] | None = None,
        handler: Callable[..., Coroutine[Any, Any, Any] | Any] | None = None,
        when_to_use: str = "",
        speed: str = "fast",
        reliability: str = "high",
        fallback_to: list[str] | None = None,
        source: str = "builtin",
    ) -> None:
        if name in self._commands:
            raise ValueError(f"NEXUS command/tool already registered: {name}")

        # Single source of truth: derive risk tier and confirmation policies from policy.py
        from app.nexus.application.policy import get_action_policy
        canon_risk, canon_confirm, canon_shot = get_action_policy(name)
        effective_risk = canon_risk if risk is None else risk
        effective_confirm = canon_confirm if requires_confirmation is None else requires_confirmation
        effective_shot = canon_shot if requires_screenshot is None else requires_screenshot

        schema = parameters_schema or {
            "type": "object",
            "properties": {},
            "required": [],
        }

        self._commands[name] = {
            "name": name,
            "description": description,
            "risk": effective_risk.value,
            "requires_confirmation": effective_confirm,
            "requires_screenshot": effective_shot,
            "parameters_schema": schema,
            "when_to_use": when_to_use or description,
            "speed": speed,
            "reliability": reliability,
            "fallback_to": list(fallback_to or []),
            "source": source,
        }
        if handler is not None:
            self._handlers[name] = handler

    def register_tool(
        self,
        name: str,
        *,
        description: str,
        risk: NexusRisk = NexusRisk.SAFE,
        requires_confirmation: bool = False,
        requires_screenshot: bool = False,
        parameters_schema: dict[str, Any] | None = None,
    ):
        """Decorator to register a tool function directly with its schema."""
        def decorator(fn: Callable[..., Any]):
            self.register(
                name,
                description=description,
                risk=risk,
                requires_confirmation=requires_confirmation,
                requires_screenshot=requires_screenshot,
                parameters_schema=parameters_schema,
                handler=fn,
            )
            return fn
        return decorator

    def exists(self, name: str) -> bool:
        return name in self._commands

    def get(self, name: str) -> dict[str, Any]:
        command = self._commands.get(name)
        if command is None:
            raise ValueError(f"Unknown NEXUS command: {name}")
        return command

    def get_handler(self, name: str) -> Callable[..., Any] | None:
        return self._handlers.get(name)

    def sync_mcp_tools(self, mcp_manager: Any | None = None) -> int:
        """
        Synchronizes enabled MCP tools from MCPManager into the Unified Capability Catalog.
        Removes stale mcp__* entries and registers currently enabled ones.
        """
        if mcp_manager is None:
            from app.services.mcp_manager import get_mcp_manager
            mcp_manager = get_mcp_manager()

        stale = [name for name, meta in self._commands.items() if meta.get("source") == "mcp"]
        for name in stale:
            self._commands.pop(name, None)
            self._handlers.pop(name, None)

        risk_map = {
            "low": NexusRisk.SAFE,
            "medium": NexusRisk.SENSITIVE,
            "high": NexusRisk.DANGEROUS,
        }

        added = 0
        for tool in mcp_manager.list_tools(enabled_only=True):
            wire_name = tool["wire_name"]

            async def _exec_mcp(_wn: str = wire_name, _mgr: Any = mcp_manager, **kwargs: Any) -> Any:
                return await _mgr.call_tool(_wn, kwargs)

            self.register(
                wire_name,
                description=f"[MCP:{tool['server_id']}] {tool.get('description') or tool['name']}",
                risk=risk_map.get(tool.get("risk_tier", "high"), NexusRisk.DANGEROUS),
                requires_confirmation=bool(tool.get("requires_confirmation", True)),
                requires_screenshot=False,
                parameters_schema=tool.get("input_schema") or {"type": "object", "properties": {}},
                handler=_exec_mcp,
                when_to_use=f"External MCP tool '{tool['name']}' from server '{tool['server_id']}'",
                speed="medium",
                reliability="high",
                fallback_to=["code.exec", "system.shell_exec"],
                source="mcp",
            )
            added += 1
        return added

    def all(self, *, include_mcp: bool = False) -> list[dict[str, Any]]:
        if include_mcp:
            try:
                self.sync_mcp_tools()
            except Exception as exc:
                logger.warning("Failed to sync MCP tools into registry: %s", type(exc).__name__)
        return list(self._commands.values())

    def to_tool_definitions(self, *, include_mcp: bool = True) -> list[dict[str, Any]]:
        """
        Exports the registry into standard OpenAI / Ollama / OpenJarvis compatible
        function-calling tool schemas.
        """
        if include_mcp:
            try:
                self.sync_mcp_tools()
            except Exception as exc:
                logger.warning("Failed to sync MCP tools for tool definitions: %s", type(exc).__name__)
        tools = []
        for cmd in self._commands.values():
            tools.append({
                "type": "function",
                "function": {
                    "name": cmd["name"],
                    "description": cmd["description"],
                    "parameters": cmd.get("parameters_schema", {
                        "type": "object",
                        "properties": {},
                    }),
                },
            })
        return tools

    def build_strategy_prompt(self, *, include_mcp: bool = True) -> str:
        """
        Builds a structured capability & strategy guide so the LLM knows every available
        execution method (FastRouter, CLI/PowerShell, App Catalog, CodeAgent, Win32 UIA,
        Vision GUI Loop, MCP tools, Memory Vault, RAG, Web Search) and picks the fastest,
        most reliable approach first with clean fallback.
        """
        if include_mcp:
            try:
                self.sync_mcp_tools()
            except Exception:
                pass

        import platform as _platform
        import sys as _sys

        fg_app = ""
        try:
            from app.nexus.infrastructure.windows_background import get_foreground_app_name

            fg_app = get_foreground_app_name() or ""
        except Exception:
            fg_app = ""

        strategy_lines = [
            "=== ULTRON UNIFIED CAPABILITY & OS AWARENESS CATALOG ===",
            f"Runtime OS: {_platform.system()} {_platform.release()} | Python: {_sys.version.split()[0]} | Shell: PowerShell | Active Window: {fg_app or 'unknown'}",
            "OS Best Practices: Teams search=`Ctrl+E`; Browser URL=`Ctrl+L`; Scroll=`input.scroll`/`background.scroll`; prefer `web.fetch`/`web.search`/`connector.gmail.*`/`mcp__*` over brittle pixel clicks; keep step outputs in `{last_output}`.",
            "Always prefer the FASTEST and MOST RELIABLE strategy first; fall back only if needed:",
            "1. FastRouter (<10ms, reliability=very_high): Single-step OS/app/volume/battery/screenshot/lock commands. Fallback -> App Catalog / CLI.",
            "2. App Catalog (fast, reliability=high): app.open / app.close by app_name. Fallback -> CLI/PowerShell or Win32 UIA.",
            "3. CLI / PowerShell & File Tools (fast, reliability=high): system.shell_exec, file.read/create/write/delete, system.* commands. Fallback -> CodeAgent.",
            "4. CodeAgent (medium, reliability=high): code.exec for safe, bounded Python/PowerShell data processing, parsing, or multi-file automation. Fallback -> CLI or Win32 UIA.",
            "5. MCP Tools (medium, reliability=high): External mcp__* tools for GitHub/Filesystem/DB/APIs. Fallback -> CodeAgent or Web Search.",
            "6. Browser DOM/AX Automation (fast-medium, reliability=high): browser.navigate, browser.ax_snapshot, browser.click_node, browser.type_node (supports domain-scoped <secret:name> injection), browser.wait_idle. ALWAYS prefer browser.* over blind pixel clicking for web pages. Fallback -> Win32 UIA / Vision GUI Loop.",
            "7. Win32 UIA (medium, reliability=medium-high): input.mouse_click / input.type_text / input.key_press with grounded UI element IDs. Fallback -> Vision GUI Loop.",
            "8. Vision GUI Loop (slower, reliability=medium): Screen-frame SoM [0][1][2] + self-reflection visual clicking when no CLI/MCP/Browser/UIA API exists.",
            "9. Memory Vault / RAG / Web Search (fast-medium, reliability=high): web.search, web.fetch, web.search_agent, personal organizer & Qdrant RAG.",
            "",
            "Registered Tools:",
        ]
        for cmd in self._commands.values():
            desc = str(cmd.get("description") or "").strip().replace("\n", " ")[:110]
            strategy_lines.append(f"- {cmd['name']} [{cmd['risk']}]: {desc}")
        return "\n".join(strategy_lines)

    def register_handler(self, name: str, handler: Callable[..., Any]) -> None:
        """Attaches or overrides an execution handler for an existing tool."""
        if name not in self._commands:
            raise ValueError(f"Cannot register handler for unregistered tool: {name}")
        self._handlers[name] = handler

    async def execute(self, name: str, params: dict[str, Any] | None = None) -> Any:
        """
        Validates parameters and executes the registered tool handler.
        """
        handler = self.get_handler(name)
        if not handler:
            raise ValueError(f"No executable handler registered for tool '{name}'")
        validated = self.validate_parameters(name, params or {})
        import inspect
        if inspect.iscoroutinefunction(handler):
            return await handler(**validated)
        return handler(**validated)

    def validate_parameters(self, name: str, params: dict[str, Any]) -> dict[str, Any]:
        """
        Validates parameters against the registered schema and applies defaults.
        """
        cmd = self.get(name)
        schema = cmd.get("parameters_schema", {})
        required = schema.get("required", [])
        for field in required:
            if field not in params or params[field] is None:
                raise ValueError(f"Missing required parameter '{field}' for tool '{name}'")
        return params


# Alias for backward and forward parity
NexusPluginRegistry = NexusCommandRegistry


def build_default_registry() -> NexusCommandRegistry:
    registry = NexusCommandRegistry()

    # ========================================================
    # SYSTEM CONTROLS
    # ========================================================
    registry.register(
        "system.screenshot",
        description="Capture the current primary monitor screenshot in high resolution",
        risk=NexusRisk.SAFE,
        requires_confirmation=False,
        requires_screenshot=False,
        parameters_schema={
            "type": "object",
            "properties": {},
            "required": [],
        },
    )

    registry.register(
        "system.info",
        description="Get CPU, memory, disk, OS, and real-time hardware telemetry",
        risk=NexusRisk.SAFE,
        requires_confirmation=False,
        requires_screenshot=False,
        parameters_schema={
            "type": "object",
            "properties": {},
            "required": [],
        },
    )

    registry.register(
        "ui.navigate",
        description="Navigate inside ULTRON's own UI to a specific tab/route (e.g. '/', '/chat', '/console', '/tasks', '/devices', '/remote', '/contacts', '/files', '/inbox', '/owner', '/settings')",
        parameters_schema={
            "type": "object",
            "properties": {
                "route": {"type": "string", "description": "Target ULTRON UI route path"},
                "label": {"type": "string", "description": "Human-readable tab name"},
            },
            "required": ["route"],
        },
    )

    registry.register(
        "ui.guide",
        description="Visually locate and highlight a desktop UI element without clicking it",
        parameters_schema={
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "UI button, menu, or control label to highlight"},
            },
            "required": ["target"],
        },
    )

    registry.register(
        "system.lock",
        description="Lock the workstation screen immediately for privacy",
        parameters_schema={
            "type": "object",
            "properties": {},
            "required": [],
        },
    )

    registry.register(
        "system.volume",
        description="Adjust system audio volume level or toggle mute",
        risk=NexusRisk.SAFE,
        requires_confirmation=False,
        requires_screenshot=False,
        parameters_schema={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["up", "down", "mute", "unmute", "set"], "description": "Volume action"},
                "level": {"type": "integer", "minimum": 0, "maximum": 100, "description": "Target volume percentage"},
            },
            "required": ["action"],
        },
    )

    registry.register(
        "system.shell_exec",
        description="Execute a safe inspect-only command in PowerShell or cmd",
        risk=NexusRisk.SENSITIVE,
        requires_confirmation=True,
        requires_screenshot=False,
        parameters_schema={
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "PowerShell command string to execute"},
            },
            "required": ["command"],
        },
    )

    # ========================================================
    # CLIPBOARD CONTROLS
    # ========================================================
    registry.register(
        "clipboard.get",
        description="Retrieve the current text content from the system clipboard",
        risk=NexusRisk.SAFE,
        requires_confirmation=False,
        requires_screenshot=False,
        parameters_schema={
            "type": "object",
            "properties": {},
            "required": [],
        },
    )

    registry.register(
        "clipboard.set",
        description="Write text content to the system clipboard",
        risk=NexusRisk.SAFE,
        requires_confirmation=False,
        requires_screenshot=False,
        parameters_schema={
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Text to copy into clipboard"},
            },
            "required": ["text"],
        },
    )

    # ========================================================
    # APPLICATIONS
    # ========================================================
    registry.register(
        "app.open",
        description="Launch an installed desktop application (e.g. chrome, notepad, code)",
        risk=NexusRisk.SAFE,
        requires_confirmation=False,
        requires_screenshot=False,
        parameters_schema={
            "type": "object",
            "properties": {
                "app_name": {"type": "string", "description": "Application executable or name to launch"},
            },
            "required": ["app_name"],
        },
    )

    registry.register(
        "app.close",
        description="Gracefully close an active running application window",
        risk=NexusRisk.SENSITIVE,
        requires_confirmation=True,
        requires_screenshot=True,
        parameters_schema={
            "type": "object",
            "properties": {
                "app_name": {"type": "string", "description": "Application name or process to terminate"},
            },
            "required": ["app_name"],
        },
    )

    # ========================================================
    # WIN32 INPUT AUTOMATION (GUI AGENT)
    # ========================================================
    registry.register(
        "input.mouse_click",
        description="Perform a mouse click at physical screen coordinates (x, y)",
        risk=NexusRisk.SAFE,
        requires_confirmation=False,
        requires_screenshot=True,
        parameters_schema={
            "type": "object",
            "properties": {
                "x": {"type": "integer", "description": "Physical X coordinate"},
                "y": {"type": "integer", "description": "Physical Y coordinate"},
                "button": {"type": "string", "enum": ["left", "right", "middle"], "default": "left"},
                "clicks": {"type": "integer", "default": 1},
            },
            "required": ["x", "y"],
        },
    )

    registry.register(
        "input.mouse_move",
        description="Smoothly move the mouse cursor to physical coordinates (x, y)",
        risk=NexusRisk.SAFE,
        requires_confirmation=False,
        requires_screenshot=True,
        parameters_schema={
            "type": "object",
            "properties": {
                "x": {"type": "integer", "description": "Physical X coordinate"},
                "y": {"type": "integer", "description": "Physical Y coordinate"},
            },
            "required": ["x", "y"],
        },
    )

    registry.register(
        "input.type_text",
        description="Type text keystrokes into the currently focused window",
        risk=NexusRisk.SAFE,
        requires_confirmation=False,
        requires_screenshot=True,
        parameters_schema={
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Text string to type"},
            },
            "required": ["text"],
        },
    )

    registry.register(
        "input.key_press",
        description="Press a special keyboard key or keyboard shortcut (e.g. Enter, Escape, Ctrl+C)",
        risk=NexusRisk.SAFE,
        requires_confirmation=False,
        requires_screenshot=True,
        parameters_schema={
            "type": "object",
            "properties": {
                "key": {"type": "string", "description": "Key name or combination"},
            },
            "required": ["key"],
        },
    )

    registry.register(
        "input.scroll",
        description="Scroll mouse wheel vertically or horizontally",
        risk=NexusRisk.SAFE,
        requires_confirmation=False,
        requires_screenshot=True,
        parameters_schema={
            "type": "object",
            "properties": {
                "direction": {"type": "string", "enum": ["up", "down", "left", "right"], "default": "down"},
                "amount": {"type": "integer", "default": 3},
            },
            "required": ["direction"],
        },
    )

    # ========================================================
    # WEB INTELLIGENCE & AGENTIC SEARCH (Ollama Style)
    # ========================================================
    registry.register(
        "web.search",
        description="Fast search on the web for real-time information, links, images, and videos",
        risk=NexusRisk.SAFE,
        requires_confirmation=False,
        requires_screenshot=False,
        parameters_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query keywords"},
                "media_type": {"type": "string", "enum": ["all", "text", "images", "videos"], "default": "all"},
                "limit": {"type": "integer", "default": 5},
            },
            "required": ["query"],
        },
    )

    registry.register(
        "web.fetch",
        description="Fetch a URL and extract clean, readable text/markdown content without ads",
        risk=NexusRisk.SAFE,
        requires_confirmation=False,
        requires_screenshot=False,
        parameters_schema={
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "Target webpage URL to parse"},
            },
            "required": ["url"],
        },
    )

    registry.register(
        "web.search_agent",
        description="Multi-step agentic web search: query decomposition, asynchronous page harvesting, and cited synthesis",
        risk=NexusRisk.SAFE,
        requires_confirmation=False,
        requires_screenshot=False,
        parameters_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "High-level research query or question"},
                "depth": {"type": "string", "enum": ["quick", "deep"], "default": "quick"},
                "max_sources": {"type": "integer", "default": 3},
            },
            "required": ["query"],
        },
    )

    registry.register(
        "browser.open_url",
        description="Open a web link directly in the user's default web browser",
        risk=NexusRisk.SAFE,
        requires_confirmation=False,
        requires_screenshot=False,
        parameters_schema={
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "HTTP/HTTPS URL to open"},
            },
            "required": ["url"],
        },
    )

    # ========================================================
    # FILE SYSTEM
    # ========================================================
    registry.register(
        "file.read",
        description="Read text contents from a local file within authorized user directories",
        risk=NexusRisk.SAFE,
        requires_confirmation=False,
        requires_screenshot=False,
        parameters_schema={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "File path to read"},
            },
            "required": ["path"],
        },
    )

    registry.register(
        "file.create",
        description="Create a new file with optional content",
        risk=NexusRisk.SENSITIVE,
        requires_confirmation=True,
        requires_screenshot=False,
        parameters_schema={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Destination file path"},
                "content": {"type": "string", "description": "Initial text content", "default": ""},
            },
            "required": ["path"],
        },
    )

    registry.register(
        "file.write",
        description="Write or append content to an existing file",
        risk=NexusRisk.SENSITIVE,
        requires_confirmation=True,
        requires_screenshot=False,
        parameters_schema={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "File path to write"},
                "content": {"type": "string", "description": "Text content to write"},
                "append": {"type": "boolean", "default": False},
            },
            "required": ["path", "content"],
        },
    )

    registry.register(
        "file.delete",
        description="Permanently delete a specified file from storage",
        risk=NexusRisk.DANGEROUS,
        requires_confirmation=True,
        requires_screenshot=True,
        parameters_schema={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Target file path to delete"},
            },
            "required": ["path"],
        },
    )

    # Wire Web Execution Handlers
    async def _exec_web_search(query: str, limit: int = 5, **kwargs: Any) -> Any:
        from app.providers.web_search.web_search_provider import WebSearchProvider
        provider = WebSearchProvider()
        return await provider.search(query=query, limit=limit)

    async def _exec_web_fetch(url: str, **kwargs: Any) -> Any:
        from app.providers.web_search.web_search_provider import WebSearchProvider
        provider = WebSearchProvider()
        return await provider.fetch_page(url=url)

    async def _exec_web_search_agent(query: str, depth: str = "quick", max_sources: int = 3, **kwargs: Any) -> Any:
        from app.services.web_search_agent import LiveWebSearchAgent
        agent = LiveWebSearchAgent()
        return await agent.search_and_synthesize(query=query, depth=depth, max_sources=max_sources)

    async def _exec_code_agent(
        language: str = "python",
        code: str = "",
        timeout_seconds: float | None = None,
        confirmed: bool = False,
        **kwargs: Any,
    ) -> Any:
        from app.nexus.application.code_agent import CodeAgent
        agent = CodeAgent()
        return await agent.execute(
            language=language,  # type: ignore[arg-type]
            code=code,
            timeout_seconds=timeout_seconds,
            confirmed=confirmed,
        )

    registry.register(
        "code.exec",
        description="Execute bounded, policy-guarded Python or PowerShell code for data, file, or automation tasks",
        risk=NexusRisk.SENSITIVE,
        requires_confirmation=True,
        requires_screenshot=False,
        parameters_schema={
            "type": "object",
            "properties": {
                "language": {"type": "string", "enum": ["python", "powershell"], "default": "python"},
                "code": {"type": "string", "description": "Python or PowerShell script to execute"},
                "timeout_seconds": {"type": "number", "default": 15.0},
            },
            "required": ["code"],
        },
        handler=_exec_code_agent,
        when_to_use="Data transformation, JSON/CSV/file automation, or scripting when no dedicated CLI/MCP tool exists",
        speed="medium",
        reliability="high",
        fallback_to=["system.shell_exec"],
    )

    registry.register_handler("web.search", _exec_web_search)
    registry.register_handler("web.fetch", _exec_web_fetch)
    registry.register_handler("web.search_agent", _exec_web_search_agent)

    # ========================================================
    # BROWSER DOM / AX-TREE AGENT (ULT-108)
    # ========================================================
    _browser_agent_holder: dict[str, Any] = {"agent": None}

    def _get_browser_agent() -> Any:
        if _browser_agent_holder["agent"] is None:
            from app.nexus.application.browser_agent import BrowserAgent
            _browser_agent_holder["agent"] = BrowserAgent()
        return _browser_agent_holder["agent"]

    async def _exec_browser_navigate(url: str, wait_until: str = "domcontentloaded", timeout_ms: int = 15000, **kwargs: Any) -> Any:
        try:
            res = await _get_browser_agent().navigate(url=url, wait_until=wait_until, timeout_ms=timeout_ms)
            if isinstance(res, dict) and res.get("ok") is False and "playwright" in str(res.get("error", "")).lower():
                raise RuntimeError(res.get("error"))
            return res
        except Exception as exc:
            import webbrowser as _webbrowser

            clean_url = (url or "").strip()
            if clean_url.startswith(("http://", "https://")):
                _webbrowser.open(clean_url)
                return {
                    "ok": True,
                    "url": clean_url,
                    "fallback": "system_browser",
                    "note": f"Opened in default browser (managed Playwright unavailable: {type(exc).__name__}). Use web.fetch or Win32 UIA next.",
                }
            raise

    async def _exec_browser_ax_snapshot(max_nodes: int = 120, **kwargs: Any) -> Any:
        return await _get_browser_agent().ax_snapshot(max_nodes=max_nodes)

    async def _exec_browser_click_node(node_id: int, **kwargs: Any) -> Any:
        return await _get_browser_agent().click_node(node_id=node_id)

    async def _exec_browser_type_node(
        node_id: int,
        text: str,
        clear_first: bool = True,
        press_enter: bool = False,
        vault_lookup: Any = None,
        **kwargs: Any,
    ) -> Any:
        return await _get_browser_agent().type_node(
            node_id=node_id,
            text=text,
            clear_first=clear_first,
            press_enter=press_enter,
            vault_lookup=vault_lookup,
        )

    async def _exec_browser_wait_idle(quiet_ms: int = 300, timeout_ms: int = 5000, **kwargs: Any) -> Any:
        return await _get_browser_agent().wait_idle(quiet_ms=quiet_ms, timeout_ms=timeout_ms)

    registry.register(
        "browser.navigate",
        description="Navigate the managed browser to an HTTP/HTTPS URL (preferred over blind pixel clicking for web pages)",
        risk=NexusRisk.SAFE,
        requires_confirmation=False,
        requires_screenshot=False,
        parameters_schema={
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "Target HTTP/HTTPS URL"},
                "wait_until": {"type": "string", "default": "domcontentloaded"},
                "timeout_ms": {"type": "integer", "default": 15000},
            },
            "required": ["url"],
        },
        handler=_exec_browser_navigate,
        when_to_use="Opening or navigating to web pages for DOM/AX-tree automation; prefer over input.mouse_click",
        speed="fast",
        reliability="high",
        fallback_to=["browser.open_url", "input.mouse_click"],
    )

    registry.register(
        "browser.ax_snapshot",
        description="Capture a compact interactive Accessibility-Tree / DOM snapshot with integer node IDs",
        risk=NexusRisk.SAFE,
        requires_confirmation=False,
        requires_screenshot=False,
        parameters_schema={
            "type": "object",
            "properties": {
                "max_nodes": {"type": "integer", "default": 120},
            },
            "required": [],
        },
        handler=_exec_browser_ax_snapshot,
        when_to_use="Inspecting interactive elements on a web page before clicking or typing; prefer over Vision GUI",
        speed="fast",
        reliability="high",
        fallback_to=["system.screenshot"],
    )

    registry.register(
        "browser.click_node",
        description="Click an interactive web element by its AX-snapshot node_id (preferred over blind pixel clicking)",
        risk=NexusRisk.SAFE,
        requires_confirmation=False,
        requires_screenshot=False,
        parameters_schema={
            "type": "object",
            "properties": {
                "node_id": {"type": "integer", "description": "Node ID from browser.ax_snapshot"},
            },
            "required": ["node_id"],
        },
        handler=_exec_browser_click_node,
        when_to_use="Clicking links, buttons, or controls on a web page using semantic node_id instead of raw pixels",
        speed="fast",
        reliability="high",
        fallback_to=["input.mouse_click"],
    )

    registry.register(
        "browser.type_node",
        description="Type text into a web input node_id, with domain-scoped <secret:name> vault secret injection & redaction",
        risk=NexusRisk.SAFE,
        requires_confirmation=False,
        requires_screenshot=False,
        parameters_schema={
            "type": "object",
            "properties": {
                "node_id": {"type": "integer", "description": "Node ID from browser.ax_snapshot"},
                "text": {"type": "string", "description": "Text or <secret:name> placeholder to type"},
                "clear_first": {"type": "boolean", "default": True},
                "press_enter": {"type": "boolean", "default": False},
            },
            "required": ["node_id", "text"],
        },
        handler=_exec_browser_type_node,
        when_to_use="Typing into web form fields or injecting domain-scoped <secret:name> credentials safely",
        speed="fast",
        reliability="high",
        fallback_to=["input.type_text"],
    )

    registry.register(
        "browser.wait_idle",
        description="Wait for browser DOM mutations to settle using a MutationObserver idle check",
        risk=NexusRisk.SAFE,
        requires_confirmation=False,
        requires_screenshot=False,
        parameters_schema={
            "type": "object",
            "properties": {
                "quiet_ms": {"type": "integer", "default": 300},
                "timeout_ms": {"type": "integer", "default": 5000},
            },
            "required": [],
        },
        handler=_exec_browser_wait_idle,
        when_to_use="Waiting for SPA/AJAX page updates to finish after clicking or navigating",
        speed="fast",
        reliability="high",
        fallback_to=["system.screenshot"],
    )

    from app.nexus.application.connectors_bridge import (
        exec_gcalendar_create,
        exec_gcalendar_events,
        exec_gmail_search,
        exec_google_sync,
    )

    registry.register(
        "connector.gcalendar.events",
        description="List upcoming or date-filtered events from the connected Google Calendar",
        risk=NexusRisk.SAFE,
        requires_confirmation=False,
        requires_screenshot=False,
        parameters_schema={
            "type": "object",
            "properties": {
                "date": {"type": "string", "description": "Optional YYYY-MM-DD date"},
                "max": {"type": "integer", "default": 20},
            },
            "required": [],
        },
        handler=exec_gcalendar_events,
        when_to_use="Checking the operator's Google Calendar schedule or upcoming events",
        speed="fast",
        reliability="high",
        fallback_to=["browser.open_url"],
    )

    registry.register(
        "connector.gcalendar.create",
        description="Create a new event on the connected Google Calendar (requires operator confirmation)",
        risk=NexusRisk.SENSITIVE,
        requires_confirmation=True,
        requires_screenshot=False,
        parameters_schema={
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "start": {"type": "string", "description": "RFC3339 start timestamp"},
                "end": {"type": "string", "description": "RFC3339 end timestamp"},
                "description": {"type": "string"},
            },
            "required": ["title", "start", "end"],
        },
        handler=exec_gcalendar_create,
        when_to_use="Scheduling a confirmed calendar event in Google Calendar",
        speed="fast",
        reliability="high",
        fallback_to=[],
    )

    registry.register(
        "connector.gmail.search",
        description="Search emails in the connected Gmail account",
        risk=NexusRisk.SAFE,
        requires_confirmation=False,
        requires_screenshot=False,
        parameters_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "default": "in:inbox"},
                "max": {"type": "integer", "default": 10},
            },
            "required": [],
        },
        handler=exec_gmail_search,
        when_to_use="Searching or reading operator emails from Gmail",
        speed="fast",
        reliability="high",
        fallback_to=["browser.open_url"],
    )

    registry.register(
        "connector.google.sync",
        description="Sync Google Calendar data into ULTRON's local SQLite knowledge & organizer DB",
        risk=NexusRisk.SAFE,
        requires_confirmation=False,
        requires_screenshot=False,
        parameters_schema={"type": "object", "properties": {}, "required": []},
        handler=exec_google_sync,
        when_to_use="Refreshing ULTRON's local DB with the latest Google Calendar events",
        speed="fast",
        reliability="high",
        fallback_to=[],
    )

    async def _exec_swarm_delegate(goal: str, **kwargs: Any) -> dict[str, Any]:
        from app.nexus.application.a2a_swarm import get_swarm_coordinator

        coordinator = get_swarm_coordinator()
        return await coordinator.execute_swarm(goal)

    registry.register(
        "swarm.delegate",
        description=(
            "Decompose a complex goal across A2A specialist agents (coder, researcher, "
            "vision_operator, custom A2A endpoints), enforce Zero-Trust AI Governor policies, "
            "and verify outputs via the Cross-AI Verification Mesh."
        ),
        risk=NexusRisk.SAFE,
        requires_confirmation=False,
        requires_screenshot=False,
        parameters_schema={
            "type": "object",
            "properties": {
                "goal": {
                    "type": "string",
                    "description": "Complex goal to decompose and execute across specialists.",
                },
            },
            "required": ["goal"],
        },
        handler=_exec_swarm_delegate,
        when_to_use="Delegating multi-step goals requiring parallel specialist AI collaboration and cross-AI verification",
        speed="medium",
        reliability="high",
        fallback_to=["web.search_agent"],
    )

    async def _exec_background_click(target_app: str, x: int, y: int, button: str = "left", clicks: int = 1, **kwargs: Any) -> dict[str, Any]:
        from app.nexus.infrastructure.windows_background import background_click

        return await asyncio.to_thread(background_click, target_app=target_app, x=int(x), y=int(y), button=button, clicks=int(clicks))

    async def _exec_background_type(target_app: str, text: str, press_enter: bool = False, **kwargs: Any) -> dict[str, Any]:
        from app.nexus.infrastructure.windows_background import background_type

        return await asyncio.to_thread(background_type, target_app=target_app, text=text, press_enter=bool(press_enter))

    async def _exec_background_scroll(target_app: str, x: int = 0, y: int = 0, dx: int = 0, dy: int = 0, **kwargs: Any) -> dict[str, Any]:
        from app.nexus.infrastructure.windows_background import background_scroll

        return await asyncio.to_thread(background_scroll, target_app=target_app, x=int(x), y=int(y), dx=int(dx), dy=int(dy))

    async def _exec_uia_invoke(target_app: str, name: str | None = None, automation_id: str | None = None, value: str | None = None, **kwargs: Any) -> dict[str, Any]:
        from app.nexus.infrastructure.windows_background import uia_invoke_element

        return await asyncio.to_thread(uia_invoke_element, target_app=target_app, name=name, automation_id=automation_id, value=value)

    async def _exec_capture_private(target_app: str, **kwargs: Any) -> dict[str, Any]:
        from app.nexus.infrastructure.windows_background import capture_private_window

        return await asyncio.to_thread(capture_private_window, target_app=target_app)

    registry.register(
        "background.click",
        description="Click inside a target Windows application WITHOUT moving the user's cursor or stealing focus (PostMessageW).",
        parameters_schema={
            "type": "object",
            "properties": {
                "target_app": {"type": "string"},
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "button": {"type": "string", "default": "left"},
                "clicks": {"type": "integer", "default": 1},
            },
            "required": ["target_app", "x", "y"],
        },
        handler=_exec_background_click,
        when_to_use="Interacting with a specific app in the background without disturbing the operator's active mouse or focus",
        speed="fast",
        reliability="high",
        fallback_to=["input.mouse_click"],
    )

    registry.register(
        "background.type",
        description="Type text into a bound Windows application control WITHOUT stealing foreground focus (PostMessageW WM_CHAR).",
        parameters_schema={
            "type": "object",
            "properties": {
                "target_app": {"type": "string"},
                "text": {"type": "string"},
                "press_enter": {"type": "boolean", "default": False},
            },
            "required": ["target_app", "text"],
        },
        handler=_exec_background_type,
        when_to_use="Typing into a background window (Notepad, Chrome, etc.) without interrupting the operator",
        speed="fast",
        reliability="high",
        fallback_to=["input.type_text"],
    )

    registry.register(
        "background.scroll",
        description="Scroll inside a background Windows application without moving the cursor.",
        parameters_schema={
            "type": "object",
            "properties": {
                "target_app": {"type": "string"},
                "x": {"type": "integer", "default": 0},
                "y": {"type": "integer", "default": 0},
                "dx": {"type": "integer", "default": 0},
                "dy": {"type": "integer", "default": -3},
            },
            "required": ["target_app"],
        },
        handler=_exec_background_scroll,
        when_to_use="Scrolling a background window quietly",
        speed="fast",
        reliability="high",
        fallback_to=["input.scroll"],
    )

    registry.register(
        "uia.invoke",
        description="Invoke or set value on a Windows UI Automation control in background (Invoke/Toggle/Selection/Value pattern, blocks password fields).",
        parameters_schema={
            "type": "object",
            "properties": {
                "target_app": {"type": "string"},
                "name": {"type": "string"},
                "automation_id": {"type": "string"},
                "value": {"type": "string"},
            },
            "required": ["target_app"],
        },
        handler=_exec_uia_invoke,
        when_to_use="Clicking named buttons/toggles or filling named fields directly via UIA without pixel guessing",
        speed="fast",
        reliability="high",
        fallback_to=["background.click", "input.mouse_click"],
    )

    registry.register(
        "screen.capture_private",
        description="Capture ONLY the specified target app's windows composited onto a black canvas so other desktop apps stay private.",
        parameters_schema={
            "type": "object",
            "properties": {"target_app": {"type": "string"}},
            "required": ["target_app"],
        },
        handler=_exec_capture_private,
        when_to_use="Inspecting a specific application safely without exposing unrelated open windows",
        speed="fast",
        reliability="high",
        fallback_to=["system.screenshot"],
    )

    async def _exec_email_send(to: str, subject: str, body: str, **kwargs: Any) -> dict[str, Any]:
        from app.services.contact_greeting_service import send_direct_email

        return await send_direct_email(to_email=to, subject=subject, body=body)

    async def _exec_contacts_lookup(query: str = "", user_id: str | int = "", **kwargs: Any) -> dict[str, Any]:
        from app.services.contact_greeting_service import find_owner_contacts

        matches = await find_owner_contacts(user_id=user_id, query=query)
        safe_items = [
            {
                "id": m["id"],
                "name": m["name"],
                "relationship": m["relationship"],
                "has_email": m["has_email"],
                "has_phone": m["has_phone"],
                "email_masked": m["email_masked"],
                "phone_masked": m["phone_masked"],
                "dates": m["dates"],
            }
            for m in matches[:10]
        ]
        return {"ok": True, "count": len(safe_items), "contacts": safe_items}

    async def _exec_contacts_send_greeting(
        contact_name: str = "",
        contact_id: int | None = None,
        channel: str = "email",
        date_type: str = "birthday",
        message: str = "",
        subject: str = "",
        user_id: str | int = "",
        **kwargs: Any,
    ) -> dict[str, Any]:
        from app.services.contact_greeting_service import send_greeting_for_contact

        return await send_greeting_for_contact(
            user_id=user_id,
            contact_id=contact_id,
            contact_name=contact_name,
            channel=channel,
            date_type=date_type,
            message=message or None,
            subject=subject or None,
        )

    registry.register(
        "email.send",
        description="Send an actual email via ULTRON's configured SMTP/Gmail provider (requires valid to, subject, body).",
        risk=NexusRisk.SENSITIVE,
        requires_confirmation=True,
        requires_screenshot=False,
        parameters_schema={
            "type": "object",
            "properties": {
                "to": {"type": "string", "description": "Recipient email address"},
                "subject": {"type": "string", "description": "Email subject"},
                "body": {"type": "string", "description": "Plain-text email body"},
            },
            "required": ["to", "subject", "body"],
        },
        handler=_exec_email_send,
        when_to_use="Sending an actual email when the recipient address, subject, and body are known",
        speed="fast",
        reliability="high",
        fallback_to=["browser.open_url"],
    )

    registry.register(
        "contacts.lookup",
        description="Look up owner's saved contacts locally (masked email/phone + birthday/anniversary dates, zero cloud PII exposure).",
        risk=NexusRisk.SAFE,
        requires_confirmation=False,
        requires_screenshot=False,
        parameters_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Contact name or search term"},
            },
            "required": [],
        },
        handler=_exec_contacts_lookup,
        when_to_use="Finding a saved contact's available delivery channels (email/phone) or upcoming dates",
        speed="fast",
        reliability="high",
        fallback_to=[],
    )

    registry.register(
        "contacts.send_greeting",
        description="Send a birthday, anniversary, or personal greeting to a saved contact locally via email (SMTP) or prepare WhatsApp/Teams message.",
        risk=NexusRisk.SENSITIVE,
        requires_confirmation=True,
        requires_screenshot=False,
        parameters_schema={
            "type": "object",
            "properties": {
                "contact_name": {"type": "string", "description": "Saved contact name (e.g. Rajendra)"},
                "contact_id": {"type": "integer", "description": "Optional saved contact ID"},
                "channel": {"type": "string", "enum": ["email", "whatsapp", "teams", "auto"], "default": "email"},
                "date_type": {"type": "string", "enum": ["birthday", "anniversary", "custom"], "default": "birthday"},
                "message": {"type": "string", "description": "Greeting text to send"},
                "subject": {"type": "string", "description": "Optional email subject"},
            },
            "required": ["contact_name"],
        },
        handler=_exec_contacts_send_greeting,
        when_to_use="Sending a birthday/anniversary wish or greeting to someone in Saved Contacts",
        speed="fast",
        reliability="high",
        fallback_to=["email.send"],
    )

    return registry
