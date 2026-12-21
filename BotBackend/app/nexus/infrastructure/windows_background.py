"""True Windows background automation & Private per-window compositing.

Reverse-engineered from Freefall's Windows Rust client (`background.rs`, `uia.rs`,
`win/input.rs`, `frame.rs`) onto Win32 + COM UIA + Pillow so ULTRON can click,
type, scroll, invoke UIA patterns, and capture private frames in background
windows WITHOUT hijacking the user's mouse cursor or exposing other apps.
"""

from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import io
import logging
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Any

from PIL import Image

logger = logging.getLogger(__name__)

# Win32 constants
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_CHAR = 0x0102
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MBUTTONDOWN = 0x0207
WM_MBUTTONUP = 0x0208
WM_MOUSEWHEEL = 0x020A
WM_MOUSEHWHEEL = 0x020E

MK_LBUTTON = 0x0001
MK_RBUTTON = 0x0002
MK_MBUTTON = 0x0010

VK_RETURN = 0x0D
VK_TAB = 0x09
VK_ESCAPE = 0x1B
VK_BACK = 0x08
VK_SPACE = 0x20
VK_DELETE = 0x2E
WHEEL_DELTA = 120
PW_RENDERFULLCONTENT = 0x00000002
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


@dataclass(frozen=True)
class TargetBinding:
    pid: int
    start_time: int
    hwnd: int
    title: str
    process_name: str


def normalize_app_key(name: str) -> str:
    key = (name or "").strip().lower()
    if key.endswith(".exe"):
        key = key[:-4]
    return key.strip()


def get_foreground_app_name() -> str:
    """Return active foreground process basename (e.g. 'chrome.exe') in <1ms on Windows."""
    if not _is_win32():
        return ""
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return _process_name_for_pid(int(pid.value))
    except Exception:
        return ""


def make_point_lparam(x: int, y: int) -> int:
    """Pack signed 16-bit client/screen coordinates into Win32 LPARAM."""
    return ((y & 0xFFFF) << 16) | (x & 0xFFFF)


def make_key_lparam(msg: int, scan: int = 0, extended: bool = False) -> int:
    """Build Win32 WM_KEYDOWN/WM_KEYUP LPARAM with repeat=1 and transition flags."""
    lp = 1 | ((scan & 0xFF) << 16)
    if extended:
        lp |= 1 << 24
    if msg == WM_KEYUP:
        lp |= (1 << 30) | (1 << 31)
    return ctypes.c_int32(lp).value


def _is_win32() -> bool:
    return sys.platform == "win32"


def get_process_start_time(pid: int) -> int | None:
    """Query process creation FILETIME (100ns ticks) so PID reuse cannot trick input."""
    if not _is_win32() or pid <= 0:
        return None
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        creation = wintypes.FILETIME()
        exit_t = wintypes.FILETIME()
        kernel_t = wintypes.FILETIME()
        user_t = wintypes.FILETIME()
        ok = kernel32.GetProcessTimes(
            handle,
            ctypes.byref(creation),
            ctypes.byref(exit_t),
            ctypes.byref(kernel_t),
            ctypes.byref(user_t),
        )
        if not ok:
            return None
        return (creation.dwHighDateTime << 32) | creation.dwLowDateTime
    finally:
        kernel32.CloseHandle(handle)


def _process_name_for_pid(pid: int) -> str:
    if not _is_win32() or pid <= 0:
        return ""
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(512)
        size = wintypes.DWORD(512)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            full = buf.value
            return full.rsplit("\\", 1)[-1]
        return ""
    finally:
        kernel32.CloseHandle(handle)


def _label(target: TargetBinding) -> str:
    from app.nexus.infrastructure.situation import safe_title

    return safe_title(target.title, target.process_name)


