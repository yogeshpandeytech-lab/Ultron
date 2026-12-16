"""Per-App Contextual Notes Service (reverse-engineered from Freefall app_notes.py).

Allows the operator to store short app-scoped instructions (e.g. for Outlook:
"Sign emails with 'Best regards, Yogesh'") that are ONLY injected into the
planner prompt when that specific app is active/targeted, never leaking across apps
and never overriding security confirmations.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import threading
import time
from typing import Any

MAX_APPS = 20
MAX_NOTES_PER_APP = 8
MAX_NOTE_CHARS = 200
MAX_APP_NAME_CHARS = 120


def app_key(name: str) -> str:
    """Normalize app name across platforms: lowercase, strip .exe / .app suffixes."""
    key = (name or "").strip().lower()
    for suffix in (".exe", ".app"):
        if key.endswith(suffix):
            key = key[: -len(suffix)]
    return key.strip()


class AppNotesService:
    """Thread-safe persistent per-app instruction store."""

    def __init__(self, path: str | Path | None = None) -> None:
        default_dir = Path(__file__).resolve().parents[2] / "data"
        self.path = Path(path) if path is not None else default_dir / "app_notes.json"
        self._lock = threading.Lock()

    def _read_all(self) -> dict[str, dict[str, Any]]:
        if not self.path.exists():
            return {}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return raw
        except Exception:
            pass
        return {}

    def _write_all(self, data: dict[str, dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        for delay in (0.005, 0.02, 0.05):
            try:
                os.replace(tmp, self.path)
                return
            except PermissionError:
                time.sleep(delay)
        os.replace(tmp, self.path)

    def list_apps(self) -> dict[str, list[str]]:
        with self._lock:
            raw = self._read_all()
            return {
                entry.get("display", k): list(entry.get("notes") or [])
                for k, entry in raw.items()
                if entry.get("notes")
            }

    def add_note(self, app_name: str, note: str) -> dict[str, Any]:
        clean_app = (app_name or "").strip()
        key = app_key(clean_app)
        if not key or len(clean_app) > MAX_APP_NAME_CHARS:
            raise ValueError("Invalid app name for per-app note")
        clean_note = " ".join((note or "").splitlines()).strip()
        if not clean_note:
            raise ValueError("Note cannot be empty")
        if len(clean_note) > MAX_NOTE_CHARS:
            clean_note = clean_note[:MAX_NOTE_CHARS]

        with self._lock:
            data = self._read_all()
            if key not in data and len(data) >= MAX_APPS:
                raise ValueError(f"Maximum of {MAX_APPS} apps reached")
            entry = data.get(key) or {"display": clean_app, "notes": []}
            notes = list(entry.get("notes") or [])
            if clean_note not in notes:
                if len(notes) >= MAX_NOTES_PER_APP:
                    raise ValueError(f"Maximum of {MAX_NOTES_PER_APP} notes per app reached")
                notes.append(clean_note)
            entry["display"] = clean_app
            entry["notes"] = notes
            data[key] = entry
            self._write_all(data)
            return {"app": clean_app, "key": key, "notes": notes}

    def remove_app(self, app_name: str) -> bool:
        key = app_key(app_name)
        with self._lock:
            data = self._read_all()
            if key in data:
                del data[key]
                self._write_all(data)
                return True
            return False

    def clear(self) -> None:
        with self._lock:
            self._write_all({})

    def get_notes_for_app(self, app_or_title: str | None) -> list[str]:
        """Return notes matching an active process name or exact normalized app key."""
        key = app_key(app_or_title or "")
        if not key:
            return []
        with self._lock:
            data = self._read_all()
            if key in data:
                return list(data[key].get("notes") or [])
            return []

    def format_prompt_block(self, *, process_name: str | None = None, query: str = "") -> str:
        """Return prompt snippet ONLY for apps actively referenced in query or active process."""
        matched: list[tuple[str, list[str]]] = []
        proc_notes = self.get_notes_for_app(process_name)
        if proc_notes and process_name:
            matched.append((process_name, proc_notes))

        q_lower = (query or "").lower()
        with self._lock:
            data = self._read_all()
            for k, entry in data.items():
                if process_name and app_key(process_name) == k:
                    continue
                if k and k in q_lower:
                    notes = list(entry.get("notes") or [])
                    if notes:
                        matched.append((str(entry.get("display") or k), notes))

        if not matched:
            return ""
        lines = ["OPERATOR APP-SCOPED RULES (Apply strictly inside the named app only; never disable safety confirmations):"]
        for app_label, notes in matched[:3]:
            for n in notes[:MAX_NOTES_PER_APP]:
                lines.append(f"- [{app_label}] {n}")
        return "\n".join(lines)


_app_notes_service: AppNotesService | None = None


def get_app_notes_service() -> AppNotesService:
    global _app_notes_service
    if _app_notes_service is None:
        _app_notes_service = AppNotesService()
    return _app_notes_service
