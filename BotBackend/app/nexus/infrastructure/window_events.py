"""Live window events from Windows, used as proof that an app really opened or closed.

Windows calls us when a window appears, comes to the front or goes away (SetWinEventHook).
Titles are only compared in memory; they are never logged or returned.
"""
from __future__ import annotations

import asyncio
import ctypes
import logging
import sys
import threading
import time
from collections import deque
from ctypes import wintypes
from typing import Any

logger = logging.getLogger(__name__)

OPEN_WAIT_S = 20.0
CLOSE_WAIT_S = 10.0
_GRACE_S = 3.0  # an app whose window has another name: how long to keep looking for the right one

_FOREGROUND, _DESTROY, _SHOW, _HIDE = 0x0003, 0x8001, 0x8002, 0x8003
FLASH = 0x8006  # an app asks for attention: its taskbar button flashes
_WM_QUIT = 0x0012
# Windows that appear because ULTRON itself runs a command.
_OWN = {"ultron-desktop-client", "cmd", "powershell", "conhost", "windowsterminal", "openconsole", "explorer"}
# What people call an app -> its process name.
_PROCESS_OF = {
    "vs code": "code", "visual studio code": "code", "vscode": "code", "google chrome": "chrome",
    "microsoft edge": "msedge", "edge": "msedge", "microsoft teams": "ms-teams", "teams": "ms-teams",
    "ms teams": "ms-teams", "word": "winword", "microsoft word": "winword", "powerpoint": "powerpnt",
    "paint": "mspaint", "file explorer": "explorer", "task manager": "taskmgr", "calc": "calculator",
    "windows settings": "settings", "terminal": "windowsterminal", "command prompt": "cmd",
}

_events: deque[tuple[float, int, int]] = deque(maxlen=400)  # (when, event, hwnd)
_thread: threading.Thread | None = None
_thread_id = 0
_listening = threading.Event()


def is_listening() -> bool:
    return _listening.is_set()


def start() -> None:
    """Listen for the life of the backend. Does nothing outside Windows or when already listening."""
    global _thread
    if sys.platform != "win32" or (_thread and _thread.is_alive()):
        return
    _thread = threading.Thread(target=_listen, name="window-events", daemon=True)
    _thread.start()


def stop() -> None:
    if _thread_id:
        ctypes.windll.user32.PostThreadMessageW(_thread_id, _WM_QUIT, 0, 0)
    if _thread:
        _thread.join(timeout=2.0)


def _flash_window() -> int:
    """A hidden window that Windows tells about flashing taskbar buttons (0 when it cannot be made)."""
    try:
        import win32gui

        message = win32gui.RegisterWindowMessage("SHELLHOOK")

        def _on_shell(_hwnd: int, _msg: int, wparam: int, lparam: int) -> int:
            if wparam & 0xFFFF == FLASH:
                _events.append((time.monotonic(), FLASH, int(lparam)))
            return 0

        kind = win32gui.WNDCLASS()
        kind.lpszClassName = f"UltronFlash{time.monotonic_ns()}"
        kind.lpfnWndProc = {message: _on_shell}
        hwnd = win32gui.CreateWindow(win32gui.RegisterClass(kind), "", 0, 0, 0, 0, 0, 0, 0, 0, None)
        if not ctypes.windll.user32.RegisterShellHookWindow(wintypes.HWND(hwnd)):
            win32gui.DestroyWindow(hwnd)
            return 0
        return int(hwnd)
    except Exception as exc:
        logger.debug("Taskbar flashes are not watched: %s", type(exc).__name__)
        return 0


def _listen() -> None:
    global _thread_id
    user32 = ctypes.WinDLL("user32")  # own handle: argtypes set here do not affect other modules
    proto = ctypes.WINFUNCTYPE(
        None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND, wintypes.LONG, wintypes.LONG, wintypes.DWORD, wintypes.DWORD
    )
    user32.SetWinEventHook.argtypes = [
        wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, proto, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD
    ]
    user32.SetWinEventHook.restype = wintypes.HANDLE
    user32.UnhookWinEvent.argtypes = [wintypes.HANDLE]
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND

    def _on_event(_hook, event, hwnd, id_object, id_child, _thread_, _time) -> None:
        if not hwnd or id_object != 0 or id_child != 0:
            return
        # A destroyed window can no longer be asked; the others must be top-level.
        if event != _DESTROY and user32.GetAncestor(hwnd, 2) != hwnd:
            return
        _events.append((time.monotonic(), int(event), int(hwnd)))

    callback = proto(_on_event)
    hooks = [
        user32.SetWinEventHook(first, last, None, callback, 0, 0, 0)
        for first, last in ((_FOREGROUND, _FOREGROUND), (_DESTROY, _HIDE))
    ]
    if not all(hooks):
        logger.warning("Windows refused the window-event hook; apps are checked the older way")
        for hook in filter(None, hooks):
            user32.UnhookWinEvent(hook)
        return
    _thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
    _listening.set()
    logger.info("Listening to Windows window events")
    flash_window = _flash_window()
    msg = wintypes.MSG()
    try:
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.DispatchMessageW(ctypes.byref(msg))
    finally:
        _listening.clear()
        _thread_id = 0
        if flash_window:
            user32.DestroyWindow(wintypes.HWND(flash_window))
        for hook in hooks:
            user32.UnhookWinEvent(hook)


