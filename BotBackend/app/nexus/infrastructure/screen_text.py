"""Tell the planner what is on a window: named controls plus text read by Windows' own OCR.

Both run on this PC, need no model download and give exact click positions, so a step
never has to guess where a button is. Other apps on the screen are masked out.
"""

from __future__ import annotations

import base64
import difflib
import json
import logging
import os
import re
import subprocess
import tempfile
from typing import Any

logger = logging.getLogger(__name__)

MAX_ITEMS = 45

# Windows.Media.Ocr has no plain Python binding, so a short PowerShell script calls it.
_OCR_SCRIPT = r"""
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[void][Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
[void][Windows.Graphics.Imaging.BitmapDecoder,Windows.Foundation,ContentType=WindowsRuntime]
[void][Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$asTask=([System.WindowsRuntimeSystemExtensions].GetMethods()|Where-Object{$_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'})[0]
function Wait-Op($op,$type){$t=$asTask.MakeGenericMethod($type).Invoke($null,@($op));[void]$t.Wait(15000);$t.Result}
$f=Wait-Op ([Windows.Storage.StorageFile]::GetFileFromPathAsync($env:ULTRON_OCR_IMAGE)) ([Windows.Storage.StorageFile])
$s=Wait-Op ($f.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$d=Wait-Op ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($s)) ([Windows.Graphics.Imaging.BitmapDecoder])
$b=Wait-Op ($d.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$e=[Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
$r=Wait-Op ($e.RecognizeAsync($b)) ([Windows.Media.Ocr.OcrResult])
$s.Dispose()
$out=@(foreach($l in $r.Lines){foreach($w in $l.Words){$q=$w.BoundingRect;,@($l.Text,$w.Text,[int]$q.X,[int]$q.Y,[int]$q.Width,[int]$q.Height)}})
ConvertTo-Json -InputObject $out -Compress -Depth 4
"""


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", (text or "").casefold())


def match_score(label: str, wanted: str) -> float:
    """1.0 = same words, 0 = nothing in common."""
    have, want = _words(label), _words(wanted)
    if not have or not want:
        return 0.0
    if have == want:
        return 1.0
    hit = sum(1 for w in want if any(w == h or (len(w) > 3 and difflib.SequenceMatcher(None, w, h).ratio() >= 0.8) for h in have))
    share = hit / len(want)
    return 0.0 if share < 0.5 else share * (0.95 - min(0.35, 0.02 * max(0, len(have) - len(want))))


def group_words(rows: list[list[Any]], scale: float) -> list[dict[str, Any]]:
    """Join OCR words into pieces that belong together.

    OCR returns a whole row as one line, so a row of buttons would otherwise become one
    piece whose middle is none of them. A wide gap starts a new piece.
    """
    items: list[dict[str, Any]] = []
    last_line, box, text = None, None, []

    def flush() -> None:
        if box and text:
            x1, y1, x2, y2 = box
            items.append({
                "kind": "text", "name": " ".join(text)[:90],
                "x": round((x1 + x2) / 2 * scale), "y": round((y1 + y2) / 2 * scale),
            })

    for line, word, x, y, w, h in rows:
        near = box is not None and line == last_line and abs(y - box[1]) < h and 0 <= x - box[2] + 2 < max(10, 1.1 * h)
        if not near:
            flush()
            box, text = [x, y, x + w, y + h], []
        text.append(str(word))
        box = [min(box[0], x), min(box[1], y), max(box[2], x + w), max(box[3], y + h)]
        last_line = line
    flush()
    return items


def _ocr(image_base64: str, screen_w: int) -> list[dict[str, Any]]:
    import io

    from PIL import Image

    image = Image.open(io.BytesIO(base64.b64decode(image_base64.split(",")[-1]))).convert("RGB")
    scale = screen_w / image.width
    box = image.getbbox()  # everything outside the window is black: reading it would only cost time
    if not box:
        return []
    crop = image.crop(box)
    grow = 2 if max(crop.size) <= 1300 else 1  # small UI text reads better enlarged
    if grow > 1:
        crop = crop.resize((crop.width * grow, crop.height * grow), Image.LANCZOS)
    handle, path = tempfile.mkstemp(suffix=".png", prefix="ultron_ocr_")
    os.close(handle)
    try:
        crop.save(path, "PNG", compress_level=1)
        run = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _OCR_SCRIPT],
            capture_output=True, timeout=50, env={**os.environ, "ULTRON_OCR_IMAGE": path},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if run.returncode != 0:
            raise RuntimeError(run.stderr.decode("utf-8", "replace")[:200])
        rows = json.loads(run.stdout.decode("utf-8", "replace").strip() or "[]")
    finally:
        os.unlink(path)  # a picture of the user's screen must not stay on disk
    rows = [[t, w, x / grow + box[0], y / grow + box[1], cw / grow, ch / grow] for t, w, x, y, cw, ch in rows]
    return group_words(rows, scale)


