"""Short follow-ups after a PC task ("retry", "send message", "aage karo") continue that task.

Seen 22 Dec: a WhatsApp task stopped at its step limit; the owner then wrote "retrty", "send message" and
"now send the messge". Each went to the question-answer (RAG) path, which said "I cannot fulfill this request",
because on their own these words do not look like a task. Now chat_service asks follow_up_goal() first:
when the owner's last task in the last FRESH_MINUTES did not finish and the new message is a short
continue/retry/send word, the same task runs again with the owner's words added, from where it stopped.
"""

from __future__ import annotations

import re
import time

FRESH_MINUTES = 20
MAX_WORDS = 8  # longer messages are new requests; the classifier decides those

_CONTINUE = re.compile(
    r"\b(re-?tr?y|retrty|again|phir\s*se|fir\s*se|dobara|continue|aage|carry\s*on|resume|send|bhej|bhejo|"
    r"kar\s*do|karo|finish|complete|poora|pura|go\s*on|do\s*it|ho\s*gaya\s*kya)\b",
    re.I,
)
FOLLOW_UP_MARK = "\n\nThe owner now says:"
_last: dict[str, dict] = {}  # user_id -> {"goal", "done", "at"}; one process, so memory is enough


def remember_task(user_id: str | int, goal: str, result: dict) -> None:
    status = str(result.get("status") or result.get("type") or "")
    done = status in ("completed", "nexus.task.completed")
    base_goal = goal.split(FOLLOW_UP_MARK)[0]  # a continued task keeps its first goal, never nests
    _last[str(user_id)] = {"goal": base_goal, "done": done, "at": time.time()}


def follow_up_goal(user_id: str | int, message: str) -> str | None:
    """The goal to run when `message` continues the owner's unfinished task, else None."""
    last = _last.get(str(user_id))
    text = (message or "").strip()
    if not last or last["done"] or not text or len(text.split()) > MAX_WORDS:
        return None
    if time.time() - last["at"] > FRESH_MINUTES * 60 or not _CONTINUE.search(text):
        return None
    return (
        f"{last['goal']}{FOLLOW_UP_MARK} \"{text}\". This is the same task, which stopped before it finished. "
        "First look at the screen to see what is already done, then do only what is left."
    )
