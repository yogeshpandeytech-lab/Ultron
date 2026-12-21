"""Pause, resume or skip what is playing, through Windows' own media controls, and check that it happened."""
from __future__ import annotations

import subprocess
import time
from typing import Any

from app.nexus.infrastructure.situation import _MEDIA_SCRIPT, media_sessions

_CALLS = {"pause": "TryPauseAsync", "play": "TryPlayAsync", "next": "TrySkipNextAsync", "previous": "TrySkipPreviousAsync"}
_WANTED = {"pause": "Paused", "play": "Playing"}


def _pick(sessions: list[dict[str, str]], action: str) -> dict[str, str] | None:
    """The session the user means: the playing one to pause or skip, else the first that can change."""
    playing = [s for s in sessions if s["status"] == "Playing"]
    if action == "play":
        return next((s for s in sessions if s["status"] != "Playing"), None)
    return playing[0] if playing else None


def _send(app: str, action: str) -> None:
    head = _MEDIA_SCRIPT.split("foreach($s in", 1)[0]
    quoted = app.replace("'", "''")
    status = "-ne 'Playing'" if action == "play" else "-eq 'Playing'"
    script = head + (
        "foreach($s in (waitOp ($managerType::RequestAsync()) $managerType).GetSessions()){\n"
        f"  if($s.SourceAppUserModelId -eq '{quoted}' -and \"$($s.GetPlaybackInfo().PlaybackStatus)\" {status}){{\n"
        f"    [void](waitOp ($s.{_CALLS[action]}()) ([bool])); break }}\n}}"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW,
    )


def control_media(action: str, timeout_s: float = 15.0) -> dict[str, Any]:
    action = (action or "").strip().lower()
    if action not in _CALLS:
        return {"ok": False, "reason": "action must be pause, play, next or previous."}
    before = media_sessions()
    target = _pick(before, action)
    if target is None:
        if action == "play" and before:
            return {"ok": True, "verified": True, "summary": f"Already playing: {before[0]['title']}"}
        if action == "pause" and before:
            return {"ok": True, "verified": True, "summary": f"Already paused: {before[0]['title']}"}
        return {"ok": False, "reason": "Nothing is open in a player that Windows can control."}
    _send(target["app"], action)
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        for now in (s for s in media_sessions() if s["app"] == target["app"]):
            if action in _WANTED and now["title"] == target["title"] and now["status"] == _WANTED[action]:
                return {"ok": True, "verified": True, "summary": f"{_WANTED[action]}: {now['title']}"}
            if action not in _WANTED and now["title"] != target["title"]:
                return {"ok": True, "verified": True, "summary": f"Now on: {now['title']}"}
        time.sleep(0.4)
    return {"ok": False, "verified": False, "reason": f"Sent '{action}', but Windows does not show any change."}