def _controls(hwnd: int) -> list[dict[str, Any]]:
    import comtypes

    from app.nexus.infrastructure.windows_ui_step import _Window

    comtypes.CoInitialize()  # this runs in a worker thread
    try:
        out = []
        for c in _Window(hwnd).scan():
            if not c.kind or c.kind in {"Text", "Document"} or not c.name or c.hidden or c.password:
                continue
            try:
                r = c.el.CurrentBoundingRectangle
            except Exception:
                continue  # the control went away while the window was being read
            if r.right - r.left < 3 or r.bottom - r.top < 3:
                continue
            out.append({
                "kind": c.kind, "name": c.name[:90], "x": (r.left + r.right) // 2, "y": (r.top + r.bottom) // 2,
                "enabled": c.enabled,
            })
        return out
    finally:
        comtypes.CoUninitialize()


# Models ask for a box by what it does ("text input box for typing a message"), not by its name ("Prompt").
# Such a request also matches every control you can type into.
_TYPING_KINDS = frozenset({"Edit", "ComboBox"})
_TYPING_WORDS_RE = re.compile(
    r"\b(input|text ?box|text ?field|message box|chat box|prompt box|search box|composer|typ(e|ing)|write|likh)", re.I,
)


# A terminal box runs whatever is typed into it as a command. Live, ULTRON took the Claude app's
# "Terminal input" box for its chat box; it may only match when the request itself names a terminal.
_COMMAND_BOX_RE = re.compile(r"terminal|console|powershell|command prompt|\bcmd\b|shell", re.I)


def _find_score(item: dict[str, Any], find: str) -> float:
    score = match_score(item["name"], find)
    if item["kind"] in _TYPING_KINDS and _TYPING_WORDS_RE.search(find):
        if _COMMAND_BOX_RE.search(item["name"]) and not _COMMAND_BOX_RE.search(find):
            return min(score, 0.3)
        score = max(score, 0.9)
    return score


