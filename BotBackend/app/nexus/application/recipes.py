"""Fixed step-by-step recipes for tasks the AI planner kept getting wrong.

A recipe runs the same proven steps every time, without asking an AI model what
to do next, so it works even when every cloud model is out of quota.

recipe.system_report_teams
    1. Read this PC's system details (OS, CPU, RAM, disks, battery, uptime).
    2. Save them to a new text file on the Desktop.
    3. Open that file in Notepad (does not touch any Notepad tab already open).
    4. Open the person's Teams chat:
       - with their email from ULTRON's contacts: a Teams link opens the chat with
         the report already typed (no searching or clicking);
       - without an email: drive the Teams window itself (Ctrl+E search, type the
         name, pick the first match), then paste the report.
    5. Check the Teams window shows a chat with that person; otherwise stop.
    6. Press Enter only when the message box has focus, then check the message
       shows up in that chat before reporting success.

No key is pressed unless UI Automation shows the right box has focus, so text can
never land in another person's chat.
"""

from __future__ import annotations

import asyncio
import logging
import os
import platform
import re
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

logger = logging.getLogger(__name__)

_TEAMS_CHAT_TITLE = re.compile(r"^\s*Chat\s*\|\s*(.+?)\s*\|\s*Microsoft Teams", re.IGNORECASE)

# Words that can sit in front of a name in "... or neeraj pandey ko send kro".
_LEAD_WORDS = {
    "or", "aur", "and", "then", "phir", "fir", "kholo", "kholke", "khol", "open", "teams", "team", "pe", "par",
    "mai", "me", "mein", "on", "in", "it", "this", "report", "send", "kro", "karo", "kr", "ke", "baad", "the",
    "message", "msg", "isko", "usko", "ye", "yeh", "notepad", "write", "likh", "likho", "likhkr",
}
_TRAIL_WORDS = {"on", "in", "via", "using", "through", "teams", "team", "pe", "par", "mai", "me", "mein", "ko"}

_RECIPE_GOAL = re.compile(r"\bsystem\b", re.IGNORECASE)
_TEAMS = re.compile(r"\bteams?\b", re.IGNORECASE)
_SEND = re.compile(r"\b(?:send|bhej\w*|share)\b", re.IGNORECASE)


def _clean_name(words: list[str]) -> str:
    while words and words[0].lower() in _LEAD_WORDS:
        words = words[1:]
    while words and words[-1].lower() in _TRAIL_WORDS:
        words = words[:-1]
    if not 1 <= len(words) <= 3:
        return ""
    return " ".join(w.capitalize() for w in words)


def match_system_report_teams(query: str) -> str | None:
    """Return the person's name when the query asks to send a system report to someone on Teams."""
    text = " ".join((query or "").split())
    if not (_RECIPE_GOAL.search(text) and _TEAMS.search(text) and _SEND.search(text)):
        return None
    # Hinglish: "... neeraj pandey ko send kro"
    m = re.search(r"((?:[A-Za-z]+\s+){1,4})ko\s+(?:send|bhej)", text, re.IGNORECASE)
    if m:
        name = _clean_name(m.group(1).split())
        if name:
            return name
    # English: "... send it to Neeraj Pandey (on Teams)"
    m = re.search(r"\b(?:send|share)\b[^.]*?\bto\s+((?:[A-Za-z]+\s*){1,4})", text, re.IGNORECASE)
    if m:
        name = _clean_name(m.group(1).split())
        if name:
            return name
    return None


# ------------------------------------------------------------------ steps

def collect_system_report() -> str:
    import psutil

    vm = psutil.virtual_memory()
    lines = [
        f"System Report - {datetime.now():%d %b %Y, %I:%M %p}",
        f"Computer: {platform.node()}",
        f"OS: {platform.system()} {platform.release()} (build {platform.version()})",
        f"CPU: {platform.processor() or 'unknown'} | {psutil.cpu_count(logical=True)} threads | "
        f"{psutil.cpu_percent(interval=0.5):.0f}% in use",
        f"RAM: {vm.available / 2**30:.1f} GB free of {vm.total / 2**30:.1f} GB",
    ]
    for part in psutil.disk_partitions(all=False):
        try:
            du = psutil.disk_usage(part.mountpoint)
        except Exception:
            continue
        lines.append(f"Disk {part.device.rstrip(chr(92))}: {du.free / 2**30:.1f} GB free of {du.total / 2**30:.1f} GB")
    batt = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
    if batt is not None:
        lines.append(f"Battery: {batt.percent:.0f}%{' (charging)' if batt.power_plugged else ''}")
    uptime_h = (time.time() - psutil.boot_time()) / 3600
    lines.append(f"Uptime: {uptime_h:.1f} hours")
    return "\n".join(lines)


