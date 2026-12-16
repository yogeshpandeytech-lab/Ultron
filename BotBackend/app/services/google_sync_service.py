"""Google data ingestion helper for ULTRON's local SQLite/JSON knowledge store.

Stores synced Google Calendar metadata/events in ``BotBackend/data/google_sync.db``
(and optionally projects calendar events into ``OrganizerService``) so ULTRON can
recall operator calendar context offline without leaking secrets.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.core.sanitizer import mask_secrets
from app.services.organizer_service import OrganizerService, get_organizer_service

_DATA_DIR = Path(__file__).resolve().parents[2] / "data"
_DEFAULT_DB_PATH = _DATA_DIR / "google_sync.db"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class GoogleSyncStore:
    """SQLite-backed store for synced Google Calendar accounts and events."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = Path(db_path) if db_path else _DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS google_calendars (
                    id TEXT PRIMARY KEY,
                    summary TEXT NOT NULL,
                    timezone TEXT NOT NULL,
                    is_primary INTEGER NOT NULL DEFAULT 0,
                    raw_json TEXT NOT NULL,
                    synced_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS google_events (
                    id TEXT PRIMARY KEY,
                    calendar_id TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    start_time TEXT NOT NULL,
                    end_time TEXT NOT NULL,
                    raw_json TEXT NOT NULL,
                    synced_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS google_emails (
                    id TEXT PRIMARY KEY,
                    thread_id TEXT NOT NULL DEFAULT '',
                    sender TEXT NOT NULL DEFAULT '',
                    subject TEXT NOT NULL DEFAULT '',
                    snippet TEXT NOT NULL DEFAULT '',
                    date_str TEXT NOT NULL DEFAULT '',
                    synced_at TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def ingest_calendar_snapshot(
        self,
        calendars: list[dict[str, Any]],
        events: list[dict[str, Any]],
        organizer: OrganizerService | None = None,
    ) -> dict[str, int]:
        now = _utc_now_iso()
        org = organizer or get_organizer_service()
        cal_count = 0
        evt_count = 0

        with self._connect() as conn:
            for cal in calendars:
                cid = str(cal.get("id") or "").strip()
                if not cid:
                    continue
                summary, _ = mask_secrets(str(cal.get("summary") or cid))
                tz = str(cal.get("timeZone") or "UTC")
                is_primary = 1 if cal.get("primary") else 0
                conn.execute(
                    """
                    INSERT INTO google_calendars (id, summary, timezone, is_primary, raw_json, synced_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        summary=excluded.summary,
                        timezone=excluded.timezone,
                        is_primary=excluded.is_primary,
                        raw_json=excluded.raw_json,
                        synced_at=excluded.synced_at
                    """,
                    (cid, summary, tz, is_primary, json.dumps(cal, ensure_ascii=False), now),
                )
                cal_count += 1

            for ev in events:
                eid = str(ev.get("id") or "").strip()
                if not eid:
                    continue
                cal_id = str(ev.get("calendarId") or "primary")
                summary, _ = mask_secrets(str(ev.get("summary") or "Calendar Event"))
                desc, _ = mask_secrets(str(ev.get("description") or ""))
                start_obj = ev.get("start") if isinstance(ev.get("start"), dict) else {}
                end_obj = ev.get("end") if isinstance(ev.get("end"), dict) else {}
                start_t = str(start_obj.get("dateTime") or start_obj.get("date") or "")
                end_t = str(end_obj.get("dateTime") or end_obj.get("date") or "")
                conn.execute(
                    """
                    INSERT INTO google_events (id, calendar_id, summary, description, start_time, end_time, raw_json, synced_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        calendar_id=excluded.calendar_id,
                        summary=excluded.summary,
                        description=excluded.description,
                        start_time=excluded.start_time,
                        end_time=excluded.end_time,
                        raw_json=excluded.raw_json,
                        synced_at=excluded.synced_at
                    """,
                    (eid, cal_id, summary, desc, start_t, end_t, json.dumps(ev, ensure_ascii=False), now),
                )
                evt_count += 1

                if start_t:
                    due_date = start_t[:10]
                    due_time = start_t[11:16] if len(start_t) >= 16 and "T" in start_t else None
                    existing = [t for t in org.list_tasks(due_date) if t.get("title") == summary]
                    if not existing:
                        org.create_task(
                            title=summary,
                            notes=desc,
                            category="google_calendar",
                            due_date=due_date,
                            due_time=due_time,
                            recurrence="none",
                        )
            conn.commit()

        return {"calendars": cal_count, "events": evt_count}

    def list_calendars(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT id, summary, timezone, is_primary, synced_at FROM google_calendars").fetchall()
            return [dict(r) for r in rows]

    def list_events(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT id, calendar_id, summary, description, start_time, end_time, synced_at FROM google_events").fetchall()
            return [dict(r) for r in rows]

    def ingest_gmail_messages(self, messages: list[dict[str, Any]]) -> int:
        now = _utc_now_iso()
        count = 0
        with self._connect() as conn:
            for msg in messages:
                if not isinstance(msg, dict):
                    continue
                mid = str(msg.get("id") or msg.get("messageId") or "").strip()
                if not mid:
                    continue
                tid = str(msg.get("threadId") or "")
                sender, _ = mask_secrets(str(msg.get("from") or msg.get("sender") or ""))
                subject, _ = mask_secrets(str(msg.get("subject") or "(No Subject)"))
                snippet, _ = mask_secrets(str(msg.get("snippet") or msg.get("body") or "")[:500])
                date_str = str(msg.get("date") or msg.get("internalDate") or "")
                conn.execute(
                    """
                    INSERT INTO google_emails (id, thread_id, sender, subject, snippet, date_str, synced_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        thread_id=excluded.thread_id,
                        sender=excluded.sender,
                        subject=excluded.subject,
                        snippet=excluded.snippet,
                        date_str=excluded.date_str,
                        synced_at=excluded.synced_at
                    """,
                    (mid, tid, sender, subject, snippet, date_str, now),
                )
                count += 1
            conn.commit()
        return count

    def list_emails(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT id, thread_id, sender, subject, snippet, date_str, synced_at FROM google_emails").fetchall()
            return [dict(r) for r in rows]