def choose_items(items: list[dict[str, Any]], find: str = "", limit: int = MAX_ITEMS) -> list[dict[str, Any]]:
    """Best matches first when looking for something, otherwise an even picture of the window."""
    seen: set[tuple[str, int, int]] = set()
    unique = []
    for item in items:
        key = (" ".join(_words(item["name"])), item["x"] // 25, item["y"] // 25)
        if key[0] and key not in seen:
            seen.add(key)
            unique.append(item)
    if find:
        scored = [(_find_score(i, find), i) for i in unique]
        # A real control beats plain text with the same words.
        hits = sorted((s for s in scored if s[0] > 0), key=lambda s: (-s[0], s[1]["kind"] == "text"))
        return [i for _, i in hits[:12]]
    return unique[:limit]


def window_state(target_app: str) -> tuple[str, frozenset[str]]:
    """Title and control names of a window, to tell whether a click changed anything."""
    from app.nexus.infrastructure.windows_background import find_target_binding

    binding = find_target_binding(target_app)
    if binding is None:
        return "", frozenset()
    try:
        names = frozenset(c["name"] for c in _controls(int(binding.hwnd)))
    except Exception:
        names = frozenset()
    return binding.title, names


def click_target(where: str) -> str:
    """The window a spoken click is about: the app that was named, otherwise the one the user is looking at."""
    from app.nexus.infrastructure.windows_background import find_target_binding

    if where and find_target_binding(where) is not None:
        return where
    return _front_window()


def _visible_links(target: str) -> list[str]:
    from app.nexus.infrastructure.windows_background import find_target_binding

    binding = find_target_binding(target)
    try:
        controls = _controls(int(binding.hwnd)) if binding else []
    except Exception:
        controls = []
    links = [c["name"] for c in controls if c["kind"] == "Hyperlink"]
    return list(dict.fromkeys(links or [c["name"] for c in controls if c["kind"] in {"Button", "ListItem", "TabItem"}]))


def missing_text(name: str, title: str, visible: list[str]) -> str:
    from app.nexus.infrastructure.situation import safe_title

    text = f"'{name}' is not on this window ({safe_title(title)}), so nothing was clicked."
    short = [v for v in visible if len(v) <= 30][:8]
    return text + (f" I can see: {', '.join(short)}." if short else "")


def click_and_check(target: str, name: str) -> dict[str, Any]:
    """Press a named control and report what changed in the window; never claims more than was seen."""
    import time

    from app.nexus.infrastructure.windows_ui_step import _NEEDS_EXACT_NAME, ui_step

    if re.search(_NEEDS_EXACT_NAME, name, re.IGNORECASE):
        return {"ok": False, "reason": "This sends, deletes or pays. Use ui.step, which asks the user first where needed."}
    title, names = window_state(target)
    res = ui_step(target_app=target, do="click", name=name, timeout_s=6.0)
    if not res.get("ok"):
        if res.get("stage") == "find" and str(res.get("reason") or "").startswith("No control named"):
            seen = read_window(target, name)
            if seen.get("found"):
                res["reason"] = f"{res['reason']} {seen['summary']}"
            elif seen.get("ok"):
                res["missing"] = True
                res["reason"] = missing_text(name, title, _visible_links(target))
        return res
    from app.nexus.infrastructure.situation import safe_title
    from app.nexus.infrastructure.windows_background import find_target_binding

    binding = find_target_binding(target)
    process = binding.process_name if binding else target
    for _ in range(12):
        time.sleep(0.5)
        # The title may have changed, so the app is looked up by its process after the click.
        now_title, now_names = window_state(target if binding else process)
        if now_title and (now_title != title or len(names ^ now_names) > 3):
            time.sleep(0.5)
            res["verified"] = True
            res["summary"] = f"Clicked '{res.get('name') or name}'. The window now shows: {safe_title(window_state(target)[0] or now_title)}"
            return res
    res["verified"] = False
    res["note"] = "Pressed, but nothing on the window changed."
    return res


def _front_window() -> str:
    """The window the user works in: the front-most one that is not ULTRON itself."""
    from app.nexus.infrastructure.situation import list_windows

    for w in list_windows(limit=30):
        if not w["minimized"] and not w["private"] and "ultron" not in w["process"].lower():
            return w["title"]
    return ""


def read_window(target_app: str = "", find: str = "", with_image: bool = False) -> dict[str, Any]:
    import ctypes

    from app.nexus.infrastructure.windows_background import capture_private_window, find_target_binding

    target = (target_app or "").strip() or _front_window()
    if not target:
        return {"ok": False, "reason": "No window to read. Open the app first."}
    shot = capture_private_window(target_app=target, max_edge=2560)  # also refuses private and denied windows
    if not shot.get("ok"):
        return {k: v for k, v in shot.items() if k != "image_base64"}
    binding = find_target_binding(target)
    items: list[dict[str, Any]] = []
    try:
        items = _controls(int(binding.hwnd)) if binding else []
    except Exception as exc:
        logger.info("screen.read: controls unavailable: %s", type(exc).__name__)
    if not (find and any(_find_score(i, find) >= 0.9 for i in items)):
        try:
            screen_w = int(ctypes.windll.user32.GetSystemMetrics(0) or shot["width"])
            items += _ocr(str(shot["image_base64"]), screen_w)
        except Exception as exc:
            logger.warning("screen.read: OCR failed: %s", type(exc).__name__)
    chosen = choose_items(items, find)
    lines = [
        f"{i['kind']} \"{i['name']}\" at ({i['x']},{i['y']})" + ("" if i.get("enabled", True) else " disabled")
        for i in chosen
    ]
    head = f"Window: {shot.get('target_title')}\n"
    if find and not chosen:
        # Show what IS there, so the next step picks a real element instead of scrolling blind.
        head += f"'{find}' is not visible in this window. What the window shows:\n"
        lines = [
            f"{i['kind']} \"{i['name']}\" at ({i['x']},{i['y']})" for i in choose_items(items)[:30]
        ]
    elif find and _find_score(chosen[0], find) < 0.9:
        head += f"No exact '{find}' here. The closest names are only similar, they may be something else:\n"
    out: dict[str, Any] = {
        "ok": bool(items), "verified": bool(items), "found": bool(chosen), "summary": head + "\n".join(lines),
    }
    if not items:
        out["reason"] = "Nothing could be read in this window."
    if with_image:
        out["image_base64"] = shot["image_base64"]
    return out
