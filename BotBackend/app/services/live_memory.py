"""ULTRON's live memory: every request, from chat, voice or the task bar, and what came of it.

Kept in Redis per user as a newest-first list, so a new task can see what the owner asked before
and how it went, whichever way it was asked. Secrets are masked before anything is stored.
"""
from __future__ import annotations

import json
import re
import logging
import time
from typing import Any

from app.core.redis_client import get_redis
from app.core.sanitizer import mask_secrets

logger = logging.getLogger(__name__)

KEEP_ENTRIES = 200
KEEP_SECONDS = 30 * 24 * 3600  # a month without any new request
TEXT_LIMIT = 300


def _key(user_id: str) -> str:
    return f"ultron:live_memory:{user_id}"


def _clean(text: Any) -> str:
    plain = " ".join(str(text or "").split())
    return mask_secrets(plain)[0][:TEXT_LIMIT]


def outcome_of(result: Any) -> tuple[str, str]:
    """(status, words) for a task result dict or a plain reply."""
    if isinstance(result, dict):
        status = str(result.get("type") or result.get("status") or "").removeprefix("nexus.task.")
        words = (
            result.get("final_output") or result.get("summary") or result.get("message")
            or result.get("facts_message") or result.get("answer") or ""
        )
        return status or "done", _clean(words)
    return "answered", _clean(result)


async def remember(user_id: Any, source: str, request: str, result: Any) -> None:
    """Add one request and its outcome. Never raises: memory must not break the request itself."""
    if user_id is None or not str(request or "").strip():
        return
    # People named in the request: ULTRON offers to save them as contacts (background, asks before saving).
    from app.services.contact_learner import ask_in_background

    ask_in_background(user_id, request)
    status, words = outcome_of(result)
    entry = {"at": int(time.time()), "via": source, "asked": _clean(request), "status": status, "result": words}
    try:
        redis = get_redis()
        key = _key(str(user_id))
        await redis.lpush(key, json.dumps(entry, ensure_ascii=False))
        await redis.ltrim(key, 0, KEEP_ENTRIES - 1)
        await redis.expire(key, KEEP_SECONDS)
    except Exception as exc:
        logger.warning("Could not save to live memory: %s", type(exc).__name__)


async def recent(user_id: Any, limit: int = 8) -> list[dict[str, Any]]:
    """Newest first."""
    try:
        raw = await get_redis().lrange(_key(str(user_id)), 0, limit - 1)
    except Exception:
        return []
    entries = []
    for item in raw:
        try:
            entries.append(json.loads(item))
        except (TypeError, ValueError):
            continue
    return entries


def format_for_prompt(entries: list[dict[str, Any]]) -> str:
    """Oldest first, one line each, for a model prompt."""
    if not entries:
        return ""
    lines = ["Owner's earlier requests (any channel, oldest first) - use them to understand 'it', 'again', 'that file':"]
    for e in reversed(entries):
        when = time.strftime("%H:%M", time.localtime(e.get("at", 0)))
        lines.append(f"- {when} via {e.get('via')}: \"{e.get('asked')}\" -> {e.get('status')}: {e.get('result')}")
    return "\n".join(lines)


_EARLIER = re.compile(
    r"\b(again|same|previous|last time|that one|last task|what did i (ask|say)|dobara|phir se|fir se|wahi|wohi|usi|usko"
    r"|pichl[ae]|pehle wala|wala kaam|pehle kya|kya kaha tha|kya bola tha)\b",
    re.IGNORECASE,
)


def refers_to_earlier(text: str) -> bool:
    """True for requests that point back at an earlier one ("wahi dobara karo", "same file again")."""
    return bool(_EARLIER.search(text or ""))


_ASKS_ABOUT_EARLIER = re.compile(
    r"\b(pehle kya|kya kaha tha|kya bola tha|pichl[ae] \d* ?(kaam|task|request)|last \d* ?(tasks?|requests?)"
    r"|what did i (ask|say)|my (last|previous|recent) \d* ?(tasks?|requests?)|recent tasks?)\b",
    re.IGNORECASE,
)
# A waiting step is followed by its own approval or answer entry, so listing both would repeat the request.
_STILL_WAITING = {"waiting_confirmation", "clarification"}


def asks_about_earlier(text: str) -> bool:
    """True for questions about the owner's own earlier requests ("maine pehle kya kaha tha", "my last 3 tasks")."""
    return bool(_ASKS_ABOUT_EARLIER.search(text or ""))


def wanted_count(text: str, default: int = 5, most: int = 20) -> int:
    """'pichle 3 kaam' -> 3."""
    m = re.search(r"\b(\d{1,2})\b", text or "")
    return max(1, min(most, int(m.group(1)))) if m else default


def describe_recent(entries: list[dict[str, Any]], count: int) -> str:
    """Plain answer listing the newest finished requests, with local times."""
    done = [e for e in entries if e.get("status") not in _STILL_WAITING][:count]
    if not done:
        return "Mujhe abhi aapka koi pichla kaam yaad nahi hai."
    lines = [f"Aapke pichle {len(done)} kaam (naya pehle):"]
    for i, e in enumerate(done, 1):
        when = time.strftime("%d %b %H:%M", time.localtime(e.get("at", 0)))
        result = f" - {e['result']}" if e.get("result") else ""
        lines.append(f"{i}. {when}, {e.get('via')} se: \"{e.get('asked')}\" ({e.get('status')}){result}")
    return "\n".join(lines)
