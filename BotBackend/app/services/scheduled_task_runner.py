"""Runs Tasks & Routines entries at their time, by itself, and tells the owner how each run went.

How it fits together:
- A task is "auto run" when its `auto_run` flag is on (set in the Tasks screen, or by an order such as
  "5 minute baad Teams mein Neeraj ko hello bhejo", see `parse_later_order`).
- `watch_scheduled_tasks` (started in lifespan) wakes every 30 seconds, asks the organizer which auto-run tasks
  are due, and runs each through the same NEXUS orchestrator a chat or voice order uses. So the same approval
  rules apply: a message is still sent only after the owner approves it in the app.
- Every run is saved on the task (`runs`): date, start and end time, status (running, done, waiting, failed)
  and a short summary. The Tasks screen shows them under the task.
- Runs the owner has not been told about are reported as soon as the owner's app is connected
  ("organizer.runs.report" on the nexus channel), then marked reported.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timedelta
from typing import Any

logger = logging.getLogger(__name__)

CHECK_EVERY_SECONDS = 30

# "5 minute baad X", "10 min bad X", "2 ghante baad X", "in 5 minutes X", "X 5 minute baad", "५ मिनट बाद X"
_NUMBER = r"(\d{1,4})"
_UNIT = r"(seconds?|secs?|sec|सेकंड|minutes?|mins?|min|मिनट|hours?|hrs?|ghante|ghanta|घंटे|घंटा)"
_LATER = r"(baad|bad|later|बाद|में|mein|me)"
_LATER_RE = re.compile(rf"(?:\bin\s+{_NUMBER}\s*{_UNIT}\b|{_NUMBER}\s*{_UNIT}\s+{_LATER}\b)", re.I)
_UNIT_SECONDS = {"s": 1, "m": 60, "h": 3600}


def _unit_seconds(unit: str) -> int:
    u = unit.lower()
    if u.startswith(("sec", "सेकंड")):
        return 1
    if u.startswith(("min", "मिनट")):
        return 60
    return 3600


def parse_later_order(text: str, now: datetime) -> tuple[datetime, str] | None:
    """("when to run", "what to do") for an order that says to do it after some time, else None.

    Only a delay with an explicit number is read ("5 minute baad"), so ordinary sentences are not caught.
    The order text keeps everything except the delay words.
    """
    match = _LATER_RE.search(text or "")
    if not match:
        return None
    number = match.group(1) or match.group(3)
    unit = match.group(2) or match.group(4)
    seconds = int(number) * _unit_seconds(unit)
    if seconds < 30 or seconds > 7 * 24 * 3600:
        return None
    order = (text[: match.start()] + " " + text[match.end():]).strip(" ,.-")
    order = re.sub(r"\s{2,}", " ", order)
    if len(order) < 4:
        return None
    return now + timedelta(seconds=seconds), order


def schedule_later_order(user_id: str, text: str, now: datetime | None = None) -> dict[str, Any] | None:
    """Save a "do X after N minutes" order as an auto-run task. Returns the reply event, or None if not such an order."""
    now = now or datetime.now()
    parsed = parse_later_order(text, now)
    if parsed is None:
        return None
    when, order = parsed
    from app.services.organizer_service import get_organizer_service

    task = get_organizer_service().create_task(
        title=order[:255],
        notes=f"Asked at {now.strftime('%H:%M')}: {text}"[:4000],
        category="scheduled",
        due_date=when.date().isoformat(),
        due_time=when.strftime("%H:%M"),
        recurrence="none",
        user_id=str(user_id),
        auto_run=True,
    )
    logger.info("Scheduled order saved as task %s for %s", task["id"], when.strftime("%Y-%m-%d %H:%M"))
    return {
        "type": "nexus.task.scheduled",
        "status": "scheduled",
        "task_id": task["id"],
        "run_at": when.isoformat(timespec="minutes"),
        "summary": (
            f"Theek hai, yeh kaam {when.strftime('%H:%M')} par karunga: \"{order}\". "
            "Tasks & Routines mein jod diya hai; nateeja wahin task ke neeche dikhega."
        ),
    }


def _run_status(result: dict[str, Any]) -> str:
    kind = str(result.get("type") or "")
    if kind in ("nexus.task.completed", "organizer.reminder"):
        return "done"
    if kind in ("nexus.task.waiting_confirmation", "nexus.task.clarification"):
        return "waiting"
    return "failed"


def _is_not_a_pc_order(result: dict[str, Any]) -> bool:
    """The task loop found no PC action for the task (orchestrator: "I could not map ... to a specific action").

    Other questions (e.g. "which Neeraj?") are real questions and stay waiting for the owner."""
    summary = str(result.get("summary") or result.get("message") or "")
    return summary.startswith("I could not map")


async def _remind_owner(user_id: str, task: dict[str, Any]) -> dict[str, Any]:
    """Say and show the task as a reminder. Returns a finished result for the run."""
    text = f"Yaad dila raha hoon: {task['title']}."
    try:
        from app.api.v1.nexus import say_to_owner

        await say_to_owner(text)
    except Exception as exc:
        logger.debug("Could not say the reminder: %s", type(exc).__name__)
    return {"type": "organizer.reminder", "status": "completed", "summary": text, "text": text, "task_id": task["id"]}


async def run_task_now(task: dict[str, Any], now: datetime) -> dict[str, Any]:
    """Run one due task through the orchestrator and save the run on the task."""
    from app.api.v1.nexus import _orchestrator
    from app.communication.websocket_manager import websocket_manager
    from app.services.organizer_service import get_organizer_service

    organizer = get_organizer_service()
    user_id = str(task["user_id"])
    today = now.date().isoformat()
    run: dict[str, Any] = {"date": today, "started": now.strftime("%H:%M"), "status": "running", "summary": ""}
    organizer.record_run(task["id"], run)  # saved first, so a restart never runs it twice
    order = task["title"] if not task["notes"] or task["category"] == "scheduled" else f"{task['title']}. {task['notes']}"
    logger.info("Running scheduled task %s for user %s", task["id"], user_id)
    try:
        result = await _orchestrator.plan_and_execute_task(user_id=user_id, query=order, scheduled_run=True)
    except Exception as exc:  # the run is recorded as failed; the loop keeps going
        logger.warning("Scheduled task %s failed: %s", task["id"], type(exc).__name__)
        result = {"type": "nexus.task.failed", "summary": f"Kaam nahi chal paaya: {type(exc).__name__}"}
    if not isinstance(result, dict):
        result = {"type": "nexus.task.failed", "summary": "Kaam ka nateeja nahi mila."}
    if _is_not_a_pc_order(result):
        # "Evening walk" is not something to do on the PC: remind the owner instead of asking them how.
        result = await _remind_owner(user_id, task)
    run.update(
        status=_run_status(result),
        finished=datetime.now().strftime("%H:%M"),
        summary=str(result.get("summary") or result.get("message") or "")[:600],
    )
    organizer.record_run(task["id"], run)
    # The app follows tasks on its nexus channel: a waiting task needs its Approve box there.
    try:
        from app.services import approval_voice, task_voice

        question = approval_voice.prepare(result)  # waiting for approval: ask aloud and listen
        await websocket_manager.send_to_user(user_id, result, channel="nexus")
        await approval_voice.speak(user_id, question)
        if result.get("type") != "organizer.reminder":  # a reminder was already said
            await task_voice.say_result(task["title"], result)
        if result.get("type") in ("nexus.task.waiting_confirmation", "nexus.task.clarification") and result.get("plan_id"):
            from app.services.routes.chat_service import CHAT_STARTED_PLANS

            CHAT_STARTED_PLANS[str(result["plan_id"])] = user_id
    except Exception as exc:
        logger.debug("Could not send scheduled task event: %s", type(exc).__name__)
    return run


async def report_unreported_runs() -> None:
    """Tell each connected owner about runs they have not heard about, then mark them reported."""
    from app.communication.websocket_manager import websocket_manager
    from app.services.organizer_service import get_organizer_service

    organizer = get_organizer_service()
    for user_id in websocket_manager.connected_user_ids(channel="nexus"):
        pairs = organizer.unreported_runs(user_id)
        if not pairs:
            continue
        lines = []
        for task, run in pairs:
            word = {"done": "ho gaya", "failed": "nahi ho paaya", "waiting": "aapki manzoori ka intezaar"}[run["status"]]
            lines.append(f"{run.get('started', '')} - {task['title']}: {word}. {run.get('summary', '')}".strip())
        await websocket_manager.send_to_user(
            user_id,
            {"type": "organizer.runs.report", "text": "Aapke peeche yeh kaam chale:\n" + "\n".join(lines)},
            channel="nexus",
        )
        for task, run in pairs:
            if run["status"] != "waiting":  # a waiting run is reported again once it finishes
                organizer.mark_reported(task["id"], run["date"])


async def watch_scheduled_tasks() -> None:
    """Background loop: run due auto-run tasks, report finished runs. Never raises."""
    from app.services.organizer_service import get_organizer_service

    try:
        closed = get_organizer_service().close_unfinished_runs()
        if closed:
            logger.info("Marked %d unfinished scheduled run(s) from before the restart as failed", closed)
    except Exception as exc:
        logger.warning("Could not close unfinished scheduled runs: %s", type(exc).__name__)
    while True:
        try:
            now = datetime.now()
            for task in get_organizer_service().due_auto_tasks(now):
                if not task["user_id"]:
                    continue  # a task made before owners were saved on tasks: nobody to run it for
                await run_task_now(task, now)
            await report_unreported_runs()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Scheduled task check failed: %s", type(exc).__name__)
        await asyncio.sleep(CHECK_EVERY_SECONDS)