def _private_refusal(target: TargetBinding) -> dict[str, Any] | None:
    """Never send input to a window whose title looks like it holds a secret."""
    from app.core.owner_privacy import is_denied
    from app.nexus.infrastructure.situation import is_private_title

    if is_denied(target.title, target.process_name):
        return {
            "ok": False,
            "blocked": "owner_denylist",
            "reason": f"The owner put {target.process_name or 'this app'} on the Deny-List, so ULTRON will not read or use it.",
        }
    if is_private_title(target.title):
        return {
            "ok": False,
            "blocked": "private_window",
            "reason": (
                f"The {target.process_name or 'target'} window that is open looks private "
                "(its title mentions a password, PIN or account), so ULTRON will not type or click in it. "
                "Open a new window or a file instead."
            ),
        }
    return None


def find_target_binding(target_app: str) -> TargetBinding | None:
    """Find a visible top-level window matching `target_app` and bind (pid, start_time).

    A window ULTRON opened itself for this app wins over other windows of the same app.
    """
    if not _is_win32():
        return None
    import win32gui
    import win32process

    needle = normalize_app_key(target_app)
    if not needle:
        return None

    from app.nexus.infrastructure.situation import remembered_window

    mine = remembered_window(needle)
    if mine and win32gui.IsWindow(mine) and win32gui.IsWindowVisible(mine):
        _, pid = win32process.GetWindowThreadProcessId(mine)
        if pid:
            return TargetBinding(
                pid=pid,
                start_time=get_process_start_time(pid) or 0,
                hwnd=mine,
                title=(win32gui.GetWindowText(mine) or "").strip(),
                process_name=_process_name_for_pid(pid),
            )

    candidates: list[TargetBinding] = []

    def _enum_cb(hwnd: int, _: Any) -> bool:
        if not win32gui.IsWindowVisible(hwnd):
            return True
        title = (win32gui.GetWindowText(hwnd) or "").strip()
        if not title:
            return True
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        if not pid:
            return True
        proc_name = _process_name_for_pid(pid)
        proc_key = normalize_app_key(proc_name)
        title_lower = title.lower()
        if proc_key == needle or needle in proc_key or needle in title_lower:
            st = get_process_start_time(pid) or 0
            candidates.append(
                TargetBinding(
                    pid=pid,
                    start_time=st,
                    hwnd=hwnd,
                    title=title,
                    process_name=proc_name,
                )
            )
        return True

    win32gui.EnumWindows(_enum_cb, None)
    # Prefer exact process-name match first
    for c in candidates:
        if normalize_app_key(c.process_name) == needle:
            return c
    return candidates[0] if candidates else None


def owned_by_binding(hwnd: int, target: TargetBinding) -> bool:
    """Verify HWND still belongs to the bound PID AND creation timestamp."""
    if not _is_win32() or not hwnd:
        return False
    import win32process

    _, pid = win32process.GetWindowThreadProcessId(hwnd)
    if pid != target.pid:
        return False
    cur_start = get_process_start_time(pid) or 0
    if target.start_time and cur_start != target.start_time:
        return False
    return True


def _resolve_focus_hwnd(target: TargetBinding) -> int:
    """Find the target thread's focus/caret/active control HWND (validated by PID)."""
    import win32gui

    class GUITHREADINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("flags", wintypes.DWORD),
            ("hwndActive", wintypes.HWND),
            ("hwndFocus", wintypes.HWND),
            ("hwndCapture", wintypes.HWND),
            ("hwndMenuOwner", wintypes.HWND),
            ("hwndMoveSize", wintypes.HWND),
            ("hwndCaret", wintypes.HWND),
            ("rcCaret", wintypes.RECT),
        ]

    user32 = ctypes.windll.user32
    thread_id = user32.GetWindowThreadProcessId(target.hwnd, None)
    gui = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
    if user32.GetGUIThreadInfo(thread_id, ctypes.byref(gui)):
        for cand in (gui.hwndFocus, gui.hwndCaret, gui.hwndActive):
            if cand:
                h = int(cand)
                if win32gui.IsWindow(h) and owned_by_binding(h, target):
                    return h
    return target.hwnd