def save_report(text: str) -> Path:
    desktop = Path.home() / "Desktop"
    if not desktop.exists():
        desktop = Path.home() / "OneDrive" / "Desktop"
    path = desktop / f"ULTRON System Report {datetime.now():%Y-%m-%d %H%M}.txt"
    path.write_text(text + "\n", encoding="utf-8")
    return path


def open_in_notepad(path: Path) -> None:
    # Start Notepad on its own; never wait for it to close.
    subprocess.Popen(
        ["notepad.exe", str(path)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=getattr(subprocess, "DETACHED_PROCESS", 0),
    )


def teams_chat_link(email: str, message: str) -> str:
    return f"msteams:/l/chat/0/0?users={quote(email)}&message={quote(message)}"


def _teams_window_title() -> str:
    from app.nexus.infrastructure.windows_background import find_target_binding

    target = find_target_binding("ms-teams")
    return target.title if target else ""


def chat_is_with(title: str, person: str) -> bool:
    m = _TEAMS_CHAT_TITLE.match(title or "")
    if not m:
        return False
    shown = m.group(1).lower()
    words = [w for w in re.split(r"\W+", person.lower()) if len(w) > 2]
    return bool(words) and all(w in shown for w in words)


# ------------------------------------------------------------------ Teams by GUI

def _clipboard_get() -> str | None:
    import win32clipboard
    import win32con

    try:
        win32clipboard.OpenClipboard()
        try:
            if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
                return win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
            return None
        finally:
            win32clipboard.CloseClipboard()
    except Exception:
        return None


def _clipboard_set(text: str) -> None:
    import win32clipboard
    import win32con

    for _ in range(5):
        try:
            win32clipboard.OpenClipboard()
            try:
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, text)
                return
            finally:
                win32clipboard.CloseClipboard()
        except Exception:
            time.sleep(0.1)


def _bring_teams_forward(timeout: float = 20.0) -> int:
    """Open or restore Teams and put it in front. Returns its window handle, or 0."""
    import win32con
    import win32gui

    from app.nexus.infrastructure.windows_background import find_target_binding

    target = find_target_binding("ms-teams")
    if target is None:
        os.startfile("msteams:")  # type: ignore[attr-defined]
        end = time.monotonic() + timeout
        while target is None and time.monotonic() < end:
            time.sleep(0.5)
            target = find_target_binding("ms-teams")
    if target is None:
        return 0
    hwnd = target.hwnd
    try:
        import pyautogui

        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        pyautogui.press("alt")  # lets this process move another window to the front
        win32gui.SetForegroundWindow(hwnd)
    except Exception as e:
        logger.debug("recipes: could not focus Teams: %s", e)
    time.sleep(0.6)
    return hwnd if win32gui.GetForegroundWindow() == hwnd else 0


# One PowerShell UI Automation helper. It reads only what it needs (never message
# text): whether the person's chat exists and where, what has keyboard focus, and
# whether a message that starts with our own first line is now in the chat.
_UIA_SCRIPT = r"""
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
$AE = [System.Windows.Automation.AutomationElement]
$TS = [System.Windows.Automation.TreeScope]::Descendants
$root = $AE::FromHandle([IntPtr]__HWND__)
$op = '__OP__'
$want = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('__WANT__'))
function Rect($e) { $r = $e.Current.BoundingRectangle; @{ x = [int]($r.X + $r.Width / 2); y = [int]($r.Y + $r.Height / 2); w = [int]$r.Width } }
function Focused() { $f = $AE::FocusedElement; if ($f) { @{ type = $f.Current.ControlType.ProgrammaticName; aid = $f.Current.AutomationId } } else { @{} } }
$out = @{ ok = $true; title = $root.Current.Name }
$all = $root.FindAll($TS, [System.Windows.Automation.Condition]::TrueCondition)
switch ($op) {
  'chats' {
    $hits = @($all | Where-Object { $_.Current.ControlType.ProgrammaticName -eq 'ControlType.TreeItem' -and ($_.Current.Name -eq ('Chat ' + $want) -or $_.Current.Name.StartsWith('Chat ' + $want + ' ', [StringComparison]::OrdinalIgnoreCase)) })
    $out.count = $hits.Count; $out.items = @($hits | ForEach-Object { Rect $_ })
  }
  'people' {
    $hits = @($all | Where-Object { $_.Current.Name.Trim() -ieq $want -and $_.Current.ControlType.ProgrammaticName -match 'ListItem|Button|Group|MenuItem|DataItem|Hyperlink' })
    $out.count = $hits.Count; $out.items = @($hits | ForEach-Object { Rect $_ })
  }
  'focus_search' {
    $el = $all | Where-Object { $_.Current.AutomationId -eq 'ms-searchux-input' } | Select-Object -First 1
    if ($el) { $el.SetFocus(); Start-Sleep -Milliseconds 300 }
    $out.found = [bool]$el
  }
  'focus_compose' {
    $el = $all | Where-Object { $_.Current.ControlType.ProgrammaticName -eq 'ControlType.Edit' -and $_.Current.AutomationId.StartsWith('new-message-') } | Select-Object -First 1
    if ($el) { $el.SetFocus(); Start-Sleep -Milliseconds 300; $out.rect = Rect $el }
    $out.found = [bool]$el
  }
  'has_message' {
    $out.found = [bool]($all | Where-Object { $_.Current.AutomationId.StartsWith('message-body-') -and $_.Current.Name.Contains($want) } | Select-Object -First 1)
  }
}
$out.focused = Focused
$out | ConvertTo-Json -Compress -Depth 4
"""


