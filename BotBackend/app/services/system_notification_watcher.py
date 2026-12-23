"""
Real-time Windows Action Center / Toast Notification watcher.
Reads newly arrived notifications from Windows wpndatabase.db (read-only copy),
masks sensitive tokens/OTPs, and relays them to authenticated remote controller sockets.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import sqlite3
import tempfile
import time
import xml.etree.ElementTree as ET

from app.communication.websocket_manager import websocket_manager
from app.core.sanitizer import mask_secrets
from app.services.notification_source import parse_source, service_for

logger = logging.getLogger(__name__)

_APP_NAME_MAP = {
    "msteams": "Microsoft Teams",
    "whatsapp": "WhatsApp",
    "telegram": "Telegram",
    "chrome": "Google Chrome",
    "msedge": "Microsoft Edge",
    "outlook": "Outlook",
    "visualstudiocode": "VS Code",
    "skydrive": "OneDrive",
    "discord": "Discord",
    "slack": "Slack",
}


def _friendly_app_name(primary_id: str | None) -> str:
    raw = (primary_id or "Windows").strip()
    low = raw.lower()
    for key, label in _APP_NAME_MAP.items():
        if key in low:
            return label
    cleaned = raw.split("!")[0].split(".")[-1]
    return cleaned or "Windows"


def _parse_toast_payload(payload: bytes | str | None) -> tuple[str, str] | None:
    if not payload:
        return None
    text = payload.decode("utf-8", errors="ignore") if isinstance(payload, (bytes, bytearray)) else str(payload)
    if "<toast" not in text:
        return None
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return None
    texts = [
        (el.text or "").strip()
        for el in root.iter("text")
        if el.text and el.text.strip()
    ]
    if not texts:
        return None
    title = texts[0]
    body = " — ".join(texts[1:]) if len(texts) > 1 else ""
    return title, body


def _read_new_notifications(since_id: int) -> tuple[int, list[dict]]:
    db_path = os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Windows\Notifications\wpndatabase.db")
    if not os.path.exists(db_path):
        return since_id, []

    tmp_dir = tempfile.mkdtemp(prefix="nexus_wpn_")
    tmp_db = os.path.join(tmp_dir, "wpn.db")
    try:
        shutil.copy2(db_path, tmp_db)
        for suffix in ("-wal", "-shm"):
            side = db_path + suffix
            if os.path.exists(side):
                shutil.copy2(side, tmp_db + suffix)

        conn = sqlite3.connect(tmp_db)
        try:
            if since_id <= 0:
                row = conn.execute("SELECT COALESCE(MAX(Id), 0) FROM Notification").fetchone()
                return int(row[0] if row else 0), []

            rows = conn.execute(
                """
                SELECT n.Id, h.PrimaryId, n.Payload
                FROM Notification n
                LEFT JOIN NotificationHandler h ON n.HandlerId = h.RecordId
                WHERE n.Id > ? AND n.Payload IS NOT NULL
                ORDER BY n.Id ASC
                LIMIT 20
                """,
                (since_id,),
            ).fetchall()
        finally:
            conn.close()

        items: list[dict] = []
        max_id = since_id
        for row_id, primary_id, payload in rows:
            max_id = max(max_id, int(row_id))
            parsed = _parse_toast_payload(payload)
            if not parsed:
                continue
            raw_title, raw_body = parsed
            clean_title, _ = mask_secrets(raw_title)
            clean_body, _ = mask_secrets(raw_body)
            payload_text = payload.decode("utf-8", errors="ignore") if isinstance(payload, (bytes, bytearray)) else str(payload)
            source = parse_source(primary_id, payload_text)
            # A website notification (Chrome showing web.whatsapp.com) is named after the site's service,
            # so it is treated as a WhatsApp message and gets a reply draft. The browser stays in `source`.
            site_service = service_for(source["site"]) if source.get("site") else None
            items.append({
                "id": int(row_id),
                "app": site_service["name"] if site_service else _friendly_app_name(primary_id),
                "title": clean_title[:160],
                "body": clean_body[:400],
                "timestamp": int(time.time()),
                # Where it came from (app, browser profile, site), so a reply goes back to the same place.
                "source": source,
            })
        return max_id, items
    except Exception as exc:
        logger.debug("Notification DB poll skipped: %s", exc)
        return since_id, []
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _active_controller_connections() -> list:
    return [
        conn
        for conn in list(websocket_manager._connections.values())
        if conn.is_authenticated_device and conn.device_role == "controller"
    ]


def _gmail_is_watched() -> bool:
    from app.services.google_account import status

    return status()["connected"]


async def watch_system_notifications(poll_interval: float = 3.0) -> None:
    """Always-on background loop monitoring Windows notifications, creating reply drafts, and relaying to UI/controllers."""
    if os.name != "nt":
        return

    from app.services import laptop_watch
    from app.services.notification_drafts import create_draft_if_important, record_notification

    last_id = 0
    while True:
        try:
            last_id, items = await asyncio.to_thread(_read_new_notifications, last_id)
            if items:
                controllers = _active_controller_connections()
                active_user_ids = {
                    conn.user_id
                    for conn in list(websocket_manager._connections.values())
                    if conn.user_id
                }
                for item in items:
                    if item.get("app") == "Gmail" and _gmail_is_watched():
                        continue  # gmail_watcher.py brings this mail in, with its Gmail id for replying
                    record_notification(item)
                    draft = await create_draft_if_important(item)
                    line = laptop_watch.on_notification(item, draft)
                    if line:
                        try:
                            from app.api.v1.nexus import say_to_owner

                            await say_to_owner(line)
                        except Exception as exc:
                            logger.debug("Could not say the notification: %s", type(exc).__name__)
                    remote_payload = {
                        "type": "remote.system.notification",
                        **item,
                        "draft_id": draft["id"] if draft else None,
                        "draft_reply": draft["draft_reply"] if draft else None,
                    }
                    for ctrl in controllers:
                        try:
                            await websocket_manager.send_json(ctrl, remote_payload)
                        except Exception:
                            pass
                    inbox_event = {
                        "type": "nexus.inbox.update",
                        "notification": item,
                        "draft": draft,
                    }
                    for uid in active_user_ids:
                        try:
                            await websocket_manager.send_to_user(uid, inbox_event, channel="nexus")
                        except Exception:
                            pass
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("System notification watcher error: %s", exc)
        await asyncio.sleep(poll_interval)
