"""DOM/AX-Tree Browser Agent + Domain-Scoped Secret Injection for NEXUS.

Inspired by `browser-use/browser-use` (`ax.py` & `repl/session.py`):
- Extracts a compact, interactive-first Accessibility Tree / DOM snapshot (`ax_snapshot`)
  with integer node IDs (`0`, `1`, `2`, ...) so the LLM interacts semantically rather
  than guessing raw pixels.
- Supports `navigate`, `ax_snapshot`, `click_node`, `type_node`, and `wait_idle`
  (via `MutationObserver` DOM quiet-period check).
- Gracefully reports when `playwright` is not installed or no browser is available,
  allowing clean fallback to Win32 UIA / Vision GUI.
- Enforces Domain-Scoped Secret Injection (`resolve_scoped_secret`) for `<secret:name>`
  placeholders and redacts resolved secret values from all outputs, histories, and logs
  (`redact_secrets`).
"""
from __future__ import annotations

import logging
import re
from typing import Any, Callable, Iterable
from urllib.parse import urlparse

from app.core.vault import MemoryVault

logger = logging.getLogger(__name__)

SECRET_PLACEHOLDER_RE = re.compile(r"<secret:([a-zA-Z0-9_.\-]+)>")
REDACTED_TOKEN = "[REDACTED_SECRET]"

_INTERACTIVE_AX_ROLES = frozenset({
    "button",
    "link",
    "textbox",
    "searchbox",
    "combobox",
    "checkbox",
    "radio",
    "menuitem",
    "menuitemcheckbox",
    "menuitemradio",
    "tab",
    "switch",
    "slider",
    "spinbutton",
    "option",
    "listbox",
})


def redact_secrets(text: str, secret_values: Iterable[str]) -> str:
    """Redact all occurrences of resolved secret values from `text`."""
    if not text:
        return text
    out = str(text)
    # Replace longest secrets first to avoid partial-match leaks
    unique = sorted({str(s) for s in secret_values if s}, key=len, reverse=True)
    for secret in unique:
        out = out.replace(secret, REDACTED_TOKEN)
    return out


def redact_structure(obj: Any, secret_values: Iterable[str]) -> Any:
    """Recursively redact secret values in strings, dicts, lists, and tuples."""
    secrets_list = [str(s) for s in secret_values if s]
    if not secrets_list:
        return obj
    if isinstance(obj, str):
        return redact_secrets(obj, secrets_list)
    if isinstance(obj, list):
        return [redact_structure(item, secrets_list) for item in obj]
    if isinstance(obj, tuple):
        return tuple(redact_structure(item, secrets_list) for item in obj)
    if isinstance(obj, dict):
        return {k: redact_structure(v, secrets_list) for k, v in obj.items()}
    return obj


def _extract_secret_name(placeholder: str) -> str:
    raw = str(placeholder or "").strip()
    m = SECRET_PLACEHOLDER_RE.fullmatch(raw)
    if m:
        return m.group(1)
    # Also accept bare secret name if caller passed it directly
    if re.fullmatch(r"[a-zA-Z0-9_.\-]+", raw):
        return raw
    raise ValueError(f"Invalid secret placeholder format: {placeholder!r}")


def _hostname_matches_allowlist(hostname: str, allowed_domains: Iterable[str]) -> bool:
    host = (hostname or "").strip().lower()
    if not host:
        return False
    for entry in allowed_domains:
        pattern = str(entry or "").strip().lower()
        if not pattern:
            continue
        if pattern.startswith("*."):
            base = pattern[2:]
            if host == base or host.endswith(f".{base}"):
                return True
        elif host == pattern:
            return True
    return False


def _default_vault_lookup(secret_name: str) -> dict[str, Any] | None:
    """Default lookup checking MemoryVault unlocked state and optional in-memory secret store."""
    vault = MemoryVault.get_instance()
    if not vault.is_unlocked():
        return None
    secrets_map = getattr(vault, "_secrets", None)
    if isinstance(secrets_map, dict):
        return secrets_map.get(secret_name)
    return None


