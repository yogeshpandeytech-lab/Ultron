"""One dependable screen step, done the way a UI test does it: find, wait, act, check.

    1. Find the control by its visible name (not by pixel position).
    2. Wait until it exists, is on screen and is enabled.
    3. Act on it once, without moving the user's cursor.
    4. Wait for proof that it worked: the box holds the text, the switch flipped,
       or the expected words appeared. Without proof the step is reported as failed
       or "not checked", never as done.

When a step fails, the answer says which of the four stages failed and which controls
are on screen, so the planner can correct itself instead of guessing.
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any

from app.nexus.infrastructure.windows_background import (
    _is_win32,
    _label,
    _private_refusal,
    find_target_binding,
)

logger = logging.getLogger(__name__)

DO = ("click", "type", "check", "uncheck", "select", "read", "wait")
MAX_WAIT_S = 30.0

# A loose match must never land on one of these: "Sen" is not permission to press "Send".
_NEEDS_EXACT_NAME = (
    r"^\s*(send|reply|post|publish|submit|pay|buy|order|delete|remove|erase|uninstall|format|reset|"
    r"sign out|log ?out|shut ?down|restart|bhej\w*|hata\w*)\b"
)

# UI Automation ids. The native (COM) interface is used because the .NET one cannot see classic Win32 controls.
_KINDS = {
    50000: "Button", 50002: "CheckBox", 50003: "ComboBox", 50004: "Edit", 50005: "Hyperlink", 50007: "ListItem",
    50011: "MenuItem", 50013: "RadioButton", 50019: "TabItem", 50020: "Text", 50024: "TreeItem", 50029: "DataItem",
    50030: "Document", 50031: "SplitButton",
}
_INVOKE, _VALUE, _EXPAND, _SELECT, _TEXT, _TOGGLE = 10000, 10002, 10005, 10010, 10014, 10015
_PATTERNS = {
    _INVOKE: "IUIAutomationInvokePattern", _VALUE: "IUIAutomationValuePattern",
    _EXPAND: "IUIAutomationExpandCollapsePattern", _SELECT: "IUIAutomationSelectionItemPattern",
    _TEXT: "IUIAutomationTextPattern", _TOGGLE: "IUIAutomationTogglePattern",
}
_CACHED_PROPS = (30003, 30005, 30010, 30011, 30019, 30022)  # type, name, enabled, automation id, password, offscreen
_SUBTREE = 7


class _Control:
    """One control as it was when the window was scanned; `el` is the live element."""

    __slots__ = ("el", "kind", "name", "automation_id", "enabled", "hidden", "password")

    def __init__(self, el: Any) -> None:
        self.el = el
        self.kind = _KINDS.get(el.CachedControlType, "")
        self.name = (el.CachedName or "").strip()
        self.automation_id = el.CachedAutomationId or ""
        self.enabled = bool(el.CachedIsEnabled)
        self.hidden = bool(el.CachedIsOffscreen)
        self.password = bool(el.CachedIsPassword)

    def label(self) -> str:
        return f"{self.kind}: {self.name}"


class _Window:
    """Reads one window's controls through native UI Automation."""

    def __init__(self, hwnd: int) -> None:
        import comtypes.client

        self.mod = comtypes.client.GetModule("UIAutomationCore.dll")
        self.uia = comtypes.client.CreateObject(
            "{ff48dba4-60ef-4201-aa87-54103eef594e}", interface=self.mod.IUIAutomation
        )
        try:  # a frozen app must not freeze ULTRON
            limits = self.uia.QueryInterface(self.mod.IUIAutomation2)
            limits.ConnectionTimeout = 3000
            limits.TransactionTimeout = 5000
        except Exception:
            pass
        self.hwnd = hwnd
        self.cache = self.uia.CreateCacheRequest()
        for prop in _CACHED_PROPS:
            self.cache.AddProperty(prop)

    def scan(self) -> list[_Control]:
        root = self.uia.ElementFromHandle(self.hwnd)
        found = root.FindAllBuildCache(_SUBTREE, self.uia.CreateTrueCondition(), self.cache)
        return [_Control(found.GetElement(i)) for i in range(found.Length)]

    def pattern(self, el: Any, pattern_id: int) -> Any | None:
        try:
            raw = el.GetCurrentPattern(pattern_id)
            return raw.QueryInterface(getattr(self.mod, _PATTERNS[pattern_id])) if raw else None
        except Exception:
            return None

    def value_of(self, el: Any) -> str:
        box = self.pattern(el, _VALUE)
        if box is not None:
            return box.CurrentValue or ""
        text = self.pattern(el, _TEXT)
        if text is not None:
            return text.DocumentRange.GetText(4000) or ""
        return el.CurrentName or ""

    def has_text(self, controls: list[_Control], needle: str) -> bool:
        wanted = needle.casefold()
        if any(wanted in c.name.casefold() for c in controls):
            return True
        for c in controls:
            if c.kind in ("Edit", "Document") and not c.password:
                try:
                    if wanted in self.value_of(c.el).casefold():
                        return True
                except Exception:
                    continue  # the control went away while it was being read
        return False


