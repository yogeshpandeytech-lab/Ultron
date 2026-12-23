"""One short spoken line when a task ends, so the owner hears what happened without looking.

The owner asked (23 Dec) for ULTRON to be more interactive: after every task say plainly whether it worked and,
if not, why; when a task stops for an answer, say so aloud. Voice requests already speak their reply
(api/v1/nexus.py); this covers tasks given in chat and tasks ULTRON runs by itself at their time.
The app does not play it in silent mode (laptop_watch.say).
"""

from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

MAX_TITLE_WORDS = 8
_MODEL_DOWN = re.compile(r"All providers failed|Planner error|timed out|PROVIDER_ERROR|rate limit|429", re.I)


def _short(text: str, words: int) -> str:
    parts = " ".join(str(text or "").split()).split(" ")
    return " ".join(parts[:words]) + ("..." if len(parts) > words else "")


def _reason(summary: str) -> str:
    if _MODEL_DOWN.search(summary or ""):
        return "AI model abhi jawab nahi de rahe (limit khatam ya time out). Thodi der baad dobara try karunga."
    first = re.split(r"(?<=[.!?।])\s", " ".join(str(summary or "").split()), maxsplit=1)[0]
    return _short(first, 18) or "wajah pata nahi chali."


def line_for(title: str, result: dict[str, Any]) -> str:
    """'<task>: ho gaya.' / '<task> nahi ho paaya. Wajah: ...' / '<task> ke liye aapka jawab chahiye: ...'"""
    name = _short(title, MAX_TITLE_WORDS) or "Kaam"
    kind = str(result.get("type") or result.get("status") or "")
    summary = str(result.get("summary") or result.get("message") or result.get("error") or "")
    if kind in ("nexus.task.completed", "completed", "organizer.reminder"):
        return f"{name}: ho gaya."
    if kind in ("nexus.task.waiting_confirmation", "nexus.task.clarification", "waiting"):
        question = str(result.get("question") or result.get("spoken_question") or summary or "")
        return f"{name} ke liye aapka jawab chahiye: {_short(question, 20)}".strip()
    return f"{name} nahi ho paaya. Wajah: {_reason(summary)}"


async def say_result(title: str, result: dict[str, Any]) -> None:
    """Speak line_for(...) on the owner's desktop app. Never raises."""
    if result.get("type") == "nexus.task.waiting_confirmation":
        return  # approval_voice already asks "Approve karun?" and opens the mic
    try:
        from app.api.v1.nexus import say_to_owner

        await say_to_owner(line_for(title, result))
    except Exception as exc:
        logger.debug("Could not say the task result: %s", type(exc).__name__)
