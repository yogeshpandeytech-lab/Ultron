"""
Persistent store & smart reply-draft generator for monitored system/social notifications.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from pathlib import Path
from threading import Lock

logger = logging.getLogger(__name__)

_STATE_FILE = Path(__file__).resolve().parents[2] / "data" / "inbox_state.json"
_LOCK = Lock()

_SOCIAL_APPS = {
    "microsoft teams",
    "whatsapp",
    "telegram",
    "slack",
    "discord",
    "outlook",
    "gmail",
}

_IMPORTANT_KEYWORDS = (
    "?",
    "urgent",
    "asap",
    "meeting",
    "call",
    "interview",
    "resume",
    "document",
    "salary",
    "reply",
    "please",
    "bhej",
    "kab",
    "kahan",
    "mail",
)


_IGNORED_DRAFT_APPS = {
    "screensketch",
    "backgroundaccess",
    "snipping",
    "securityhealth",
    "explorer",
}


def is_important_notification(app: str, title: str, body: str) -> bool:
    app_low = (app or "").lower()
    if any(ignored in app_low for ignored in _IGNORED_DRAFT_APPS):
        return False
    if any(s in app_low for s in _SOCIAL_APPS):
        return True
    combined = f"{title} {body}".lower()
    return any(kw in combined for kw in _IMPORTANT_KEYWORDS)


def _load_state() -> dict:
    with _LOCK:
        if not _STATE_FILE.exists():
            return {"notifications": [], "drafts": []}
        try:
            data = json.loads(_STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {
                    "notifications": list(data.get("notifications") or []),
                    "drafts": list(data.get("drafts") or []),
                }
        except Exception as exc:
            logger.debug("Failed to load inbox_state.json: %s", exc)
        return {"notifications": [], "drafts": []}


def _save_state(state: dict) -> None:
    with _LOCK:
        _STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        _STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def record_notification(item: dict) -> dict:
    state = _load_state()
    notifs = [n for n in state["notifications"] if n.get("id") != item.get("id")]
    notifs.insert(0, item)
    state["notifications"] = notifs[:50]
    _save_state(state)
    return item


async def create_draft_if_important(item: dict) -> dict | None:
    app = str(item.get("app") or "Windows")
    title = str(item.get("title") or "")
    body = str(item.get("body") or "")
    if not is_important_notification(app, title, body):
        return None

    draft_text = await _generate_reply_draft(app, title, body)
    draft = {
        "id": str(uuid.uuid4())[:8],
        "notification_id": item.get("id"),
        "app": app,
        "sender": title,
        "message": body,
        "draft_reply": draft_text,
        "status": "pending",
        "created_at": int(time.time()),
    }
    state = _load_state()
    drafts = state["drafts"]
    drafts.insert(0, draft)
    state["drafts"] = drafts[:30]
    _save_state(state)
    return draft


async def _generate_reply_draft(app: str, sender: str, message: str) -> str:
    try:
        from app.providers.llm.orchestrator import LLMOrchestrator

        orch = LLMOrchestrator()
        prompt = (
            f"App: {app}\nSender/Title: {sender}\nMessage: {message}\n\n"
            "Write a short, polite 1-sentence reply draft in natural English/Hinglish. "
            "Return ONLY the reply text, no quotes or commentary."
        )
        resp = await asyncio.wait_for(
            orch.chat(
                messages=[
                    {"role": "system", "content": "You draft concise, helpful replies to incoming messages."},
                    {"role": "user", "content": prompt},
                ],
                max_tokens=80,
            ),
            timeout=8.0,
        )
        text = resp if isinstance(resp, str) else getattr(resp, "text", str(resp))
        cleaned = (text or "").strip().strip('"')
        if cleaned:
            return cleaned[:280]
    except Exception as exc:
        logger.debug("LLM draft fallback used: %s", exc)

    if "?" in message:
        return "Hi, thanks for reaching out! Checking this now and will update you shortly."
    return "Got your message, thank you! I'll follow up shortly."


def get_inbox_state() -> dict:
    return _load_state()


def update_draft_text(draft_id: str, new_text: str) -> dict | None:
    state = _load_state()
    for d in state["drafts"]:
        if d.get("id") == draft_id:
            d["draft_reply"] = new_text.strip()[:500]
            _save_state(state)
            return d
    return None


def set_draft_status(draft_id: str, status: str) -> dict | None:
    state = _load_state()
    for d in state["drafts"]:
        if d.get("id") == draft_id:
            d["status"] = status
            _save_state(state)
            return d
    return None