def _fail(stage: str, reason: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "stage": stage, "reason": reason, **extra}


def _same_text(a: str, b: str) -> bool:
    return a.replace("\r\n", "\n").replace("\r", "\n").rstrip() == b.replace("\r\n", "\n").replace("\r", "\n").rstrip()


def _once_each(controls: list[_Control]) -> list[_Control]:
    """Web pages often list one link twice (icon and text at the same spot): that is one control to a person."""
    seen: set[Any] = set()
    out = []
    for c in controls:
        try:
            r = c.el.CurrentBoundingRectangle
            key: Any = (c.name, c.kind, r.left, r.top, r.right, r.bottom)
        except Exception:
            key = id(c)
        if key not in seen:
            seen.add(key)
            out.append(c)
    return out


def _find(win: _Window, req: dict[str, Any]) -> tuple[_Control | None, dict[str, Any] | None]:
    """Wait for exactly one control that fits and is ready to use."""
    wanted = req["name"].casefold()
    who = req["name"] or req["automation_id"]
    deadline = time.monotonic() + req["timeout"]
    while True:
        everything = win.scan()
        usable = [c for c in everything if c.kind and c.kind != "Text" and c.name and not c.hidden]
        pool = [c for c in everything if c.kind.lower() == req["role"]] if req["role"] else usable
        if req["automation_id"]:
            hits = [c for c in everything if c.automation_id == req["automation_id"]]
        else:
            hits = [c for c in pool if c.name.casefold() == wanted]
            if not hits:
                hits = [c for c in pool if wanted in c.name.casefold()]
                if req["do"] not in ("read", "wait") and any(re.search(_NEEDS_EXACT_NAME, c.name, re.I) for c in hits):
                    return None, _fail(
                        "find",
                        "Only a loose match was found for a control that sends, deletes or pays. Give its exact name.",
                        controls=[c.name for c in hits[:5]],
                    )
        ready = [c for c in hits if c.enabled and not c.hidden]
        if len(ready) > 1:
            ready = _once_each(ready)
        if req["index"]:
            if req["index"] <= len(ready):
                return ready[req["index"] - 1], None
        elif len(ready) == 1:
            return ready[0], None
        if time.monotonic() >= deadline:
            break
        time.sleep(0.2)
    if len(ready) > 1 and not req["index"]:
        return None, _fail(
            "find",
            f"Several controls match '{who}'. Give role, a fuller name, or index (1, 2, ...).",
            controls=[c.label() for c in ready[:8]],
        )
    seen = list(dict.fromkeys(c.label() for c in usable))[:25]
    if hits and not ready:
        return None, _fail("wait", f"'{who}' is there but stayed disabled or hidden.", controls=seen)
    return None, _fail("find", f"No control named '{who}' appeared.", controls=seen)


def _press(win: _Window, control: _Control, do: str) -> str | None:
    """Press once with whatever the control supports; returns how, or None."""
    order = (_SELECT, _INVOKE, _TOGGLE, _EXPAND) if do == "select" else (_INVOKE, _SELECT, _TOGGLE, _EXPAND)
    verbs = {_SELECT: "Select", _INVOKE: "Invoke", _TOGGLE: "Toggle", _EXPAND: "Expand"}
    for pattern_id in order:
        pattern = win.pattern(control.el, pattern_id)
        if pattern is None:
            continue
        try:
            getattr(pattern, verbs[pattern_id])()
        except Exception as exc:
            # A press that opens a dialog can time out although it landed: never press twice, let the check decide.
            logger.info("ui.step press did not return cleanly: %s", type(exc).__name__)
        return verbs[pattern_id].lower()
    if do == "click" and win.pattern(control.el, _VALUE) is not None:
        # A text box (e.g. WhatsApp Web's "Search or start a new chat") has nothing to press: clicking it only
        # puts the cursor in it, which SetFocus does without moving the mouse.
        try:
            control.el.SetFocus()
            return "focus"
        except Exception as exc:
            logger.info("ui.step could not focus the box: %s", type(exc).__name__)
    return None


