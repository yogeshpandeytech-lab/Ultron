from __future__ import annotations

from urllib.parse import urlparse

from app.nexus.domain.actions import NexusAction
from app.nexus.domain.enums import NexusRisk

from .registry import NexusCommandRegistry



# Apps with both a desktop program and a website. Keys are lower-case names the owner may say.
WEB_VERSIONS: dict[str, str] = {
    "whatsapp": "https://web.whatsapp.com",
    "chatgpt": "https://chatgpt.com",
    "telegram": "https://web.telegram.org",
    "spotify": "https://open.spotify.com",
    "teams": "https://teams.microsoft.com",
    "microsoft teams": "https://teams.microsoft.com",
    "slack": "https://app.slack.com",
    "discord": "https://discord.com/app",
    "notion": "https://www.notion.so",
    "outlook": "https://outlook.office.com",
    "zoom": "https://app.zoom.us",
    "skype": "https://web.skype.com",
}


def web_version_of(app_name: str) -> str:
    """The website of an app that also has a desktop program, or "" for desktop-only apps."""
    name = (app_name or "").strip().lower().removesuffix(".exe")
    return WEB_VERSIONS.get(name, "")


class NexusPolicyError(ValueError):
    pass


# Single Source of Truth for Nexus Action Risk Policies:
# action_name -> (NexusRisk, requires_confirmation, requires_screenshot)
ACTION_POLICY_TIERS: dict[str, tuple[NexusRisk, bool, bool]] = {
    # System operations
    "system.screenshot": (NexusRisk.SAFE, False, False),
    "system.volume": (NexusRisk.SAFE, False, False),
    "system.brightness": (NexusRisk.SAFE, False, False),
    "system.battery": (NexusRisk.SAFE, False, False),
    "system.lock": (NexusRisk.SENSITIVE, True, False),
    "system.shell_exec": (NexusRisk.SENSITIVE, True, False),
    "code.exec": (NexusRisk.SENSITIVE, True, False),
    # Hands work to Claude Code: always asks the user first.
    "claude.delegate": (NexusRisk.DANGEROUS, True, False),
    "recipe.system_report_teams": (NexusRisk.DANGEROUS, True, False),
    # Clipboard
    "clipboard.get": (NexusRisk.SAFE, False, False),
    "clipboard.set": (NexusRisk.SAFE, False, False),
    # Application control
    "app.open": (NexusRisk.SAFE, False, False),
    "app.close": (NexusRisk.SENSITIVE, True, True),
    # Win32 Input / GUI automation
    "input.mouse_click": (NexusRisk.SAFE, False, True),
    "input.mouse_move": (NexusRisk.SAFE, False, True),
    "input.type_text": (NexusRisk.SAFE, False, True),
    "input.key_press": (NexusRisk.SAFE, False, True),
    "input.scroll": (NexusRisk.SAFE, False, True),
    # Non-hijacking Windows Background & UIA automation (Freefall-inspired)
    "background.click": (NexusRisk.SAFE, False, False),
    "background.type": (NexusRisk.SAFE, False, False),
    "background.scroll": (NexusRisk.SAFE, False, False),
    "uia.invoke": (NexusRisk.SAFE, False, False),
    "ui.step": (NexusRisk.SAFE, False, False),
    "screen.read": (NexusRisk.SAFE, False, False),
    "ui.click_named": (NexusRisk.SAFE, False, False),
    "media.control": (NexusRisk.SAFE, False, False),
    "recipe.laptop_watch": (NexusRisk.SAFE, False, False),
    "recipe.notepad_note": (NexusRisk.SAFE, False, False),
    "screen.capture_private": (NexusRisk.SAFE, False, False),
    # Web & Browser
    "web.search": (NexusRisk.SAFE, False, False),
    "web.fetch": (NexusRisk.SAFE, False, False),
    "web.search_agent": (NexusRisk.SAFE, False, False),
    "browser.open_url": (NexusRisk.SAFE, False, False),
    "browser.navigate": (NexusRisk.SAFE, False, False),
    "browser.ax_snapshot": (NexusRisk.SAFE, False, False),
    "browser.click_node": (NexusRisk.SAFE, False, False),
    # Google (services/google_tools.py): reading is safe; sending and changing need approval.
    "connector.gmail.search": (NexusRisk.SAFE, False, False),
    "connector.gmail.read": (NexusRisk.SAFE, False, False),
    "connector.gmail.draft": (NexusRisk.SAFE, False, False),
    "connector.gmail.send": (NexusRisk.SENSITIVE, True, False),
    "connector.gcalendar.events": (NexusRisk.SAFE, False, False),
    "connector.gcalendar.create": (NexusRisk.SENSITIVE, True, False),
    "connector.drive.search": (NexusRisk.SAFE, False, False),
    "connector.docs.read": (NexusRisk.SAFE, False, False),
    "connector.sheets.read": (NexusRisk.SAFE, False, False),
    "connector.contacts.search": (NexusRisk.SAFE, False, False),
    "connector.tasks.list": (NexusRisk.SAFE, False, False),
    "connector.tasks.add": (NexusRisk.SENSITIVE, True, False),
    "connector.google.find_api": (NexusRisk.SAFE, False, False),
    "connector.google.read": (NexusRisk.SAFE, False, False),
    "connector.google.change": (NexusRisk.SENSITIVE, True, False),
    "email.send": (NexusRisk.SENSITIVE, True, False),
    "contacts.lookup": (NexusRisk.SAFE, False, False),
    "contacts.send_greeting": (NexusRisk.SENSITIVE, True, False),
    "browser.type_node": (NexusRisk.SAFE, False, False),
    "browser.wait_idle": (NexusRisk.SAFE, False, False),
    # File operations
    "file.read": (NexusRisk.SAFE, False, False),
    "file.create": (NexusRisk.SENSITIVE, True, False),
    "file.write": (NexusRisk.SENSITIVE, True, False),
    "file.delete": (NexusRisk.DANGEROUS, True, True),
    # A2A Specialist Swarm
    "swarm.delegate": (NexusRisk.SAFE, False, False),
    # Self-navigation & visual guide inside ULTRON
    "ui.navigate": (NexusRisk.SAFE, False, False),
    "ui.guide": (NexusRisk.SAFE, False, False),
}