def background_click(
    *,
    target_app: str,
    x: int,
    y: int,
    button: str = "left",
    clicks: int = 1,
) -> dict[str, Any]:
    """Post mouse click(s) to the target window WITHOUT moving the user's mouse or stealing focus."""
    if not _is_win32():
        return {"ok": False, "reason": "Windows only"}
    target = find_target_binding(target_app)
    if target is None:
        return {"ok": False, "reason": f"Target window '{target_app}' not found"}
    refusal = _private_refusal(target)
    if refusal:
        return refusal

    user32 = ctypes.windll.user32
    pt = wintypes.POINT(int(x), int(y))
    hwnd_at_pt = int(user32.WindowFromPoint(pt))
    if not owned_by_binding(hwnd_at_pt, target):
        # Also allow mapping against the bound top window when obscured behind foreground windows
        rect = wintypes.RECT()
        user32.GetWindowRect(target.hwnd, ctypes.byref(rect))
        if not (rect.left <= pt.x <= rect.right and rect.top <= pt.y <= rect.bottom):
            return {
                "ok": False,
                "reason": f"Point ({x}, {y}) is outside '{_label(target)}' (pid={target.pid})",
            }
        hwnd_at_pt = target.hwnd

    client_pt = wintypes.POINT(pt.x, pt.y)
    user32.ScreenToClient(hwnd_at_pt, ctypes.byref(client_pt))
    lp = make_point_lparam(client_pt.x, client_pt.y)

    btn = (button or "left").lower()
    if btn == "right":
        down_msg, up_msg, mk = WM_RBUTTONDOWN, WM_RBUTTONUP, MK_RBUTTON
    elif btn == "middle":
        down_msg, up_msg, mk = WM_MBUTTONDOWN, WM_MBUTTONUP, MK_MBUTTON
    else:
        down_msg, up_msg, mk = WM_LBUTTONDOWN, WM_LBUTTONUP, MK_LBUTTON

    count = max(1, min(3, int(clicks or 1)))
    for i in range(count):
        user32.PostMessageW(hwnd_at_pt, down_msg, mk, lp)
        time.sleep(0.025)
        user32.PostMessageW(hwnd_at_pt, up_msg, 0, lp)
        if i + 1 < count:
            time.sleep(0.05)

    return {
        "ok": True,
        "mode": "background_post_message",
        "target_title": _label(target),
        "process": target.process_name,
        "hwnd": hwnd_at_pt,
        "client_xy": [client_pt.x, client_pt.y],
        "clicks": count,
        "cursor_hijacked": False,
    }


def background_scroll(
    *,
    target_app: str,
    x: int = 0,
    y: int = 0,
    dx: int = 0,
    dy: int = 0,
) -> dict[str, Any]:
    """Post mouse wheel messages directly to `target_app` without stealing cursor or focus."""
    if not _is_win32():
        return {"ok": False, "reason": "Windows only"}
    target = find_target_binding(target_app)
    if target is None:
        return {"ok": False, "reason": f"Target window '{target_app}' not found"}
    refusal = _private_refusal(target)
    if refusal:
        return refusal

    user32 = ctypes.windll.user32
    hwnd_target = target.hwnd
    if x or y:
        pt = wintypes.POINT(int(x), int(y))
        under = int(user32.WindowFromPoint(pt))
        if owned_by_binding(under, target):
            hwnd_target = under
    else:
        rect = wintypes.RECT()
        user32.GetWindowRect(target.hwnd, ctypes.byref(rect))
        x = (rect.left + rect.right) // 2
        y = (rect.top + rect.bottom) // 2

    lp = make_point_lparam(int(x), int(y))
    if dy:
        delta = max(-32000, min(32000, int(dy) * WHEEL_DELTA))
        wp = ((delta & 0xFFFF) << 16)
        user32.PostMessageW(hwnd_target, WM_MOUSEWHEEL, wp, lp)
    if dx:
        delta = max(-32000, min(32000, -int(dx) * WHEEL_DELTA))
        wp = ((delta & 0xFFFF) << 16)
        user32.PostMessageW(hwnd_target, WM_MOUSEHWHEEL, wp, lp)

    return {
        "ok": True,
        "mode": "background_scroll",
        "target_title": _label(target),
        "dx": dx,
        "dy": dy,
        "cursor_hijacked": False,
    }