def resolve_scoped_secret(
    placeholder: str,
    current_url: str,
    vault_lookup: Callable[[str], Any] | dict[str, Any] | None = None,
) -> str:
    """Resolve `<secret:name>` only if `current_url`'s hostname matches its domain allowlist.

    Raises `PermissionError` if the secret is missing, vault is locked, has no allowlisted
    domains, or `current_url`'s hostname does not match the allowlist.
    """
    secret_name = _extract_secret_name(placeholder)

    parsed = urlparse(str(current_url or ""))
    hostname = (parsed.hostname or "").lower()
    if not hostname:
        raise PermissionError(
            f"Refused to inject secret '{secret_name}': current URL has no valid hostname."
        )

    entry: Any = None
    if callable(vault_lookup):
        entry = vault_lookup(secret_name)
    elif isinstance(vault_lookup, dict):
        entry = vault_lookup.get(secret_name)
    else:
        entry = _default_vault_lookup(secret_name)

    if entry is None:
        raise PermissionError(
            f"Secret '{secret_name}' is unavailable or vault is locked."
        )

    if isinstance(entry, dict):
        secret_val = entry.get("value") or entry.get("secret")
        allowed = (
            entry.get("allowed_domains")
            or entry.get("domains")
            or entry.get("allowlist")
            or ([] if not entry.get("domain") else [entry.get("domain")])
        )
    else:
        secret_val = getattr(entry, "value", None) or getattr(entry, "secret", None)
        allowed = getattr(entry, "allowed_domains", None) or getattr(entry, "domains", None) or []

    if isinstance(allowed, str):
        allowed = [allowed]

    if not allowed or not _hostname_matches_allowlist(hostname, allowed):
        raise PermissionError(
            f"Refused to inject secret '{secret_name}': domain '{hostname}' is not in allowlist."
        )

    if not isinstance(secret_val, str) or not secret_val:
        raise PermissionError(f"Secret '{secret_name}' has an empty or invalid value.")

    return secret_val


def inject_scoped_secrets(
    text: str,
    current_url: str,
    vault_lookup: Callable[[str], Any] | dict[str, Any] | None = None,
) -> tuple[str, list[str]]:
    """Resolve all `<secret:name>` placeholders in `text` for `current_url`.

    Returns `(resolved_text, resolved_secret_values)` so callers can type `resolved_text`
    and immediately redact `resolved_secret_values` from all logs/results/history.
    """
    if not text or "<secret:" not in text:
        return (text, [])

    resolved_values: list[str] = []

    def _replace(match: re.Match[str]) -> str:
        placeholder = match.group(0)
        val = resolve_scoped_secret(placeholder, current_url, vault_lookup)
        resolved_values.append(val)
        return val

    resolved_text = SECRET_PLACEHOLDER_RE.sub(_replace, text)
    return (resolved_text, resolved_values)


