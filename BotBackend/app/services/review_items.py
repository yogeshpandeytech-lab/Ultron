"""Things waiting for the owner to look at: one list behind the bell icon in the app header.

The owner asked (23 Dec) for one place that shows what ULTRON did or prepared that they have not reviewed yet,
because a run result shown once as a toast was missed. Items:
- "run":   a scheduled task's run from today or yesterday (done, failed, or waiting for an answer);
- "draft": a reply draft in the Inbox that is still pending.
An item leaves the list when the owner opens it (mark_seen). Drafts also leave when sent or dismissed.
Seen draft ids are kept in data/review_seen.json (the draft store has no field for it).
"""

from __future__ import annotations

import json
import threading
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from app.config import settings

_SEEN_FILE = Path(settings.APP_DIR).parent / "data" / "review_seen.json"
_lock = threading.Lock()
_STATUS_WORDS = {"done": "ho gaya", "failed": "fail hua", "waiting": "aapke jawab ka intezaar"}


def _seen_drafts() -> set[str]:
    try:
        return set(json.loads(_SEEN_FILE.read_text(encoding="utf-8")))
    except Exception:
        return set()


def _save_seen(ids: set[str]) -> None:
    _SEEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    _SEEN_FILE.write_text(json.dumps(sorted(ids)[-500:]), encoding="utf-8")


def pending(user_id: str | int) -> list[dict[str, Any]]:
    from app.services.notification_drafts import get_inbox_state
    from app.services.organizer_service import get_organizer_service

    items: list[dict[str, Any]] = []
    since = (date.today() - timedelta(days=1)).isoformat()
    for task, run in get_organizer_service().runs_to_review(str(user_id), since):
        status = str(run.get("status") or "")
        items.append({
            "id": f"run:{task['id']}:{run.get('date')}",
            "kind": "run",
            "title": f"{task.get('title') or 'Task'}: {_STATUS_WORDS.get(status, status)}",
            "detail": str(run.get("summary") or "")[:300],
            "status": status,
            "when": str(run.get("finished") or run.get("started") or run.get("date") or ""),
            "link": f"/tasks#task-{task['id']}",
        })
    seen = _seen_drafts()
    for draft in get_inbox_state().get("drafts", []):
        if draft.get("status") != "pending" or str(draft.get("id")) in seen:
            continue
        items.append({
            "id": f"draft:{draft.get('id')}",
            "kind": "draft",
            "title": f"{draft.get('app') or 'App'}: {draft.get('sender') or ''} ko jawab ka draft",
            "detail": "",  # the message itself stays in the Inbox page, not in this list
            "status": "pending",
            "when": str(draft.get("created_at") or ""),
            "link": f"/inbox#draft-{draft.get('id')}",
        })
    return items


def mark_seen(item_ids: list[str]) -> int:
    from app.services.organizer_service import get_organizer_service

    count = 0
    with _lock:
        seen = _seen_drafts()
        for item_id in item_ids:
            kind, _, rest = str(item_id).partition(":")
            if kind == "run" and ":" in rest:
                task_id, _, run_date = rest.rpartition(":")
                get_organizer_service().mark_reviewed(task_id, run_date)
                count += 1
            elif kind == "draft" and rest:
                seen.add(rest)
                count += 1
        _save_seen(seen)
    return count


def spoken_summary(items: list[dict[str, Any]]) -> str:
    """One short sentence for the idle reminder, e.g. "3 cheezein review ke liye hain: 2 kaam, 1 reply draft."""
    runs = sum(1 for i in items if i["kind"] == "run")
    drafts = len(items) - runs
    parts = [f"{runs} kaam ka nateeja" if runs else "", f"{drafts} reply draft" if drafts else ""]
    failed = sum(1 for i in items if i["status"] == "failed")
    extra = f" {failed} kaam fail hua hai." if failed else ""
    return f"{len(items)} cheezein review ke liye hain: {', '.join(p for p in parts if p)}.{extra} Dikhaun?"


# ---- the spoken reminder: "3 cheezein review ke liye hain ... Dikhaun?" and the owner's spoken answer ----
import re
import time

ASK_VALID_SECONDS = 90
_asked: dict[str, float] = {}  # user_id -> when the reminder was spoken
_YES = re.compile(r"^(?:haan|han|ha|haa|yes|ok|okay|ji|ji haan|dikhao|dikha do|dikhaiye|show|show me|theek hai|thik hai|"
                  r"हाँ|हां|जी|दिखाओ|दिखा दो|ठीक है)(?: (?:ji|please|dikhao|dikha do|haan|हाँ|दिखाओ))?$")
_NO = re.compile(r"^(?:nahi|nahin|no|baad mein|later|rehne do|abhi nahi|not now|नहीं|बाद में|रहने दो|अभी नहीं)(?: (?:ji|please))?$")


def mark_asked(user_id: str | int) -> None:
    _asked[str(user_id)] = time.time()


def answer_to_reminder(user_id: str | int, text: str) -> bool | None:
    """True = show the list, False = not now, None = not an answer (or no reminder was just asked)."""
    asked = _asked.get(str(user_id))
    if not asked or time.time() - asked > ASK_VALID_SECONDS:
        return None
    cleaned = " ".join(re.sub(r"[.,!?।'’-]+", " ", (text or "").lower()).split())
    answer = True if _YES.match(cleaned) else False if _NO.match(cleaned) else None
    if answer is not None:
        _asked.pop(str(user_id), None)
    return answer