def get_action_policy(action_name: str) -> tuple[NexusRisk, bool, bool]:
    """Single Source of Truth: Returns (risk, requires_confirmation, requires_screenshot) for any action."""
    if action_name in ACTION_POLICY_TIERS:
        return ACTION_POLICY_TIERS[action_name]
    if action_name.startswith("mcp__"):
        try:
            from app.services.mcp_manager import get_mcp_manager

            tool = get_mcp_manager().get_tool(action_name)
            if tool is not None:
                risk_map = {
                    "low": NexusRisk.SAFE,
                    "medium": NexusRisk.SENSITIVE,
                    "high": NexusRisk.DANGEROUS,
                }
                return risk_map.get(tool.risk_tier, NexusRisk.DANGEROUS), bool(tool.requires_confirmation), False
        except Exception:
            pass
        return (NexusRisk.DANGEROUS, True, False)
    return (NexusRisk.SAFE, False, False)


class NexusPolicyService:

    def __init__(
        self,
        registry: NexusCommandRegistry,
    ) -> None:

        self.registry = registry

    def validate(
        self,
        action: NexusAction,
    ) -> NexusAction:

        if self.registry.exists(action.action):
            metadata = self.registry.get(action.action)
        elif action.action.startswith("mcp__"):
            self.registry.sync_mcp_tools()
            metadata = self.registry.get(action.action)
        else:
            metadata = self.registry.get(action.action)

        action.risk = NexusRisk(
            metadata["risk"]
        )

        action.requires_confirmation = bool(
            metadata["requires_confirmation"]
        )

        action.requires_screenshot = bool(
            metadata["requires_screenshot"]
        )

        self._validate_parameters(action)

        return action

    def _validate_parameters(
        self,
        action: NexusAction,
    ) -> None:

        params = action.parameters

        # ====================================================
        # SYSTEM OPERATIONS
        # ====================================================

        if action.action == "system.shell_exec":
            cmd = params.get("command")
            if not isinstance(cmd, str) or not cmd.strip():
                raise NexusPolicyError("system.shell_exec requires a non-empty command")

        elif action.action == "system.volume":
            level = params.get("level")
            if isinstance(level, str) and level.strip().rstrip("%").isdigit():
                level = int(level.strip().rstrip("%"))
            if isinstance(level, (int, float)) and not isinstance(level, bool):
                params["level"] = max(0, min(100, int(level)))
                params.setdefault("action", "set")
            act = params.get("action", "toggle_mute")
            if not isinstance(act, str):
                raise NexusPolicyError("system.volume action must be a string")
            if act.lower() == "set" and not isinstance(params.get("level"), int):
                raise NexusPolicyError("system.volume 'set' requires a level between 0 and 100")

        # ====================================================
        # APP OPEN
        # ====================================================

        if action.action == "app.open":

            app = params.get("app") or params.get("app_name") or params.get("name")

            if not isinstance(app, str) or not app.strip():
                raise NexusPolicyError(
                    "app.open requires a valid app name"
                )

            params["app"] = app.strip()

            if len(params["app"]) > 100:
                raise NexusPolicyError(
                    "Application name is too long"
                )

            # Apps that also run in a browser: the desktop opens the installed app first and this
            # website only when the app is not installed (owner's rule: desktop first, then web).
            web = web_version_of(params["app"])
            if web and not params.get("web_url"):
                params["web_url"] = web

        # ====================================================
        # APP CLOSE
        # ====================================================

        elif action.action == "app.close":

            app = params.get("app") or params.get("app_name") or params.get("name")

            if not isinstance(app, str) or not app.strip():
                raise NexusPolicyError(
                    "app.close requires a valid app name"
                )

            params["app"] = app.strip()

        # ====================================================
        # MOUSE CLICK
        # ====================================================

        elif action.action == "input.mouse_click":

            self._validate_coordinates(params)

        # ====================================================
        # MOUSE MOVE
        # ====================================================

        elif action.action == "input.mouse_move":

            self._validate_coordinates(params)

        # ====================================================
        # TYPE TEXT
        # ====================================================

        elif action.action == "input.type_text":

            text = params.get("text")

            if not isinstance(text, str):
                raise NexusPolicyError(
                    "input.type_text requires text"
                )

            if not text:
                raise NexusPolicyError(
                    "input.type_text cannot be empty"
                )

            if len(text) > 4000:
                raise NexusPolicyError(
                    "input.type_text is limited to 4000 characters"
                )

        # ====================================================
        # KEY PRESS
        # ====================================================

        elif action.action == "input.key_press":

            key = params.get("key")

            if not isinstance(key, str) or not key.strip():
                raise NexusPolicyError(
                    "input.key_press requires a key"
                )

            if len(key) > 50:
                raise NexusPolicyError(
                    "Keyboard key value is too long"
                )

        # ====================================================
        # SCROLL
        # ====================================================

        elif action.action == "input.scroll":
            # The catalog describes scroll as direction + amount; the desktop takes deltas.
            if "delta_y" not in params and "delta_x" not in params:
                try:
                    amount = max(1, min(30, abs(int(params.get("amount") or 3))))
                except (TypeError, ValueError):
                    amount = 3
                direction = str(params.get("direction") or "down").lower()
                params["delta_y"] = {"up": amount, "down": -amount}.get(direction, 0)
                params["delta_x"] = {"right": amount, "left": -amount}.get(direction, 0)
            dy = params.get("delta_y", 0)
            dx = params.get("delta_x", 0)
            if not isinstance(dy, int) or not isinstance(dx, int):
                raise NexusPolicyError("input.scroll delta_x and delta_y must be integers")

        # ====================================================
        # WEB SEARCH
        # ====================================================

        elif action.action == "web.search":
            query = params.get("query")
            if not isinstance(query, str) or not query.strip():
                raise NexusPolicyError("web.search requires a non-empty query parameter")

        # ====================================================
        # WEB FETCH
        # ====================================================

        elif action.action == "web.fetch":
            url = params.get("url")
            if not isinstance(url, str) or not url.strip():
                raise NexusPolicyError("web.fetch requires a URL parameter")
            parsed = urlparse(url)
            if parsed.scheme not in {"http", "https"}:
                raise NexusPolicyError("web.fetch only supports HTTP and HTTPS URLs")

        # ====================================================
        # BROWSER URL
        # ====================================================

        elif action.action in {"browser.open_url", "browser.navigate"}:

            url = params.get("url")

            if not isinstance(url, str):
                raise NexusPolicyError(
                    f"{action.action} requires a URL"
                )

            parsed = urlparse(url)

            if parsed.scheme not in {
                "http",
                "https",
            }:
                raise NexusPolicyError(
                    "Only HTTP/HTTPS URLs are allowed"
                )

            if not parsed.netloc:
                raise NexusPolicyError(
                    "Invalid browser URL"
                )

        elif action.action == "browser.click_node":
            node_id = params.get("node_id")
            if not isinstance(node_id, int) or isinstance(node_id, bool) or node_id < 0:
                raise NexusPolicyError("browser.click_node requires a non-negative integer node_id")

        elif action.action == "browser.type_node":
            node_id = params.get("node_id")
            text = params.get("text")
            if not isinstance(node_id, int) or isinstance(node_id, bool) or node_id < 0:
                raise NexusPolicyError("browser.type_node requires a non-negative integer node_id")
            if not isinstance(text, str) or not text:
                raise NexusPolicyError("browser.type_node requires non-empty text")

        elif action.action == "email.send":
            to_addr = str(params.get("to") or "").strip()
            subject = str(params.get("subject") or "").strip()
            body = str(params.get("body") or "").strip()
            if "@" not in to_addr or "." not in to_addr.split("@", 1)[-1]:
                raise NexusPolicyError("email.send requires a valid 'to' email address")
            if not subject or not body:
                raise NexusPolicyError("email.send requires non-empty 'subject' and 'body'")

        elif action.action == "contacts.send_greeting":
            has_ref = bool(str(params.get("contact_name") or "").strip() or params.get("contact_id") is not None)
            if not has_ref:
                raise NexusPolicyError("contacts.send_greeting requires 'contact_name' or 'contact_id'")

        # ====================================================
        # FILE OPERATIONS
        # ====================================================

        elif action.action in {
            "file.read",
            "file.create",
            "file.write",
            "file.delete",
        }:

            path = params.get("path")

            if not isinstance(path, str):
                raise NexusPolicyError(
                    f"{action.action} requires a path"
                )

            if not path.strip():
                raise NexusPolicyError(
                    f"{action.action} requires a non-empty path"
                )

            if len(path) > 1000:
                raise NexusPolicyError(
                    "File path is too long"
                )

    @staticmethod
    def _validate_coordinates(
        params: dict,
    ) -> None:

        x = params.get("x")
        y = params.get("y")

        if not isinstance(x, int):
            raise NexusPolicyError(
                "x must be an integer"
            )

        if not isinstance(y, int):
            raise NexusPolicyError(
                "y must be an integer"
            )

        # Conservative bounds.
        if x < 0 or x > 20000:
            raise NexusPolicyError(
                "x coordinate is out of bounds"
            )

        if y < 0 or y > 20000:
            raise NexusPolicyError(
                "y coordinate is out of bounds"
            )