def _run(req: dict[str, Any]) -> dict[str, Any]:
    win = _Window(req["hwnd"])
    do, expect, expect_gone = req["do"], req["expect"], req["expect_gone"]
    control: _Control | None = None
    if req["name"] or req["automation_id"]:
        control, problem = _find(win, req)
        if problem:
            return problem
        if control.password:
            return _fail("act", "This is a password box. The user must fill it.", blocked="password")
    name = control.name if control else ""

    if do == "read":
        if control:
            return {"ok": True, "verified": True, "stage": "done", "name": name, "text": win.value_of(control.el)}
        names = list(dict.fromkeys(c.name for c in win.scan() if c.name))[:120]
        return {"ok": True, "verified": True, "stage": "done", "text": "\n".join(names)}

    was_there = bool(expect) and do != "wait" and win.has_text(win.scan(), expect)
    how = ""
    if do == "type":
        box = win.pattern(control.el, _VALUE)
        if box is None or box.CurrentIsReadOnly:
            return _fail("act", "Text cannot be set directly in this box. Use background.type or input.type_text.", name=name)
        box.SetValue(req["value"])
        how = "value"
    elif do in ("check", "uncheck"):
        switch = win.pattern(control.el, _TOGGLE)
        if switch is None:
            return _fail("act", "This control is not a switch.", name=name)
        if switch.CurrentToggleState != (1 if do == "check" else 0):
            switch.Toggle()
        how = "toggle"
    elif do in ("click", "select"):
        how = _press(win, control, do) or ""
        if not how:
            return _fail("act", "This control cannot be pressed directly. Use background.click.", name=name)

    def own_proof() -> tuple[bool | None, str]:
        """What the control itself shows: True, False, or None when it shows nothing."""
        if do == "type":
            return _same_text(win.value_of(control.el), req["value"]), "The box does not hold the text that was typed."
        if do in ("check", "uncheck"):
            state = win.pattern(control.el, _TOGGLE).CurrentToggleState
            return state == (1 if do == "check" else 0), f"The switch did not end up {do}ed."
        if how == "focus" and not (expect or expect_gone):
            return bool(control.el.CurrentHasKeyboardFocus), "The box did not get the cursor."
        if how == "select" and not (expect or expect_gone):
            return bool(win.pattern(control.el, _SELECT).CurrentIsSelected), "The item did not become selected."
        return (True, "") if do == "wait" else (None, "")

    deadline = time.monotonic() + req["timeout"]
    while True:
        try:
            proof, miss = own_proof()
        except Exception:
            proof, miss = None, ""  # the control is gone, e.g. its dialog closed
        if proof is not False and (expect or expect_gone):
            now = win.scan()
            proof, miss = True, ""
            if expect and not win.has_text(now, expect):
                proof, miss = False, f"'{expect}' did not appear."
            elif expect_gone and win.has_text(now, expect_gone):
                proof, miss = False, f"'{expect_gone}' is still on screen."
        if proof is not False or time.monotonic() >= deadline:
            break
        time.sleep(0.2)

    if proof is False:
        return _fail("check", miss, acted=bool(how), name=name)
    note = ""
    if proof is None:
        note = "Pressed, but nothing was checked. Give expect= to confirm the result."
    elif was_there and do != "type":
        note = f"'{expect}' was already on screen before this step, so it does not prove the press worked."
    return {
        "ok": True, "verified": bool(proof) and not note, "stage": "done",
        "acted": bool(how), "name": name, "how": how, "note": note,
    }


def ui_step(
    *,
    target_app: str,
    do: str = "click",
    name: str | None = None,
    role: str | None = None,
    automation_id: str | None = None,
    value: str | None = None,
    expect: str | None = None,
    expect_gone: str | None = None,
    index: int | None = None,
    timeout_s: float = 12.0,
) -> dict[str, Any]:
    """Find a named control, wait for it, act once, and confirm the result."""
    action = (do or "click").strip().lower()
    if action not in DO:
        return {"ok": False, "stage": "find", "reason": f"'do' must be one of: {', '.join(DO)}"}
    if action not in {"read", "wait"} and not (name or automation_id):
        return {"ok": False, "stage": "find", "reason": "Say which control: give 'name' or 'automation_id'."}
    if action == "type" and value is None:
        return {"ok": False, "stage": "act", "reason": "Give the text to type in 'value'."}
    if action == "wait" and not (name or automation_id or expect or expect_gone):
        return {"ok": False, "stage": "wait", "reason": "Say what to wait for: name, expect or expect_gone."}
    if not _is_win32():
        return {"ok": False, "stage": "find", "reason": "Windows only"}
    target = find_target_binding(target_app)
    if target is None:
        return {"ok": False, "stage": "find", "reason": f"No open window found for '{target_app}'. Open the app first."}
    refusal = _private_refusal(target)
    if refusal:
        return refusal

    wait_s = max(0.5, min(MAX_WAIT_S, float(timeout_s or 8.0)))
    request = {
        "hwnd": int(target.hwnd),
        "do": action,
        "name": (name or "").strip(),
        "role": re.sub(r"[^A-Za-z]", "", role or "").lower(),
        "automation_id": (automation_id or "").strip(),
        "value": "" if value is None else str(value),
        "expect": (expect or "").strip(),
        "expect_gone": (expect_gone or "").strip(),
        "index": int(index) if index else 0,
        "timeout": wait_s,
    }
    try:
        import comtypes
    except ImportError:
        return _fail("find", "ui.step needs the 'comtypes' package (pip install uiautomation).")
    comtypes.CoInitialize()  # this runs in a worker thread
    started = time.monotonic()
    try:
        res = _run(request)
    except Exception as exc:
        logger.warning("ui.step failed: %s", type(exc).__name__)
        res = _fail("act", "Windows could not read this app's controls, or the window closed. Look at the screen first.")
    finally:
        comtypes.CoUninitialize()
    res["ms"] = int((time.monotonic() - started) * 1000)
    res["target_title"] = _label(target)
    res["cursor_hijacked"] = False
    return res