def background_type(
    *,
    target_app: str,
    text: str,
    press_enter: bool = False,
) -> dict[str, Any]:
    """Post WM_CHAR UTF-16 keystrokes directly to the target window's active control."""
    if not _is_win32():
        return {"ok": False, "reason": "Windows only"}
    target = find_target_binding(target_app)
    if target is None:
        return {"ok": False, "reason": f"Target window '{target_app}' not found"}
    refusal = _private_refusal(target)
    if refusal:
        return refusal

    # Planners sometimes send "false" as text; only a real yes may press Enter.
    if isinstance(press_enter, str):
        press_enter = press_enter.strip().lower() in {"true", "1", "yes"}
    hwnd = _resolve_focus_hwnd(target)
    user32 = ctypes.windll.user32
    encoded = (text or "").encode("utf-16-le")
    units = [int.from_bytes(encoded[i : i + 2], "little") for i in range(0, len(encoded), 2)]
    for unit in units:
        if unit == 10:  # \n -> Enter
            scan = user32.MapVirtualKeyW(VK_RETURN, 0)
            user32.PostMessageW(hwnd, WM_KEYDOWN, VK_RETURN, make_key_lparam(WM_KEYDOWN, scan))
            user32.PostMessageW(hwnd, WM_KEYUP, VK_RETURN, make_key_lparam(WM_KEYUP, scan))
        else:
            user32.PostMessageW(hwnd, WM_CHAR, unit, 1)
        time.sleep(0.004)

    if press_enter:
        scan = user32.MapVirtualKeyW(VK_RETURN, 0)
        user32.PostMessageW(hwnd, WM_KEYDOWN, VK_RETURN, make_key_lparam(WM_KEYDOWN, scan))
        time.sleep(0.02)
        user32.PostMessageW(hwnd, WM_KEYUP, VK_RETURN, make_key_lparam(WM_KEYUP, scan))

    return {
        "ok": True,
        "mode": "background_wm_char",
        "target_title": _label(target),
        "process": target.process_name,
        "chars": len(text or ""),
        "cursor_hijacked": False,
    }