class BrowserAgent:
    """Playwright/CDP-backed DOM & Accessibility-Tree Browser Automation Agent."""

    def __init__(
        self,
        *,
        page: Any | None = None,
        cdp_url: str | None = None,
        headless: bool = True,
        vault_lookup: Callable[[str], Any] | dict[str, Any] | None = None,
    ) -> None:
        self._page = page
        self._cdp_url = cdp_url
        self._headless = headless
        self.vault_lookup = vault_lookup
        self._playwright: Any | None = None
        self._browser: Any | None = None
        self._node_map: dict[int, dict[str, Any]] = {}
        self._resolved_secrets_seen: list[str] = []

    async def _ensure_page(self) -> tuple[Any | None, str | None]:
        """Lazily attach or launch a Playwright page, returning `(page, error_message)`."""
        if self._page is not None:
            return (self._page, None)

        try:
            from playwright.async_api import async_playwright
        except ImportError:
            return (
                None,
                "Playwright is not installed in this environment. Install `playwright` or fall back to Win32 UIA / Vision GUI.",
            )

        try:
            self._playwright = await async_playwright().start()
            if self._cdp_url:
                self._browser = await self._playwright.chromium.connect_over_cdp(self._cdp_url)
                contexts = self._browser.contexts
                if contexts and contexts[0].pages:
                    self._page = contexts[0].pages[0]
                else:
                    ctx = contexts[0] if contexts else await self._browser.new_context()
                    self._page = await ctx.new_page()
            else:
                self._browser = await self._playwright.chromium.launch(headless=self._headless)
                self._page = await self._browser.new_page()
            return (self._page, None)
        except Exception as exc:
            return (
                None,
                f"Browser unavailable ({type(exc).__name__}): {exc}. Fall back to Win32 UIA / Vision GUI.",
            )

    @staticmethod
    def _unavailable_response(error: str) -> dict[str, Any]:
        return {
            "ok": False,
            "available": False,
            "error": error,
            "fallback_recommended": "win32_uia",
        }

    async def navigate(
        self,
        url: str,
        wait_until: str = "domcontentloaded",
        timeout_ms: int = 15000,
    ) -> dict[str, Any]:
        parsed = urlparse(str(url or ""))
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return {"ok": False, "error": "Only valid HTTP/HTTPS URLs are allowed."}

        page, err = await self._ensure_page()
        if page is None:
            return self._unavailable_response(err or "Browser unavailable")

        await page.goto(url, wait_until=wait_until, timeout=timeout_ms)
        title = ""
        try:
            title = await page.title()
        except Exception:
            pass
        return {
            "ok": True,
            "action": "navigate",
            "url": getattr(page, "url", url),
            "title": title,
        }

    def _flatten_ax_tree(
        self,
        node: dict[str, Any] | None,
        out: list[dict[str, Any]],
        max_nodes: int,
    ) -> None:
        if not isinstance(node, dict) or len(out) >= max_nodes:
            return

        role = str(node.get("role") or "").lower()
        name = str(node.get("name") or "").strip()
        value = node.get("value")
        is_interactive = role in _INTERACTIVE_AX_ROLES or bool(node.get("focused"))

        if is_interactive and (name or role in {"textbox", "searchbox", "combobox"}):
            nid = len(out)
            entry: dict[str, Any] = {
                "node_id": nid,
                "role": role,
                "name": name[:120],
            }
            if value is not None and str(value) != "":
                entry["value"] = redact_secrets(str(value)[:80], self._resolved_secrets_seen)
            if node.get("selector"):
                entry["selector"] = str(node["selector"])
            if node.get("bbox"):
                entry["bbox"] = node["bbox"]
            out.append(entry)

        for child in node.get("children") or []:
            if len(out) >= max_nodes:
                break
            self._flatten_ax_tree(child, out, max_nodes)

    async def ax_snapshot(self, max_nodes: int = 120) -> dict[str, Any]:
        page, err = await self._ensure_page()
        if page is None:
            return self._unavailable_response(err or "Browser unavailable")

        nodes: list[dict[str, Any]] = []
        ax_root = None
        accessibility = getattr(page, "accessibility", None)
        if accessibility is not None:
            try:
                ax_root = await accessibility.snapshot(interesting_only=True)
            except Exception:
                ax_root = None

        if isinstance(ax_root, dict):
            self._flatten_ax_tree(ax_root, nodes, max_nodes)
        elif hasattr(page, "evaluate"):
            # Fallback DOM interactive-element extraction
            try:
                raw_dom = await page.evaluate(
                    """(limit) => {
                        const els = Array.from(document.querySelectorAll(
                            'a, button, input, select, textarea, [role="button"], [role="link"], [role="textbox"]'
                        )).slice(0, limit);
                        return els.map((el, i) => {
                            const r = el.getBoundingClientRect();
                            const role = el.getAttribute('role') || el.tagName.toLowerCase();
                            const name = el.getAttribute('aria-label') || el.innerText || el.placeholder || el.name || '';
                            return {
                                role: role,
                                name: name.trim().slice(0, 120),
                                value: el.type === 'password' ? '' : (el.value || ''),
                                bbox: [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)]
                            };
                        });
                    }""",
                    max_nodes,
                )
                if isinstance(raw_dom, list):
                    for idx, item in enumerate(raw_dom[:max_nodes]):
                        if isinstance(item, dict):
                            nodes.append({
                                "node_id": idx,
                                "role": str(item.get("role") or "unknown").lower(),
                                "name": str(item.get("name") or "")[:120],
                                **({"bbox": item["bbox"]} if item.get("bbox") else {}),
                            })
            except Exception:
                pass

        self._node_map = {n["node_id"]: n for n in nodes}
        title = ""
        try:
            title = await page.title()
        except Exception:
            pass

        return {
            "ok": True,
            "action": "ax_snapshot",
            "url": getattr(page, "url", ""),
            "title": title,
            "node_count": len(nodes),
            "nodes": nodes,
        }

    async def _locate_node(self, page: Any, node: dict[str, Any]) -> Any:
        selector = node.get("selector")
        if selector and hasattr(page, "locator"):
            return page.locator(selector).first
        role = node.get("role")
        name = node.get("name")
        if role and hasattr(page, "get_by_role"):
            if name:
                return page.get_by_role(role, name=name).first
            return page.get_by_role(role).first
        if name and hasattr(page, "get_by_text"):
            return page.get_by_text(name).first
        return None

    async def click_node(self, node_id: int) -> dict[str, Any]:
        page, err = await self._ensure_page()
        if page is None:
            return self._unavailable_response(err or "Browser unavailable")

        node = self._node_map.get(int(node_id))
        if node is None:
            return {
                "ok": False,
                "error": f"Unknown node_id {node_id}. Call browser.ax_snapshot first.",
            }

        locator = await self._locate_node(page, node)
        if locator is not None and hasattr(locator, "click"):
            await locator.click()
        elif isinstance(node.get("bbox"), (list, tuple)) and len(node["bbox"]) == 4:
            x, y, w, h = node["bbox"]
            await page.mouse.click(x + w / 2, y + h / 2)
        else:
            return {"ok": False, "error": f"Cannot locate clickable target for node_id {node_id}"}

        return {
            "ok": True,
            "action": "click_node",
            "node_id": int(node_id),
            "role": node.get("role"),
            "name": node.get("name"),
            "url": getattr(page, "url", ""),
        }

    async def type_node(
        self,
        node_id: int,
        text: str,
        *,
        clear_first: bool = True,
        press_enter: bool = False,
        vault_lookup: Callable[[str], Any] | dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        page, err = await self._ensure_page()
        if page is None:
            return self._unavailable_response(err or "Browser unavailable")

        node = self._node_map.get(int(node_id))
        if node is None:
            return {
                "ok": False,
                "error": f"Unknown node_id {node_id}. Call browser.ax_snapshot first.",
            }

        current_url = str(getattr(page, "url", "") or "")
        lookup = vault_lookup if vault_lookup is not None else self.vault_lookup

        # Domain-scoped secret injection: raises PermissionError if domain is not allowlisted
        resolved_text, secret_values = inject_scoped_secrets(text, current_url, lookup)
        if secret_values:
            self._resolved_secrets_seen.extend(secret_values)

        redacted_preview = redact_secrets(resolved_text, secret_values)

        locator = await self._locate_node(page, node)
        if locator is not None:
            if clear_first and hasattr(locator, "fill"):
                await locator.fill(resolved_text)
            elif hasattr(locator, "click"):
                await locator.click()
                await page.keyboard.type(resolved_text)
            else:
                await page.keyboard.type(resolved_text)
        elif isinstance(node.get("bbox"), (list, tuple)) and len(node["bbox"]) == 4:
            x, y, w, h = node["bbox"]
            await page.mouse.click(x + w / 2, y + h / 2)
            await page.keyboard.type(resolved_text)
        else:
            return {"ok": False, "error": f"Cannot locate input target for node_id {node_id}"}

        if press_enter and hasattr(page, "keyboard"):
            await page.keyboard.press("Enter")

        logger.info(
            "browser.type_node node_id=%s url=%s text=%s",
            node_id,
            current_url,
            redacted_preview,
        )

        return {
            "ok": True,
            "action": "type_node",
            "node_id": int(node_id),
            "typed": redacted_preview,
            "secrets_injected": len(secret_values),
            "url": current_url,
        }

    async def wait_idle(self, quiet_ms: int = 300, timeout_ms: int = 5000) -> dict[str, Any]:
        page, err = await self._ensure_page()
        if page is None:
            return self._unavailable_response(err or "Browser unavailable")

        script = """({ quietMs, timeoutMs }) => new Promise((resolve) => {
            let timer = null;
            const done = (timedOut) => {
                if (observer) observer.disconnect();
                resolve({ idle: !timedOut, timedOut });
            };
            const reset = () => {
                if (timer) clearTimeout(timer);
                timer = setTimeout(() => done(false), quietMs);
            };
            const observer = new MutationObserver(reset);
            const target = document.body || document.documentElement;
            if (target) {
                observer.observe(target, { childList: true, subtree: true, attributes: true });
            }
            reset();
            setTimeout(() => done(true), timeoutMs);
        })"""

        res = await page.evaluate(script, {"quietMs": int(quiet_ms), "timeoutMs": int(timeout_ms)})
        idle = bool(res.get("idle", True)) if isinstance(res, dict) else True
        return {
            "ok": True,
            "action": "wait_idle",
            "idle": idle,
            "url": getattr(page, "url", ""),
        }

    async def close(self) -> None:
        if self._browser is not None:
            try:
                await self._browser.close()
            except Exception:
                pass
            self._browser = None
        if self._playwright is not None:
            try:
                await self._playwright.stop()
            except Exception:
                pass
            self._playwright = None
        self._page = None
        self._node_map.clear()
        self._resolved_secrets_seen.clear()
