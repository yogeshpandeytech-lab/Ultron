"""Lessons from finished step-by-step tasks, kept in Redis, so ULTRON does not repeat a way that failed.

After a task ends, the steps that failed and the steps that worked are written down as one short lesson.
Before a new task, lessons whose goal shares words with the new goal go into the planner's prompt.
Successful runs are also replayed as macros (workflow memory); lessons add what did NOT work.
"""
from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

from app.core.redis_client import get_redis
from app.core.sanitizer import mask_secrets

logger = logging.getLogger(__name__)

KEEP_LESSONS = 100
KEEP_SECONDS = 90 * 24 * 3600
MIN_SHARED_WORDS = 2
_WORD = re.compile(r"[a-z0-9]{4,}")


def _key(user_id: Any) -> str:
    return f"ultron:task_lessons:{user_id}"


def _words(text: str) -> set[str]:
    return set(_WORD.findall((text or "").lower()))


# What the owner typed or wrote is not kept in a lesson: only what a step acted on (an app, a site).
_PRIVATE_KEYS = {"text", "content", "message", "body", "value", "password", "keys", "script"}


def _step_name(step: dict[str, Any]) -> str:
    params = step.get("parameters") or {}
    target = next(
        (str(v) for k, v in params.items() if k not in _PRIVATE_KEYS and isinstance(v, str) and v.strip()), ""
    )
    target = mask_secrets(target)[0][:40]
    return f"{step.get('action')}({target})" if target else str(step.get("action"))


def lesson_from(goal: str, history: list[dict[str, Any]], completed: bool) -> dict[str, Any] | None:
    """A lesson only when something failed: a clean run teaches nothing new."""
    failed = [h for h in history if not h.get("ok") or h.get("no_op_or_failed")]
    if not failed:
        return None
    worked = [h for h in history if h.get("ok") and not h.get("no_op_or_failed")]
    return {
        "at": time.time(),
        "goal": mask_secrets(goal or "")[0][:200],
        "completed": completed,
        "failed": sorted({_step_name(h) for h in failed})[:5],
        "worked": [_step_name(h) for h in worked][-5:] if completed else [],
    }


async def remember_lesson(user_id: Any, goal: str, history: list[dict[str, Any]], completed: bool) -> None:
    """Never raises: a lost lesson must not break the task that produced it."""
    lesson = lesson_from(goal, history, completed)
    if lesson is None:
        return
    try:
        redis = get_redis()
        await redis.lpush(_key(user_id), json.dumps(lesson, ensure_ascii=False))
        await redis.ltrim(_key(user_id), 0, KEEP_LESSONS - 1)
        await redis.expire(_key(user_id), KEEP_SECONDS)
    except Exception as exc:
        logger.warning("Could not save a task lesson: %s", type(exc).__name__)


async def lessons_for(user_id: Any, goal: str, limit: int = 3) -> list[dict[str, Any]]:
    try:
        raw = await get_redis().lrange(_key(user_id), 0, KEEP_LESSONS - 1)
    except Exception:
        return []
    wanted = _words(goal)
    found = []
    for item in raw:
        try:
            lesson = json.loads(item)
        except (TypeError, ValueError):
            continue
        if len(wanted & _words(lesson.get("goal", ""))) >= MIN_SHARED_WORDS:
            found.append(lesson)
        if len(found) >= limit:
            break
    return found


def format_lessons(lessons: list[dict[str, Any]]) -> str:
    if not lessons:
        return ""
    lines = ["LESSONS FROM EARLIER SIMILAR TASKS (do not repeat what failed):"]
    for lesson in lessons:
        line = f"- '{lesson['goal']}': failed: {', '.join(lesson['failed'])}"
        if lesson.get("worked"):
            line += f"; what worked: {' -> '.join(lesson['worked'])}"
        elif not lesson.get("completed"):
            line += "; the task was not finished, try a different way"
        lines.append(line)
    return "\n".join(lines)