def _uia(hwnd: int, op: str, want: str = "") -> dict[str, Any]:
    import base64
    import json

    script = (
        _UIA_SCRIPT.replace("__HWND__", str(int(hwnd)))
        .replace("__OP__", op)
        .replace("__WANT__", base64.b64encode(want.encode("utf-8")).decode("ascii"))
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        lines = [ln for ln in (proc.stdout or "").splitlines() if ln.strip().startswith("{")]
        return json.loads(lines[-1]) if lines else {"ok": False, "error": (proc.stderr or "no output")[:200]}
    except Exception as e:
        return {"ok": False, "error": str(e)[:200]}


def _wait_for_chat(person: str, seconds: float = 6.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if chat_is_with(_teams_window_title(), person):
            return True
        time.sleep(0.4)
    return False


def _click(item: dict[str, Any]) -> None:
    import pyautogui

    pyautogui.click(int(item["x"]), int(item["y"]))


def open_teams_chat_by_gui(person: str) -> tuple[bool, str]:
    """Open `person`'s 1:1 Teams chat. Never types a key unless UI Automation shows the search box has focus.

    Returns (opened, reason). The reason explains a failure in plain words.
    """
    import pyautogui

    pyautogui.FAILSAFE = True
    hwnd = _bring_teams_forward()
    if not hwnd:
        return False, "Teams could not be brought to the front."
    if chat_is_with(_teams_window_title(), person):
        return True, ""

    # 1. The person's chat is already in the chat list: click it.
    found = _uia(hwnd, "chats", person)
    items = found.get("items") or []
    if items:
        _bring_teams_forward()
        _click(items[0])
        if _wait_for_chat(person):
            return True, ""

    # 2. Teams search, only when the search box really has focus.
    state = _uia(hwnd, "focus_search")
    if (state.get("focused") or {}).get("aid") != "ms-searchux-input":
        return False, "Could not put the cursor in Teams search, so I typed nothing."
    saved = _clipboard_get()
    try:
        pyautogui.hotkey("ctrl", "a")
        _clipboard_set(person)
        pyautogui.hotkey("ctrl", "v")
    finally:
        if saved is not None:
            _clipboard_set(saved)
    time.sleep(0.4)
    # Pressing Enter in the search box only opens the results page, it never sends anything.
    if (_uia(hwnd, "chats").get("focused") or {}).get("aid") != "ms-searchux-input":
        return False, "The cursor left Teams search while typing, so I stopped."
    pyautogui.press("enter")
    time.sleep(3.0)
    people = _uia(hwnd, "people", person)
    count = int(people.get("count") or 0)
    if count == 0:
        pyautogui.press("esc")
        return False, f"Teams search found nobody called {person}."
    if count > 1:
        pyautogui.press("esc")
        return False, (
            f"Teams has {count} people called {person}, and they have no chat with you yet, "
            "so I cannot tell which one is right. Add their email in Contacts."
        )
    _click(people["items"][0])
    time.sleep(2.0)
    if _wait_for_chat(person, 4.0):
        return True, ""
    return False, f"I picked {person} in Teams search, but their chat did not open."


def send_in_open_chat(person: str, message: str, *, paste: bool = True) -> tuple[bool, str]:
    """Send in the open chat with `person`, then confirm the message shows up there.

    Enter is pressed only when the chat header shows `person` and the message box has focus.
    """
    import pyautogui

    hwnd = _bring_teams_forward()
    if not hwnd or not chat_is_with(_teams_window_title(), person):
        return False, f"The open Teams chat is not with {person}; nothing was sent."
    box = _uia(hwnd, "focus_compose")
    if not box.get("found") or not str((box.get("focused") or {}).get("aid", "")).startswith("new-message-"):
        if box.get("rect"):
            _click(box["rect"])
            time.sleep(0.4)
            box = _uia(hwnd, "chats")
        if not str((box.get("focused") or {}).get("aid", "")).startswith("new-message-"):
            return False, "Could not put the cursor in the Teams message box; nothing was sent."
    if paste:
        saved = _clipboard_get()
        try:
            _clipboard_set(message)
            pyautogui.hotkey("ctrl", "v")
            time.sleep(1.0)
        finally:
            if saved is not None:
                _clipboard_set(saved)
    check = _uia(hwnd, "chats")
    if not chat_is_with(str(check.get("title") or ""), person) or not str(
        (check.get("focused") or {}).get("aid", "")
    ).startswith("new-message-"):
        return False, "The Teams chat or cursor changed before sending; nothing was sent."
    pyautogui.press("enter")

    first_line = message.strip().splitlines()[0][:60]
    end = time.monotonic() + 10
    while time.monotonic() < end:
        time.sleep(1.0)
        if _uia(hwnd, "has_message", first_line).get("found"):
            return True, ""
    return False, (
        f"I pressed Enter in {person}'s chat, but I could not see the message appear there. "
        "Please check the chat."
    )


async def _find_contact_email(user_id: Any, person: str) -> tuple[str, str] | None:
    from app.services.contact_greeting_service import find_owner_contacts

    matches = await find_owner_contacts(user_id=user_id, query=person)
    for m in matches:
        if m.get("primary_email"):
            return str(m["name"]), str(m["primary_email"])
    return None


async def run_system_report_teams(
    *, person: str, note: str = "", user_id: Any = "", confirmed: bool = False
) -> dict[str, Any]:
    steps: list[str] = []
    person = (person or "").strip()
    if not person:
        return {"ok": False, "error": "Tell me who should get the report (for example: Neeraj Pandey)."}

    report = await asyncio.to_thread(collect_system_report)
    steps.append("1. Read system details")
    path = await asyncio.to_thread(save_report, report)
    steps.append(f"2. Saved the report to {path.name} on the Desktop")
    try:
        await asyncio.to_thread(open_in_notepad, path)
        steps.append("3. Opened it in Notepad")
    except Exception as e:
        steps.append(f"3. Could not open Notepad ({e}); the file is saved")

    found = await _find_contact_email(user_id, person)
    message = f"{note.strip()}\n\n{report}" if note.strip() else report
    if not confirmed:
        return {
            "ok": False,
            "sent": False,
            "steps": steps,
            "report_file": str(path),
            "error": "Sending needs your OK first.",
        }

    if found is None:
        return await _send_by_gui(person=person, message=message, steps=steps, path=path)
    name, email = found

    os.startfile(teams_chat_link(email, message))  # type: ignore[attr-defined]
    steps.append(f"4. Opened the Teams chat with {name} with the report typed in")

    title = ""
    for _ in range(30):
        await asyncio.sleep(0.5)
        title = await asyncio.to_thread(_teams_window_title)
        if chat_is_with(title, name):
            break
    if not chat_is_with(title, name):
        return {
            "ok": False,
            "sent": False,
            "steps": steps,
            "report_file": str(path),
            "error": (
                f"Teams did not show a chat with {name} (it shows: {title or 'no Teams window'}). "
                "Nothing was sent. The report is typed in the chat box if it opened; you can send it yourself."
            ),
        }
    steps.append(f"5. Checked: the open chat is with {name}")

    # Give Teams a moment to put the text in the message box, then send and check it arrived.
    await asyncio.sleep(2.0)
    sent, why = await asyncio.to_thread(send_in_open_chat, name, message, paste=False)
    if not sent:
        return {"ok": False, "sent": False, "steps": steps, "report_file": str(path), "error": why}
    steps.append("6. Sent it and saw it appear in the chat")
    return {
        "ok": True,
        "sent": True,
        "steps": steps,
        "report_file": str(path),
        "summary": f"Saved the system report on the Desktop, opened it in Notepad, and sent it to {name} on Teams. "
                   "I checked that it shows up in their chat.",
    }


async def _send_by_gui(*, person: str, message: str, steps: list[str], path: Path) -> dict[str, Any]:
    """No email saved: find the person in Teams by its own search, then paste and send."""
    opened, why = await asyncio.to_thread(open_teams_chat_by_gui, person)
    if not opened:
        return {"ok": False, "sent": False, "steps": steps, "report_file": str(path),
                "error": f"{why} The report is saved on the Desktop."}
    steps.append(f"4. No email saved, so I opened the Teams chat with {person} from Teams itself")
    steps.append(f"5. Checked: the open chat is with {person}")
    sent, why = await asyncio.to_thread(send_in_open_chat, person, message)
    if not sent:
        return {"ok": False, "sent": False, "steps": steps, "report_file": str(path), "error": why}
    steps.append("6. Pasted the report, sent it, and saw it appear in the chat")
    return {
        "ok": True,
        "sent": True,
        "steps": steps,
        "report_file": str(path),
        "summary": f"Saved the system report on the Desktop, opened it in Notepad, and sent it to {person} on Teams. "
                   "I checked that it shows up in their chat.",
    }
