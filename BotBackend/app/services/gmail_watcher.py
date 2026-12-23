"""Checks the owner's Gmail every few minutes (once Google is connected) and puts new mail in the Inbox.

A new unread mail is handled like a Windows notification (system_notification_watcher.py): it is
recorded in the Inbox, an important one gets a reply draft, and ULTRON may say it aloud. Its source
carries the Gmail id, so pressing Send replies through Gmail itself (notification_source.route_steps).
The mail list also goes into data/google_sync.db, which the "welcome back" briefing reads.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from pathlib import Path

logger = logging.getLogger(__name__)

CHECK_EVERY_SECONDS = 180
NEW_MAIL_QUERY = "in:inbox is:unread newer_than:2d"
_SEEN_PATH = Path(__file__).resolve().parents[2] / "data" / "gmail_seen.json"
_KEEP_SEEN = 500


def _load_seen() -> list[str] | None:
    """Ids already handled; None before the very first check."""
    if not _SEEN_PATH.exists():
        return None
    try:
        return list(json.loads(_SEEN_PATH.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return []


def _save_seen(ids: list[str]) -> None:
    _SEEN_PATH.write_text(json.dumps(ids[-_KEEP_SEEN:]), encoding="utf-8")


def _sender_name(from_header: str) -> str:
    """'Neeraj Kumar <neeraj@x.com>' -> 'Neeraj Kumar'."""
    name = re.sub(r"\s*<[^>]*>\s*", "", from_header).strip().strip('"')
    return name or from_header


def to_inbox_item(mail: dict) -> dict:
    return {
        "id": f"gmail-{mail['id']}",
        "app": "Gmail",
        "title": _sender_name(mail.get("from", ""))[:160],
        "body": f"{mail.get('subject', '')} - {mail.get('snippet', '')}"[:400],
        "timestamp": int(time.time()),
        "source": {"service": "Gmail", "gmail_id": mail["id"], "thread_id": mail.get("thread_id", "")},
    }


async def check_once() -> int:
    """One check. Returns how many new mails went to the Inbox."""
    from app.services import google_account, google_tools, laptop_watch
    from app.services.google_sync_service import GoogleSyncStore
    from app.services.notification_drafts import create_draft_if_important, record_notification

    if not google_account.status()["connected"]:
        return 0
    mails = await google_tools.list_mail(NEW_MAIL_QUERY, 15)
    GoogleSyncStore().ingest_gmail_messages([{**m, "threadId": m.get("thread_id", "")} for m in mails])
    seen = _load_seen()
    if seen is None:  # first check after connecting: today's unread mail is known, not announced
        _save_seen([m["id"] for m in mails])
        return 0
    new = [m for m in reversed(mails) if m["id"] not in seen]  # oldest first
    for mail in new:
        item = to_inbox_item(mail)
        record_notification(item)
        draft = await create_draft_if_important(item)
        line = laptop_watch.on_notification(item, draft)
        if line:
            try:
                from app.api.v1.nexus import say_to_owner

                await say_to_owner(line)
            except Exception as exc:
                logger.debug("Could not say the new mail: %s", type(exc).__name__)
    if new:
        _save_seen(seen + [m["id"] for m in new])
        logger.info("Gmail: %d new mail(s) put in the Inbox", len(new))
    return len(new)


async def watch_gmail() -> None:
    """Background loop started in lifespan.py. Quiet while Google is not connected."""
    from app.services.google_account import GoogleNotConnected

    while True:
        try:
            await check_once()
        except GoogleNotConnected as exc:
            logger.warning("Gmail check stopped until Google is connected again: %s", exc)
        except Exception as exc:  # network trouble etc.: try again next round
            logger.warning("Gmail check failed: %s", type(exc).__name__)
        await asyncio.sleep(CHECK_EVERY_SECONDS)