def uia_invoke_element(
    *,
    target_app: str,
    name: str | None = None,
    automation_id: str | None = None,
    value: str | None = None,
) -> dict[str, Any]:
    """Trigger Windows UIA patterns (Invoke/Toggle/SelectionItem/Value) in background."""
    if not _is_win32():
        return {"ok": False, "reason": "Windows only"}
    target = find_target_binding(target_app)
    if target is None:
        return {"ok": False, "reason": f"Target window '{target_app}' not found"}
    refusal = _private_refusal(target)
    if refusal:
        return refusal
    if not name and not automation_id:
        return {"ok": False, "reason": "Provide 'name' or 'automation_id'"}

    # Execute isolated UIA COM pattern invocation for the exact bound HWND (skipping IsPassword)
    name_esc = (name or "").replace("'", "''")
    aid_esc = (automation_id or "").replace("'", "''")
    val_esc = (value if value is not None else "").replace("'", "''")
    set_val_flag = "$true" if value is not None else "$false"

    ps = rf"""
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
$root = [System.Windows.Automation.AutomationElement]::FromHandle([IntPtr]{target.hwnd})
if (-not $root) {{ Write-Output '{{"ok":false,"reason":"HWND root unavailable"}}'; exit 0 }}
$conds = @()
if ('{aid_esc}' -ne '') {{ $conds += New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::AutomationIdProperty, '{aid_esc}') }}
if ('{name_esc}' -ne '') {{ $conds += New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::NameProperty, '{name_esc}') }}
$cond = if ($conds.Count -gt 1) {{ New-Object System.Windows.Automation.AndCondition($conds) }} else {{ $conds[0] }}
$el = $root.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $cond)
if (-not $el) {{ Write-Output '{{"ok":false,"reason":"UIA element not found"}}'; exit 0 }}
if ($el.Current.IsPassword) {{ Write-Output '{{"ok":false,"reason":"Blocked: password element"}}'; exit 0 }}
$acted = $false
if ({set_val_flag}) {{
  $vp = $null
  if ($el.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$vp)) {{
    $vp.SetValue('{val_esc}'); $acted = 'value'
  }}
}}
if (-not $acted) {{
  $p = $null
  if ($el.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$p)) {{ $p.Invoke(); $acted = 'invoke' }}
  elseif ($el.TryGetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern, [ref]$p)) {{ $p.Toggle(); $acted = 'toggle' }}
  elseif ($el.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern, [ref]$p)) {{ $p.Select(); $acted = 'select' }}
  elseif ($el.TryGetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern, [ref]$p)) {{ $p.Expand(); $acted = 'expand' }}
}}
if ($acted) {{
  Write-Output ("{{""ok"":true,""pattern"":""$acted"",""name"":""$($el.Current.Name -replace '""','')""}}")
}} else {{
  Write-Output '{{"ok":false,"reason":"No supported UIA background pattern on element"}}'
}}
"""
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
        capture_output=True,
        text=True,
        timeout=10,
    )
    out = (proc.stdout or "").strip().splitlines()
    if out:
        import json

        try:
            res = json.loads(out[-1])
            res["target_title"] = _label(target)
            res["cursor_hijacked"] = False
            return res
        except Exception:
            pass
    return {"ok": False, "reason": (proc.stderr or "UIA invocation failed")[:240]}


def composite_windows_on_black(
    screen_w: int,
    screen_h: int,
    layers: list[tuple[int, int, Image.Image]],
) -> Image.Image:
    """Freefall frame.rs Private compositing: paint ONLY target app windows onto pure black."""
    canvas = Image.new("RGB", (max(1, screen_w), max(1, screen_h)), (0, 0, 0))
    for left, top, layer_img in layers:
        rgb = layer_img.convert("RGB")
        canvas.paste(rgb, (int(left), int(top)))
    return canvas


def bring_to_front(target_app: str) -> bool:
    """Put the app's window in front, because real key, mouse and wheel input goes to whatever is in front."""
    if not _is_win32():
        return False
    import time

    import win32con
    import win32gui
    import win32process

    target = find_target_binding(target_app)
    if target is None or _private_refusal(target):
        return False

    def in_front() -> bool:
        return win32process.GetWindowThreadProcessId(win32gui.GetForegroundWindow())[1] == target.pid

    if in_front():
        return True
    user32 = ctypes.windll.user32
    try:
        if win32gui.IsIconic(target.hwnd):
            win32gui.ShowWindow(target.hwnd, win32con.SW_RESTORE)
        # Windows lets only the thread that owns the front window hand the front over.
        mine = ctypes.windll.kernel32.GetCurrentThreadId()
        front = win32process.GetWindowThreadProcessId(win32gui.GetForegroundWindow())[0]
        joined = bool(front and front != mine and user32.AttachThreadInput(mine, front, True))
        try:
            win32gui.BringWindowToTop(target.hwnd)
            win32gui.SetForegroundWindow(target.hwnd)
        finally:
            if joined:
                user32.AttachThreadInput(mine, front, False)
    except Exception as exc:
        logger.info("bring_to_front failed: %s", type(exc).__name__)
    for _ in range(10):
        if in_front():
            return True
        time.sleep(0.1)
    return False


