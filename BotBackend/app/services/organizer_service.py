"""
Personal Tasks & Daily Recurrence Organizer Service (ULT-109).

Persists tasks in a local SQLite database (`BotBackend/data/organizer.db`)
using Python's stdlib `sqlite3` so it works offline with zero external DB setup.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import date, datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

RecurrenceType = Literal["none", "daily", "weekdays", "weekly"]
VALID_RECURRENCES: frozenset[str] = frozenset({"none", "daily", "weekdays", "weekly"})

DEFAULT_DB_PATH = Path(__file__).resolve().parents[2] / "data" / "organizer.db"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_date(value: str, field_name: str = "date") -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"Invalid {field_name} '{value}': expected YYYY-MM-DD") from exc


def _validate_due_time(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    parts = cleaned.split(":")
    if len(parts) != 2:
        raise ValueError(f"Invalid due_time '{value}': expected HH:MM")
    try:
        hour = int(parts[0])
        minute = int(parts[1])
    except ValueError as exc:
        raise ValueError(f"Invalid due_time '{value}': expected HH:MM") from exc
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"Invalid due_time '{value}': expected HH:MM")
    return f"{hour:02d}:{minute:02d}"


LATE_MINUTES = 15  # an auto-run task runs at most this long after its time (see due_auto_tasks)


def _load_list(raw: str | None) -> list:
    try:
        value = json.loads(raw or "[]")
    except json.JSONDecodeError:
        return []
    return value if isinstance(value, list) else []


def _anchor_date(due_date: str | None, created_at: str) -> date:
    if due_date:
        return date.fromisoformat(due_date)
    return datetime.fromisoformat(created_at.replace("Z", "+00:00")).date()


class OrganizerService:
    """SQLite-backed personal task and recurring routine organizer."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS organizer_tasks (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    notes TEXT NOT NULL DEFAULT '',
                    category TEXT NOT NULL DEFAULT 'general',
                    due_date TEXT,
                    due_time TEXT,
                    recurrence TEXT NOT NULL DEFAULT 'none',
                    completed INTEGER NOT NULL DEFAULT 0,
                    completed_dates TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            # Added for tasks ULTRON runs by itself at their time (see scheduled_task_runner). Old databases get them too.
            have = {r[1] for r in conn.execute("PRAGMA table_info(organizer_tasks)").fetchall()}
            for column, kind in (
                ("user_id", "TEXT"),                         # whose task: the runner runs it for this user
                ("auto_run", "INTEGER NOT NULL DEFAULT 0"),  # 1 = ULTRON does it at due_date/due_time
                ("runs", "TEXT NOT NULL DEFAULT '[]'"),      # every run: date, started, finished, status, summary, reported
            ):
                if column not in have:
                    conn.execute(f"ALTER TABLE organizer_tasks ADD COLUMN {column} {kind}")
            conn.commit()

    @staticmethod
    def _row_to_dict(row: sqlite3.Row, target_date: str | None = None) -> dict[str, Any]:
        completed_dates_raw = row["completed_dates"] or "[]"
        try:
            completed_dates = json.loads(completed_dates_raw)
            if not isinstance(completed_dates, list):
                completed_dates = []
        except json.JSONDecodeError:
            completed_dates = []

        recurrence = row["recurrence"] or "none"
        completed = bool(row["completed"])

        if target_date is not None:
            if recurrence == "none":
                completed_for_date = completed
            else:
                completed_for_date = target_date in completed_dates
        else:
            completed_for_date = completed

        return {
            "id": row["id"],
            "title": row["title"],
            "notes": row["notes"],
            "category": row["category"],
            "due_date": row["due_date"],
            "due_time": row["due_time"],
            "recurrence": recurrence,
            "completed": completed,
            "completed_dates": completed_dates,
            "completed_for_date": completed_for_date,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "user_id": row["user_id"],
            "auto_run": bool(row["auto_run"]),
            "runs": _load_list(row["runs"]),
        }

    @staticmethod
    def _matches_target_date(task: dict[str, Any], target_d: date, target_date_str: str) -> bool:
        recurrence = task["recurrence"]
        due_date = task["due_date"]

        if recurrence == "none":
            return due_date == target_date_str

        anchor = _anchor_date(due_date, task["created_at"])
        if target_d < anchor:
            return False

        if recurrence == "daily":
            return True
        if recurrence == "weekdays":
            return target_d.weekday() < 5
        if recurrence == "weekly":
            return target_d.weekday() == anchor.weekday()
        return False

    def list_tasks(self, target_date: str | None = None) -> list[dict[str, Any]]:
        """List all tasks, or project tasks onto `target_date` (YYYY-MM-DD) when provided."""
        target_d: date | None = None
        if target_date is not None:
            target_d = _parse_date(target_date, "target_date")

        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM organizer_tasks
                ORDER BY
                    CASE WHEN due_time IS NULL THEN 1 ELSE 0 END,
                    due_time ASC,
                    created_at ASC
                """
            ).fetchall()

        tasks = [self._row_to_dict(row, target_date=target_date) for row in rows]
        if target_d is None or target_date is None:
            return tasks

        return [
            task
            for task in tasks
            if self._matches_target_date(task, target_d, target_date)
        ]

    def get_task(self, task_id: str, target_date: str | None = None) -> dict[str, Any] | None:
        if target_date is not None:
            _parse_date(target_date, "target_date")

        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM organizer_tasks
                WHERE id = ?
                """,
                (task_id,),
            ).fetchone()

        if row is None:
            return None
        return self._row_to_dict(row, target_date=target_date)

    def create_task(
        self,
        *,
        title: str,
        notes: str = "",
        category: str = "general",
        due_date: str | None = None,
        due_time: str | None = None,
        recurrence: str = "none",
        user_id: str | None = None,
        auto_run: bool = False,
    ) -> dict[str, Any]:
        cleaned_title = title.strip()
        if not cleaned_title:
            raise ValueError("Task title must not be empty")

        if recurrence not in VALID_RECURRENCES:
            raise ValueError(
                f"Invalid recurrence '{recurrence}': must be one of {sorted(VALID_RECURRENCES)}"
            )

        if due_date is not None:
            due_date = due_date.strip() or None
            if due_date is not None:
                _parse_date(due_date, "due_date")

        normalized_time = _validate_due_time(due_time)
        cleaned_category = (category or "general").strip() or "general"
        now_iso = _utc_now_iso()
        task_id = str(uuid.uuid4())

        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO organizer_tasks (
                    id, title, notes, category, due_date, due_time,
                    recurrence, completed, completed_dates, created_at, updated_at, user_id, auto_run
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 0, '[]', ?, ?, ?, ?)
                """,
                (
                    task_id,
                    cleaned_title,
                    notes or "",
                    cleaned_category,
                    due_date,
                    normalized_time,
                    recurrence,
                    now_iso,
                    now_iso,
                    user_id,
                    1 if auto_run else 0,
                ),
            )
            conn.commit()

        created = self.get_task(task_id)
        assert created is not None
        return created

    def update_task(
        self,
        task_id: str,
        *,
        title: str | None = None,
        notes: str | None = None,
        category: str | None = None,
        due_date: str | None = None,
        clear_due_date: bool = False,
        due_time: str | None = None,
        clear_due_time: bool = False,
        recurrence: str | None = None,
        completed: bool | None = None,
        target_date: str | None = None,
        toggle_completion: bool = False,
    ) -> dict[str, Any] | None:
        if target_date is not None:
            _parse_date(target_date, "target_date")

        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM organizer_tasks
                WHERE id = ?
                """,
                (task_id,),
            ).fetchone()

            if row is None:
                return None

            existing = self._row_to_dict(row, target_date=target_date)
            new_title = existing["title"]
            if title is not None:
                cleaned = title.strip()
                if not cleaned:
                    raise ValueError("Task title must not be empty")
                new_title = cleaned

            new_notes = existing["notes"] if notes is None else notes
            new_category = (
                existing["category"]
                if category is None
                else ((category or "general").strip() or "general")
            )

            new_due_date = existing["due_date"]
            if clear_due_date:
                new_due_date = None
            elif due_date is not None:
                stripped_date = due_date.strip()
                if stripped_date:
                    _parse_date(stripped_date, "due_date")
                    new_due_date = stripped_date
                else:
                    new_due_date = None

            new_due_time = existing["due_time"]
            if clear_due_time:
                new_due_time = None
            elif due_time is not None:
                new_due_time = _validate_due_time(due_time)

            new_recurrence = existing["recurrence"]
            if recurrence is not None:
                if recurrence not in VALID_RECURRENCES:
                    raise ValueError(
                        f"Invalid recurrence '{recurrence}': must be one of {sorted(VALID_RECURRENCES)}"
                    )
                new_recurrence = recurrence

            new_completed = existing["completed"]
            new_completed_dates: list[str] = list(existing["completed_dates"])

            has_metadata_update = any(
                val is not None
                for val in (title, notes, category, due_date, due_time, recurrence)
            ) or clear_due_date or clear_due_time

            if target_date is not None and new_recurrence != "none":
                if toggle_completion or (completed is None and not has_metadata_update):
                    if target_date in new_completed_dates:
                        new_completed_dates.remove(target_date)
                    else:
                        new_completed_dates.append(target_date)
                elif completed is not None:
                    if completed:
                        if target_date not in new_completed_dates:
                            new_completed_dates.append(target_date)
                    else:
                        if target_date in new_completed_dates:
                            new_completed_dates.remove(target_date)
                new_completed_dates.sort()
            elif toggle_completion and completed is None:
                new_completed = not new_completed
            elif completed is not None:
                new_completed = bool(completed)

            now_iso = _utc_now_iso()
            conn.execute(
                """
                UPDATE organizer_tasks
                SET title = ?, notes = ?, category = ?, due_date = ?, due_time = ?,
                    recurrence = ?, completed = ?, completed_dates = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    new_title,
                    new_notes,
                    new_category,
                    new_due_date,
                    new_due_time,
                    new_recurrence,
                    1 if new_completed else 0,
                    json.dumps(new_completed_dates),
                    now_iso,
                    task_id,
                ),
            )
            conn.commit()

        return self.get_task(task_id, target_date=target_date)

    # ---- Runs: tasks ULTRON does by itself at their time (used by scheduled_task_runner) ----

    def set_auto_run(self, task_id: str, auto_run: bool, *, user_id: str) -> dict[str, Any] | None:
        """Turn auto-run on or off. The user who turns it on is the one it runs for."""
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE organizer_tasks SET auto_run = ?, user_id = COALESCE(user_id, ?), updated_at = ? WHERE id = ?",
                (1 if auto_run else 0, str(user_id), _utc_now_iso(), task_id),
            )
            conn.commit()
        return self.get_task(task_id)

    def due_auto_tasks(self, now: datetime) -> list[dict[str, Any]]:
        """Auto-run tasks whose time has come today and that have no run for today yet.

        `now` is local time. A task without due_time is due from the start of its day. A one-time task that
        was already completed is skipped. A task runs only within LATE_MINUTES after its time: a morning
        routine switched to auto-run in the evening waits for tomorrow instead of running at once.
        """
        today = now.date().isoformat()
        due: list[dict[str, Any]] = []
        for task in self.list_tasks(target_date=today):
            if not task["auto_run"] or task["completed_for_date"]:
                continue
            if any(run.get("date") == today for run in task["runs"]):
                continue
            minutes_now = now.hour * 60 + now.minute
            if task["due_time"]:
                hh, mm = (int(x) for x in task["due_time"].split(":"))
                late = minutes_now - (hh * 60 + mm)
                if late < 0 or late > LATE_MINUTES:
                    continue
            due.append(task)
        return due

    def close_unfinished_runs(self) -> int:
        """Runs left 'running' or 'waiting' by a backend that stopped can never finish: mark them failed."""
        closed = 0
        with self._lock, self._connect() as conn:
            for row in conn.execute("SELECT id, runs FROM organizer_tasks WHERE runs LIKE '%running%' OR runs LIKE '%waiting%'").fetchall():
                runs = _load_list(row["runs"])
                for run in runs:
                    if run.get("status") in ("running", "waiting"):
                        run.update(status="failed", summary="ULTRON was restarted before this run finished.")
                        run.pop("reported", None)
                        closed += 1
                conn.execute("UPDATE organizer_tasks SET runs = ? WHERE id = ?", (json.dumps(runs, ensure_ascii=False), row["id"]))
            conn.commit()
        return closed

    def record_run(self, task_id: str, run: dict[str, Any]) -> dict[str, Any] | None:
        """Add or replace (same date) one run of a task. A finished one-time task is marked completed."""
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT runs, recurrence FROM organizer_tasks WHERE id = ?", (task_id,)).fetchone()
            if row is None:
                return None
            runs = [r for r in _load_list(row["runs"]) if r.get("date") != run.get("date")]
            runs.append(run)
            runs = runs[-30:]  # keep the last 30 runs
            done_once = row["recurrence"] == "none" and run.get("status") == "done"
            conn.execute(
                "UPDATE organizer_tasks SET runs = ?, updated_at = ?"
                + (", completed = 1" if done_once else "")
                + " WHERE id = ?",
                (json.dumps(runs, ensure_ascii=False), _utc_now_iso(), task_id),
            )
            conn.commit()
        return self.get_task(task_id)

    def unreported_runs(self, user_id: str) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        """(task, run) pairs of this user's finished runs the owner has not been told about yet."""
        pairs = []
        for task in self.list_tasks():
            if str(task["user_id"] or "") != str(user_id):
                continue
            for run in task["runs"]:
                if run.get("status") in ("done", "failed", "waiting") and not run.get("reported"):
                    pairs.append((task, run))
        return pairs

    def mark_reported(self, task_id: str, run_date: str) -> None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT runs FROM organizer_tasks WHERE id = ?", (task_id,)).fetchone()
            if row is None:
                return
            runs = _load_list(row["runs"])
            for run in runs:
                if run.get("date") == run_date:
                    run["reported"] = True
            conn.execute("UPDATE organizer_tasks SET runs = ? WHERE id = ?", (json.dumps(runs, ensure_ascii=False), task_id))
            conn.commit()

    def runs_to_review(self, user_id: str, since: str) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        """(task, run) pairs of this user's runs on or after `since` (YYYY-MM-DD) the owner has not looked at.
        A toast about a run is easy to miss (23 Dec: the 9:00 run failed and the owner never knew), so runs stay
        in the review list (services/review_items.py) until the owner opens them."""
        pairs = []
        for task in self.list_tasks():
            if str(task["user_id"] or "") != str(user_id):
                continue
            for run in task["runs"]:
                if str(run.get("date") or "") >= since and run.get("status") in ("done", "failed", "waiting") and not run.get("reviewed"):
                    pairs.append((task, run))
        return pairs

    def mark_reviewed(self, task_id: str, run_date: str) -> None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT runs FROM organizer_tasks WHERE id = ?", (task_id,)).fetchone()
            if row is None:
                return
            runs = _load_list(row["runs"])
            for run in runs:
                if run.get("date") == run_date:
                    run["reviewed"] = True
            conn.execute("UPDATE organizer_tasks SET runs = ? WHERE id = ?", (json.dumps(runs, ensure_ascii=False), task_id))
            conn.commit()

    def delete_task(self, task_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cursor = conn.execute(
                "DELETE FROM organizer_tasks WHERE id = ?",
                (task_id,),
            )
            conn.commit()
            return cursor.rowcount > 0


@lru_cache(maxsize=1)
def get_organizer_service() -> OrganizerService:
    """FastAPI dependency returning the singleton OrganizerService."""
    return OrganizerService()
