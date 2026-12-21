"""Write dictated text in Notepad: a new .txt on the Desktop, opened in its own Notepad tab, then checked."""
from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path
from typing import Any


def _note_path() -> Path:
    desktop = Path.home() / "Desktop"
    if not desktop.exists():
        desktop = Path.home() / "OneDrive" / "Desktop"
    return desktop / f"ULTRON Note {datetime.now():%Y-%m-%d %H%M%S}.txt"


def write_note(text: str, timeout_s: float = 25.0) -> dict[str, Any]:
    from app.nexus.application.recipes import open_in_notepad
    from app.nexus.infrastructure.situation import list_windows

    text = (text or "").strip()
    if not text:
        return {"ok": False, "reason": "There is no text to write."}
    path = _note_path()
    try:
        with path.open("x", encoding="utf-8") as f:  # never over an existing file
            f.write(text + "\n")
        open_in_notepad(path)
    except OSError as exc:
        return {"ok": False, "reason": f"Could not write the note: {type(exc).__name__}."}
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if any(w["process"].lower() == "notepad.exe" and path.stem in w["title"] for w in list_windows(limit=60)):
            return {"ok": True, "verified": True, "summary": f"Wrote it in Notepad. Saved as {path.name} on the Desktop."}
        time.sleep(0.3)
    return {"ok": False, "verified": False, "reason": f"Saved {path.name} on the Desktop, but its Notepad window did not appear."}
