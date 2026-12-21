"""
Persistent store & smart reply-draft generator for monitored system/social notifications.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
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


# Windows reports some apps by package id ("ScreenSketch_8wekyb3d8bbwe"); show people the app's name.
_PACKAGE_SUFFIX = re.compile(r"_[a-z0-9]{13}$")
_FRIENDLY_APP_NAMES = {"screensketch": "Snipping Tool", "backgroundaccess": "Windows"}


def friendly_app_name(raw: object) -> str:
    name = _PACKAGE_SUFFIX.sub("", str(raw or "").strip())
    name = name.removeprefix("Microsoft.").replace("_", " ").strip()
    return _FRIENDLY_APP_NAMES.get(name.lower().replace(" ", ""), name)


def _with_friendly_apps(items: list) -> list:
    for item in items:
        if isinstance(item, dict) and item.get("app"):
            item["app"] = friendly_app_name(item["app"])
    return items


def _load_state() -> dict:
    with _LOCK:
        if not _STATE_FILE.exists():
            return {"notifications": [], "drafts": []}
        try:
            data = json.loads(_STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {
                    "notifications": _with_friendly_apps(list(data.get("notifications") or [])),
                    "drafts": _with_friendly_apps(list(data.get("drafts") or [])),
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
            timeout=20.0,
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


def score_notification_importance(app: str, title: str, body: str) -> tuple[str, int, str]:
    """Classify notification urgency into (level, 0-100 score, reason)."""
    app_low = (app or "").lower()
    combined = f"{title} {body}".lower()
    if any(k in combined for k in ("urgent", "asap", "immediately", "deadline", "otp", "security", "interview", "failed", "down", "401", "500")):
        return "critical", 92, "Contains urgent action, security, or production keyword."
    if any(s in app_low for s in _SOCIAL_APPS) or "?" in combined or any(k in combined for k in ("meeting", "call", "reply", "mail", "bhej", "kab", "salary", "resume")):
        return "high", 78, f"Direct communication or question from {app or 'messaging app'}."
    if any(k in combined for k in ("update", "reminder", "schedule", "calendar", "task")):
        return "medium", 52, "Schedule or status update."
    return "low", 20, "Informational notification."


async def analyze_notification_deep(
    *,
    notification_id: str | None = None,
    app: str = "",
    title: str = "",
    body: str = "",
) -> dict:
    """Open & deeply inspect a notification or draft, score importance, and recommend a reply."""
    state = _load_state()
    target_notif = None
    if notification_id:
        for n in state["notifications"]:
            if n.get("id") == notification_id:
                target_notif = n
                break
        if target_notif is None:
            for d in state["drafts"]:
                if d.get("notification_id") == notification_id or d.get("id") == notification_id:
                    target_notif = {
                        "id": d.get("notification_id") or d.get("id"),
                        "app": d.get("app"),
                        "title": d.get("sender"),
                        "body": d.get("message"),
                    }
                    break

    src_app = app or (target_notif or {}).get("app") or "Windows"
    src_title = title or (target_notif or {}).get("title") or "Notification"
    src_body = body or (target_notif or {}).get("body") or ""

    importance, score, heuristic_reason = score_notification_importance(src_app, src_title, src_body)
    summary = f"{src_app} — {src_title}: {src_body[:160] or 'No additional message body.'}"
    recommended_reply = await _generate_reply_draft(src_app, src_title, src_body or src_title)

    try:
        from app.providers.llm.orchestrator import LLMOrchestrator

        orch = LLMOrchestrator()
        resp = await asyncio.wait_for(
            orch.chat(
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "Analyze this incoming desktop/app notification deeply and return ONLY JSON: "
                            '{"importance":"critical|high|medium|low","score":0-100,"reason":"...","summary":"...","recommended_reply":"..."}'
                        ),
                    },
                    {"role": "user", "content": f"App: {src_app}\nTitle: {src_title}\nBody: {src_body}"},
                ],
                max_tokens=220,
            ),
            timeout=20.0,
        )
        raw = resp if isinstance(resp, str) else getattr(resp, "text", str(resp))
        if "{" in raw and "}" in raw:
            parsed = json.loads(raw[raw.find("{") : raw.rfind("}") + 1])
            if isinstance(parsed, dict):
                importance = str(parsed.get("importance") or importance).lower()
                score = int(parsed.get("score") or score)
                heuristic_reason = str(parsed.get("reason") or heuristic_reason)
                summary = str(parsed.get("summary") or summary)
                recommended_reply = str(parsed.get("recommended_reply") or recommended_reply)
    except Exception as exc:
        logger.debug("Deep notification LLM fallback used: %s", exc)

    # The models took a while: work on the state as it is now, or newer notifications would be lost.
    state = _load_state()
    # Ensure a pending draft exists/updates for quick approve-and-send
    linked_draft = None
    for d in state["drafts"]:
        if notification_id and (d.get("notification_id") == notification_id or d.get("id") == notification_id):
            d["draft_reply"] = recommended_reply[:500]
            d["importance"] = importance
            d["importance_score"] = score
            d["analysis_summary"] = summary
            if d.get("status") == "dismissed":  # the user asked again, so show it again
                d["status"] = "pending"
            linked_draft = d
            break

    if linked_draft is None:
        linked_draft = {
            "id": str(uuid.uuid4())[:8],
            "notification_id": notification_id or str(uuid.uuid4())[:8],
            "app": src_app,
            "sender": src_title,
            "message": src_body,
            "draft_reply": recommended_reply[:500],
            "importance": importance,
            "importance_score": score,
            "analysis_summary": summary,
            "status": "pending",
            "created_at": int(time.time()),
        }
        state["drafts"].insert(0, linked_draft)
        state["drafts"] = state["drafts"][:30]

    _save_state(state)
    return {
        "notification_id": linked_draft["notification_id"],
        "app": src_app,
        "title": src_title,
        "body": src_body,
        "importance": importance,
        "score": score,
        "reason": heuristic_reason,
        "summary": summary,
        "recommended_reply": recommended_reply,
        "draft": linked_draft,
    }


def set_draft_status(draft_id: str, status: str) -> dict | None:
    state = _load_state()
    for d in state["drafts"]:
        if d.get("id") == draft_id:
            d["status"] = status
            _save_state(state)
            return d
    return None
