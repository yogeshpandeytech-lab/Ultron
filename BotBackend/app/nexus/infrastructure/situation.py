"""What is on the PC right now, and what ULTRON did before.

Before each ReAct step ULTRON looks at the open windows, busy apps, key services
and hardware, so it decides the next step from the real state of the machine.
It also keeps a small journal of its own past actions and the windows it opened,
so it can pick up where it left off and return to the user's window.

Window titles can hold secrets (a note named after a password, a bank page), so
private-looking titles are hidden everywhere this module reports them.
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
import sys
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# Titles that may reveal a secret or a private account.
_PRIVATE_TITLE = re.compile(
    r"pass\s*word|passwd|\bpwd\b|passcode|\botp\b|\bpin\b|secret|token|api[\s_-]*key|credential|"
    r"\bcvv\b|recovery\s*code|seed\s*phrase|private\s*key|login|sign[\s-]*in|"
    r"1password|bitwarden|keepass|lastpass|dashlane|authenticator|authy|"
    r"bank|paypal|hdfc|icici|\bsbi\b|stripe",
    re.IGNORECASE,
)

# Services worth knowing about when doing desktop tasks.
_KEY_SERVICES = {
    "Audiosrv": "audio",
    "Spooler": "printer",
    "WlanSvc": "wifi",
    "bthserv": "bluetooth",
    "Dnscache": "dns",
    "WSearch": "search",
    "wuauserv": "windows update",
}

import os

_JOURNAL_PATH = Path(
    os.environ.get("ULTRON_ACTION_JOURNAL")
    or Path(__file__).resolve().parents[3] / "data" / "action_journal.jsonl"
)


def _journal_enabled() -> bool:
    # Test runs must not fill the real journal unless they point it somewhere else.
    return bool(os.environ.get("ULTRON_ACTION_JOURNAL")) or "pytest" not in sys.modules
_JOURNAL_MAX_LINES = 500
_journal_lock = threading.Lock()

_slow_cache: dict[str, Any] = {"at": 0.0, "data": {}}
_SLOW_TTL = 60.0

# Windows ULTRON opened, per app key -> (hwnd, title at the time).
_remembered: dict[str, int] = {}


def is_private_title(title: str) -> bool:
    return bool(title) and bool(_PRIVATE_TITLE.search(title))


def safe_title(title: str, process: str = "") -> str:
    """The window title, or a neutral label when the title looks private."""
    clean = " ".join(str(title or "").split())
    if not clean:
        return ""
    if is_private_title(clean):
        app = (process or "").removesuffix(".exe") or "app"
        return f"[private {app} window]"
    return clean[:80]


def _is_win32() -> bool:
    return sys.platform == "win32"


def list_windows(limit: int = 15) -> list[dict[str, Any]]:
    """Visible top-level windows, front-most first, with private titles hidden."""
    if not _is_win32():
        return []
    try:
        import win32gui
        import win32process

        from app.nexus.infrastructure.windows_background import _process_name_for_pid
    except Exception:
        return []

    fg = win32gui.GetForegroundWindow()
    found: list[dict[str, Any]] = []

    def _cb(hwnd: int, _: Any) -> bool:
        if not win32gui.IsWindowVisible(hwnd) or win32gui.GetParent(hwnd):
            return True
        title = (win32gui.GetWindowText(hwnd) or "").strip()
        if not title or title in {"Program Manager", "Windows Input Experience"}:
            return True
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        process = _process_name_for_pid(pid)
        found.append({
            "hwnd": int(hwnd),
            "pid": int(pid),
            "process": process,
            "title": safe_title(title, process),
            "private": is_private_title(title),
            "foreground": hwnd == fg,
            "minimized": bool(win32gui.IsIconic(hwnd)),
        })
        return True

    try:
        win32gui.EnumWindows(_cb, None)  # EnumWindows walks in z-order: front-most first
    except Exception:
        return found[:limit]
    found.sort(key=lambda w: not w["foreground"])
    return found[:limit]


def foreground_window() -> dict[str, Any] | None:
    for win in list_windows(limit=40):
        if win["foreground"]:
            return win
    return None


def _slow_facts() -> dict[str, Any]:
    """Hardware, busy apps and services; refreshed at most once a minute."""
    now = time.monotonic()
    if _slow_cache["data"] and now - _slow_cache["at"] < _SLOW_TTL:
        return _slow_cache["data"]
    facts: dict[str, Any] = {}
    try:
        import psutil

        vm = psutil.virtual_memory()
        facts["cpu_pct"] = psutil.cpu_percent(interval=0.2)
        facts["ram"] = f"{vm.available / 2**30:.1f} GB free of {vm.total / 2**30:.1f} GB"
        try:
            du = psutil.disk_usage("C:\\" if _is_win32() else "/")
            facts["disk"] = f"C: {du.free / 2**30:.0f} GB free of {du.total / 2**30:.0f} GB"
        except Exception:
            pass
        batt = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
        if batt is not None:
            facts["battery"] = f"{batt.percent:.0f}%{' charging' if batt.power_plugged else ''}"
        stats = psutil.net_if_stats()
        facts["network"] = "online" if any(s.isup for n, s in stats.items() if "loopback" not in n.lower()) else "offline"

        apps: dict[str, float] = {}
        for p in psutil.process_iter(["name", "memory_info"]):
            try:
                name = (p.info.get("name") or "").removesuffix(".exe")
                mem = p.info.get("memory_info")
                if name and mem:
                    apps[name] = apps.get(name, 0.0) + mem.rss / 2**20
            except Exception:
                continue
        busy = sorted(apps.items(), key=lambda kv: kv[1], reverse=True)[:8]
        facts["busy_apps"] = [f"{n} {mb:.0f}MB" for n, mb in busy]

        if _is_win32():
            states: list[str] = []
            for svc, label in _KEY_SERVICES.items():
                try:
                    states.append(f"{label}={psutil.win_service_get(svc).status()}")
                except Exception:
                    continue
            facts["services"] = states
    except Exception as e:
        logger.debug("situation: hardware facts failed: %s", e)
    try:
        if _is_win32():
            import ctypes

            facts["displays"] = int(ctypes.windll.user32.GetSystemMetrics(80))  # SM_CMONITORS
    except Exception:
        pass
    _slow_cache.update(at=now, data=facts)
    return facts


_MEDIA_GOAL = re.compile(
    r"\b(?:play|playing|pause|paused|resume|stop|song|music|video|youtube|spotify|gaana|gana)\b|गाना|गीत|वीडियो",
    re.IGNORECASE,
)

_MEDIA_SCRIPT = r"""
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[Console]::OutputEncoding=[System.Text.Encoding]::UTF8
$asTask=([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function waitOp($op,$type){ $task=$asTask.MakeGenericMethod($type).Invoke($null,@($op)); [void]$task.Wait(4000); $task.Result }
$managerType=[Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager,Windows.Media.Control,ContentType=WindowsRuntime]
$propsType=[Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties,Windows.Media.Control,ContentType=WindowsRuntime]
foreach($s in (waitOp ($managerType::RequestAsync()) $managerType).GetSessions()){
  $p=waitOp ($s.TryGetMediaPropertiesAsync()) $propsType
  "$($s.SourceAppUserModelId)`t$($s.GetPlaybackInfo().PlaybackStatus)`t$($p.Title)"
}
"""


def media_sessions() -> list[dict[str, str]]:
    """What Windows' media controls report as playing or paused, private titles hidden."""
    if not _is_win32():
        return []
    try:
        done = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", _MEDIA_SCRIPT],
            capture_output=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except Exception as e:
        logger.debug("situation: media state failed: %s", e)
        return []
    found = []
    for line in done.stdout.decode("utf-8", errors="replace").splitlines():
        parts = line.split("\t", 2)
        if len(parts) == 3:
            app, status, title = parts
            found.append({"app": app, "status": status, "title": safe_title(title, app)})
    return found


def collect_snapshot(goal: str = "") -> dict[str, Any]:
    snap = {"windows": list_windows(), "facts": _slow_facts(), "remembered": dict(_remembered)}
    if _MEDIA_GOAL.search(goal or ""):
        snap["media"] = media_sessions()
    return snap


def format_snapshot(snap: dict[str, Any]) -> str:
    """A short text block for the planner prompt."""
    lines = ["PC RIGHT NOW (check this before choosing the next step):"]
    wins = snap.get("windows") or []
    if wins:
        fg = next((w for w in wins if w["foreground"]), None)
        if fg:
            lines.append(f"- In front: {fg['process'] or '?'} \"{fg['title']}\"")
        others = [f"{w['process'].removesuffix('.exe')} \"{w['title']}\"{' (min)' if w['minimized'] else ''}"
                  for w in wins if not w["foreground"]][:10]
        if others:
            lines.append("- Other open windows: " + "; ".join(others))
        if any(w["private"] for w in wins):
            lines.append("- Windows marked [private ...] may hold secrets: never type into, read out or close them.")
    if "media" in snap:
        playing = [f"{m['app']} {m['status']} \"{m['title']}\"" for m in snap["media"]]
        lines.append("- Media (verify play/pause/stop goals against this): " + ("; ".join(playing) or "nothing is playing"))
    facts = snap.get("facts") or {}
    hw = [f"{k}={facts[k]}" for k in ("cpu_pct", "ram", "disk", "battery", "network", "displays") if k in facts]
    if hw:
        lines.append("- Hardware: " + ", ".join(hw))
    if facts.get("busy_apps"):
        lines.append("- Busy apps: " + ", ".join(facts["busy_apps"]))
    if facts.get("services"):
        lines.append("- Services: " + ", ".join(facts["services"]))
    return "\n".join(lines)


# ---------------------------------------------------------------- windows ULTRON opened

def remember_window(app_key: str, hwnd: int) -> None:
    key = (app_key or "").strip().lower().removesuffix(".exe")
    if key and hwnd:
        _remembered[key] = int(hwnd)


def remembered_window(app_key: str) -> int | None:
    key = (app_key or "").strip().lower().removesuffix(".exe")
    return _remembered.get(key)


# ---------------------------------------------------------------- action journal

def journal_step(*, goal: str, plan_id: str, step: int, action: str, params: Any, ok: bool, window: str) -> None:
    """Append one step to the journal (secrets masked, long values cut)."""
    if not _journal_enabled():
        return
    from app.core.sanitizer import mask_secrets

    entry = {
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "plan_id": plan_id,
        "goal": mask_secrets(str(goal))[0][:120],
        "step": step,
        "action": action,
        "params": mask_secrets(json.dumps(params, default=str, ensure_ascii=False))[0][:160],
        "ok": bool(ok),
        "window": window,
    }
    try:
        with _journal_lock:
            _JOURNAL_PATH.parent.mkdir(parents=True, exist_ok=True)
            with _JOURNAL_PATH.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            _trim_journal()
    except Exception as e:
        logger.debug("situation: journal write failed: %s", e)


def _trim_journal() -> None:
    try:
        lines = _JOURNAL_PATH.read_text(encoding="utf-8").splitlines()
        if len(lines) > _JOURNAL_MAX_LINES:
            _JOURNAL_PATH.write_text("\n".join(lines[-_JOURNAL_MAX_LINES:]) + "\n", encoding="utf-8")
    except Exception:
        pass


def recent_journal(limit: int = 8, exclude_plan: str | None = None) -> list[dict[str, Any]]:
    try:
        with _JOURNAL_PATH.open(encoding="utf-8") as fh:
            tail = deque(fh, maxlen=limit * 3)
    except FileNotFoundError:
        return []
    except Exception:
        return []
    out: list[dict[str, Any]] = []
    for line in tail:
        try:
            item = json.loads(line)
        except Exception:
            continue
        if exclude_plan and item.get("plan_id") == exclude_plan:
            continue
        out.append(item)
    return out[-limit:]


def format_journal(items: list[dict[str, Any]]) -> str:
    if not items:
        return ""
    lines = ["ULTRON'S RECENT ACTIONS (memory; use it to avoid redoing or repeating failures):"]
    for it in items:
        lines.append(
            f"- {it.get('at', '')[11:16]} [{it.get('goal', '')[:50]}] {it.get('action')} "
            f"{'ok' if it.get('ok') else 'FAILED'} in {it.get('window') or '?'}"
        )
    return "\n".join(lines)
