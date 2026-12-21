"""Subscribe to the YouTube channel open in the user's own browser, without a model in the loop.

YouTube names the button "Subscribe to <channel>.", so the page itself says whose button it is.
The result is only reported as done when the page shows the subscribed state afterwards.
"""

from __future__ import annotations

import difflib
import logging
import re
import time
from typing import Any

logger = logging.getLogger(__name__)

_BROWSERS = {"chrome.exe", "msedge.exe", "brave.exe"}
_BUTTON = re.compile(r"^subscribe to (?P<channel>.+?)\.?$", re.IGNORECASE)
_SUBSCRIBED = re.compile(r"^(?:subscribed|unsubscribe)\b|notification setting for", re.IGNORECASE)


def _key(name: str) -> str:
    return re.sub(r"[\W_]+", "", (name or "").casefold())


def _alike(a: str, b: str) -> bool:
    """Close enough for a name that went through speech-to-text."""
    x, y = _key(a), _key(b)
    return bool(x and y) and (x == y or difflib.SequenceMatcher(None, x, y).ratio() >= 0.7)


def choose(names: list[str], title: str, wanted: str = "") -> tuple[str, str]:
    """Decide from control names: ("press", button name), ("already", ""), ("wait", "") or ("ask", reason)."""
    buttons = list(dict.fromkeys(n for n in names if _BUTTON.match(n)))
    channels = {n: _BUTTON.match(n).group("channel") for n in buttons}
    page = re.sub(r"^\(\d+\)\s*", "", title.split(" - YouTube")[0]).strip()
    subscribed = any(_SUBSCRIBED.search(n) for n in names)
    # A channel page can also show buttons for channels it recommends: the page title says which one is meant.
    own = [n for n in buttons if _key(channels[n]) == _key(page)]
    if not own and not subscribed and len(buttons) == 1:
        own = buttons
    if wanted:
        named = [n for n in buttons if _alike(channels[n], wanted)]
        if len(named) == 1:
            return "press", named[0]
        if own:
            return "ask", f"The open page is '{channels[own[0]]}', not '{wanted}'."
        if subscribed and not _alike(page, wanted):
            return "ask", f"The open page is '{page}', not '{wanted}'."
    if len(own) == 1:
        return "press", own[0]
    if subscribed:
        return "already", ""
    if buttons:
        return "ask", "Several channels are on this page: " + ", ".join(list(channels.values())[:5]) + "."
    return "wait", ""


def subscribe_open_channel(channel: str = "", timeout_s: float = 20.0) -> dict[str, Any]:
    import comtypes

    from app.core.owner_privacy import is_denied
    from app.nexus.infrastructure.situation import list_windows
    from app.nexus.infrastructure.windows_ui_step import _press, _Window

    windows = [
        w for w in list_windows(limit=40)
        if w["process"].lower() in _BROWSERS and " - YouTube" in w["title"] and not is_denied(w["title"], w["process"])
    ]
    if not windows:
        return {"ok": False, "reason": "No YouTube page is in front in the browser. Open the channel first, then say it again."}
    window = windows[0]
    comtypes.CoInitialize()  # this runs in a worker thread
    try:
        win = _Window(window["hwnd"])
        deadline = time.monotonic() + timeout_s
        while True:  # Chrome builds the page's control list only once somebody asks for it
            controls = [c for c in win.scan() if c.kind == "Button" and c.name]
            verdict, detail = choose([c.name for c in controls], window["title"], channel)
            if verdict != "wait" or time.monotonic() >= deadline:
                break
            time.sleep(0.4)
        if verdict == "already":
            return {"ok": True, "verified": True, "summary": "This channel is already subscribed. Nothing was pressed."}
        if verdict == "ask":
            return {"ok": False, "reason": detail + " Nothing was pressed."}
        if verdict == "wait":
            return {"ok": False, "reason": "The Subscribe button is not on this YouTube page. Nothing was pressed."}

        name = _BUTTON.match(detail).group("channel")
        button = next(c for c in controls if c.name == detail)
        if not _press(win, button, "click"):
            return {"ok": False, "reason": "The Subscribe button could not be pressed."}
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            time.sleep(0.5)
            names = [c.name for c in win.scan() if c.name]
            if detail not in names and any(_SUBSCRIBED.search(n) for n in names):
                return {"ok": True, "verified": True, "summary": f"Subscribed to {name}."}
        return {
            "ok": False, "verified": False,
            "reason": f"Pressed Subscribe for {name}, but the page does not show it as subscribed. Is YouTube signed in?",
        }
    except Exception as exc:
        logger.warning("youtube subscribe failed: %s", type(exc).__name__)
        return {"ok": False, "reason": "Windows could not read the browser page."}
    finally:
        comtypes.CoUninitialize()