def app_name_of(params: dict[str, Any]) -> str:
    raw = next((params[k] for k in ("app", "app_name", "name", "process", "application") if params.get(k)), "")
    return str(raw).strip().lower().removesuffix(".exe").strip()


def _matches(app: str, process: str, title: str) -> bool:
    process = process.lower().removesuffix(".exe")
    wanted = _PROCESS_OF.get(app, app)
    if process == wanted:
        return True
    if len(app) < 3:
        return False
    # A browser tab or document can carry any words, so a title counts only as its whole or its last part.
    last = title.lower().replace(" — ", " - ").split(" - ")[-1].strip()
    return app in process or last in {app, wanted}


def _windows() -> dict[int, tuple[str, str]]:
    """hwnd -> (process, title) of every window the user can see."""
    import win32gui
    import win32process

    from app.nexus.infrastructure.windows_background import _process_name_for_pid

    found: dict[int, tuple[str, str]] = {}

    def _add(hwnd: int, _: Any) -> bool:
        if win32gui.IsWindowVisible(hwnd) and not win32gui.GetParent(hwnd):
            title = (win32gui.GetWindowText(hwnd) or "").strip()
            if title:
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
                found[int(hwnd)] = (_process_name_for_pid(pid) or "", title)
        return True

    win32gui.EnumWindows(_add, None)
    return found


def _processes(app: str) -> set[tuple[int, float]]:
    import psutil

    found = set()
    for proc in psutil.process_iter(["name", "create_time"]):
        if str(proc.info.get("name") or "").lower().removesuffix(".exe") == app:
            found.add((proc.pid, float(proc.info.get("create_time") or 0)))
    return found


class AppProof:
    """Take it before an app.open / app.close, then ask `result()` what Windows saw."""

    def __init__(self, action: str, app: str, before: dict[int, tuple[str, str]], processes: set[tuple[int, float]]):
        self.action, self.app, self.before, self.processes = action, app, before, processes
        self.since = time.monotonic()

    async def result(self) -> dict[str, Any] | None:
        """{"confirmed": bool, "message": str, "hwnd": int}, or None when Windows could not be asked."""
        try:
            return await (self._opened() if self.action == "app.open" else self._closed())
        except Exception as exc:
            logger.debug("Window proof skipped: %s", type(exc).__name__)
            return None

    async def _opened(self) -> dict[str, Any]:
        deadline = self.since + OPEN_WAIT_S
        other: tuple[float, int, str] | None = None
        asked = time.monotonic()
        while True:
            now = await asyncio.to_thread(_windows)
            mine = [h for h, (proc, title) in now.items() if _matches(self.app, proc, title)]
            seen = {hwnd for when, event, hwnd in tuple(_events) if when >= self.since and event in (_SHOW, _FOREGROUND)}
            fresh = [h for h in mine if h not in self.before or h in seen]
            if fresh:
                return {"confirmed": True, "hwnd": fresh[0], "message": f"{self.app} khul gaya. Windows ne uski window dikhayi."}
            # Already open and nothing new to show: Windows may keep it as it was.
            if mine and time.monotonic() - asked > _GRACE_S:
                return {"confirmed": True, "hwnd": mine[0], "message": f"{self.app} pehle se khula hai."}
            if other is None:
                new = [
                    (h, proc.lower().removesuffix(".exe")) for h, (proc, _) in now.items()
                    if h not in self.before and h in seen
                ]
                new = [(h, proc) for h, proc in new if proc and proc not in _OWN]
                if new:
                    other = (time.monotonic(), *new[0])
            elif time.monotonic() - other[0] > _GRACE_S:
                return {
                    "confirmed": True,
                    "hwnd": other[1],
                    "message": f"{self.app} kholne ki command di, aur {other[2]} ki nayi window khuli.",
                }
            if time.monotonic() >= deadline:
                return {
                    "confirmed": False,
                    "hwnd": 0,
                    "message": f"{self.app} nahi khula: command di, par {OPEN_WAIT_S:.0f} second mein Windows ko uski koi window nahi mili.",
                }
            await asyncio.sleep(0.25)

    async def _closed(self) -> dict[str, Any] | None:
        if not self.processes:
            return None  # nothing to compare with: the command's own answer stands
        deadline = time.monotonic() + CLOSE_WAIT_S
        windows = {h for h, (proc, _) in self.before.items() if proc.lower().removesuffix(".exe") == self.app}
        while True:
            left = self.processes & await asyncio.to_thread(_processes, self.app)
            if not left and not windows & set(await asyncio.to_thread(_windows)):
                return {"confirmed": True, "hwnd": 0, "message": f"{self.app} band ho gaya. Windows mein ab uska purana program nahi chal raha."}
            if time.monotonic() >= deadline:
                return {"confirmed": False, "hwnd": 0, "message": f"{self.app} band nahi hua: Windows mein woh abhi bhi chal raha hai."}
            await asyncio.sleep(0.25)


async def watch(action: str, params: dict[str, Any]) -> AppProof | None:
    """Remember how things are before the command. None when this action or PC cannot be checked this way."""
    app = app_name_of(params)
    if action not in {"app.open", "app.close"} or not app or not is_listening():
        return None
    try:
        before = await asyncio.to_thread(_windows)
        running = await asyncio.to_thread(_processes, app) if action == "app.close" else set()
    except Exception as exc:
        logger.debug("Window proof not available: %s", type(exc).__name__)
        return None
    return AppProof(action, app, before, running)