def capture_private_window(*, target_app: str, max_edge: int = 1280) -> dict[str, Any]:
    """Capture ONLY windows belonging to `target_app`, masking the rest of the desktop black."""
    if not _is_win32():
        return {"ok": False, "reason": "Windows only"}
    import win32gui
    import win32ui
    import win32con
    import win32process
    from app.nexus.application.orchestrator import is_sensitive_window

    target = find_target_binding(target_app)
    if target is None:
        return {"ok": False, "reason": f"Target window '{target_app}' not found"}
    refusal = _private_refusal(target)
    if refusal:
        return refusal
    if is_sensitive_window(target.title, target.process_name):
        return {"ok": False, "blocked": "sensitive_window", "reason": f"Blocked sensitive window '{_label(target)}'"}

    user32 = ctypes.windll.user32
    screen_w = int(user32.GetSystemMetrics(0) or 1920)
    screen_h = int(user32.GetSystemMetrics(1) or 1080)

    win_rects: list[tuple[int, tuple[int, int, int, int]]] = []

    def _collect(hwnd: int, _: Any) -> bool:
        if not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd):
            return True
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        if pid != target.pid:
            return True
        rect = win32gui.GetWindowRect(hwnd)
        w = rect[2] - rect[0]
        h = rect[3] - rect[1]
        if w > 8 and h > 8:
            win_rects.append((hwnd, rect))
        return True

    win32gui.EnumWindows(_collect, None)
    if not win_rects:
        return {"ok": False, "reason": f"No visible non-minimized windows for '{target_app}'"}

    layers: list[tuple[int, int, Image.Image]] = []
    # Paint bottom-to-top order
    for hwnd, (left, top, right, bottom) in reversed(win_rects):
        w = max(1, right - left)
        h = max(1, bottom - top)
        hwnd_dc = win32gui.GetWindowDC(hwnd)
        mfc_dc = win32ui.CreateDCFromHandle(hwnd_dc)
        save_dc = mfc_dc.CreateCompatibleDC()
        bmp = win32ui.CreateBitmap()
        bmp.CreateCompatibleBitmap(mfc_dc, w, h)
        save_dc.SelectObject(bmp)
        ok_print = ctypes.windll.user32.PrintWindow(hwnd, save_dc.GetSafeHdc(), PW_RENDERFULLCONTENT)
        if not ok_print:
            save_dc.BitBlt((0, 0), (w, h), mfc_dc, (0, 0), win32con.SRCCOPY)
        bmp_info = bmp.GetInfo()
        bmp_bits = bmp.GetBitmapBits(True)
        img = Image.frombuffer(
            "RGB",
            (bmp_info["bmWidth"], bmp_info["bmHeight"]),
            bmp_bits,
            "raw",
            "BGRX",
            0,
            1,
        )
        layers.append((left, top, img))
        win32gui.DeleteObject(bmp.GetHandle())
        save_dc.DeleteDC()
        mfc_dc.DeleteDC()
        win32gui.ReleaseDC(hwnd, hwnd_dc)

    composited = composite_windows_on_black(screen_w, screen_h, layers)
    long_edge = max(composited.width, composited.height)
    if long_edge > max_edge:
        scale = max_edge / long_edge
        composited = composited.resize(
            (max(1, round(composited.width * scale)), max(1, round(composited.height * scale))),
            Image.Resampling.BILINEAR,
        )
    buf = io.BytesIO()
    composited.save(buf, format="JPEG", quality=70)
    return {
        "ok": True,
        "private_mode": True,
        "target_title": _label(target),
        "process_name": target.process_name,
        "width": composited.width,
        "height": composited.height,
        "image_base64": base64.b64encode(buf.getvalue()).decode("ascii"),
    }
