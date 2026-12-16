"""
Autonomous Contact Date Reminders Service (ULT-112).

Proactively notifies about upcoming birthdays and anniversaries
1-3 days in advance via WebSocket push notifications.
Uses PII masking before any notification dispatch.
"""

from __future__ import annotations

import asyncio
import json
import logging
import tempfile
import threading
from datetime import date, datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.core.sanitizer import mask_secrets

logger = logging.getLogger(__name__)

DEFAULT_STATE_PATH = Path(__file__).resolve().parents[2] / "data" / "contact_reminder_state.json"

_DEFAULT_STATE = {
    "notified_dates": {},
    "config": {
        "enabled": True,
        "remind_days_before": 1,
        "push_enabled": True,
    },
}


def mask_contact_pii(text: str | None) -> str:
    """Masks PII (names, emails) from contact date notifications."""
    if not text:
        return ""
    masked, _ = mask_secrets(str(text))
    return masked


class ContactDateReminderService:
    """Monitors contact dates and sends proactive notifications."""

    def __init__(
        self,
        state_path: Path | str | None = None,
        db_session_factory: Any | None = None,
    ) -> None:
        self.state_path = Path(state_path) if state_path is not None else DEFAULT_STATE_PATH
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db_session_factory = db_session_factory or self._default_session_factory

    async def _default_session_factory(self):
        from app.db.session import SessionMaker
        return SessionMaker()

    def _load_state(self) -> dict[str, Any]:
        with self._lock:
            state = json.loads(json.dumps(_DEFAULT_STATE))
            if not self.state_path.exists():
                return state
            try:
                raw = json.loads(self.state_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    cfg = raw.get("config")
                    if isinstance(cfg, dict):
                        state["config"].update({
                            "enabled": bool(cfg.get("enabled", True)),
                            "remind_days_before": int(cfg.get("remind_days_before", 1)),
                            "push_enabled": bool(cfg.get("push_enabled", True)),
                        })
                    notified = raw.get("notified_dates")
                    if isinstance(notified, dict):
                        state["notified_dates"] = notified
            except Exception as exc:
                logger.warning("Failed to load contact_reminder_state.json (%s); using defaults.", exc)
            return state

    def _save_state(self, state: dict[str, Any]) -> None:
        with self._lock:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                prefix="contact_reminder_state_",
                suffix=".tmp",
                dir=str(self.state_path.parent),
            )
            try:
                with open(fd, "w", encoding="utf-8") as handle:
                    json.dump(state, handle, ensure_ascii=False, indent=2)
                import os
                os.replace(tmp_name, self.state_path)
            except Exception:
                try:
                    import os
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise

    def get_config(self) -> dict[str, Any]:
        return dict(self._load_state()["config"])

    def update_config(
        self,
        *,
        enabled: bool | None = None,
        remind_days_before: int | None = None,
        push_enabled: bool | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            state = self._load_state()
            cfg = state["config"]
            if enabled is not None:
                cfg["enabled"] = bool(enabled)
            if remind_days_before is not None:
                cfg["remind_days_before"] = int(remind_days_before)
            if push_enabled is not None:
                cfg["push_enabled"] = bool(push_enabled)
            self._save_state(state)
            return dict(cfg)

    def _get_notification_key(self, contact_id: int, date_type: str, event_date: str) -> str:
        return f"{contact_id}:{date_type}:{event_date}"

    def is_already_notified(self, key: str) -> bool:
        state = self._load_state()
        return key in state["notified_dates"]

    def mark_notified(self, key: str) -> None:
        state = self._load_state()
        state["notified_dates"][key] = datetime.now(timezone.utc).isoformat()
        self._save_state(state)

    async def check_and_notify_upcoming_dates(
        self,
        days_window: tuple[int, int] = (1, 3),
    ) -> list[dict[str, Any]]:
        """
        Query contact_dates for events within days_window (inclusive).
        Returns list of notification payloads for any new upcoming dates.
        """
        cfg = self.get_config()
        if not cfg.get("enabled", True):
            return []

        today = date.today()
        start_delta, end_delta = days_window

        notifications: list[dict[str, Any]] = []

        try:
            from sqlalchemy import select
            from app.db.tables import Contact, ContactDate

            async with await self._db_session_factory() as db:
                stmt = (
                    select(ContactDate, Contact.name, Contact.relationship)
                    .join(Contact, ContactDate.contact_id == Contact.id)
                    .where(ContactDate.date_type.in_(["birthday", "anniversary"]))
                )
                result = await db.execute(stmt)
                rows = result.all()

            for cd, c_name, c_rel in rows:
                try:
                    candidate = cd.date_value.replace(year=today.year)
                except ValueError:
                    candidate = date(today.year, 2, 28)

                if candidate < today:
                    try:
                        candidate = cd.date_value.replace(year=today.year + 1)
                    except ValueError:
                        candidate = date(today.year + 1, 2, 28)

                delta = (candidate - today).days

                if start_delta <= delta <= end_delta:
                    notification_key = self._get_notification_key(
                        cd.contact_id, str(cd.date_type), candidate.isoformat()
                    )

                    if not self.is_already_notified(notification_key):
                        clean_name = mask_contact_pii(c_name)
                        clean_rel = mask_contact_pii(c_rel or "")

                        event_type = "birthday" if cd.date_type == "birthday" else "anniversary"
                        display_name = "Birthday" if cd.date_type == "birthday" else "Anniversary"

                        notification = {
                            "type": "nexus.contact.reminder",
                            "contact_id": cd.contact_id,
                            "contact_name": clean_name,
                            "relationship": clean_rel,
                            "date_type": cd.date_type,
                            "event_date": candidate.isoformat(),
                            "days_until": delta,
                            "display_type": display_name,
                            "message": f"{display_name} reminder: {clean_name}'s {event_type} is in {delta} day{'s' if delta != 1 else ''}.",
                        }

                        notifications.append(notification)
                        self.mark_notified(notification_key)

            return notifications

        except Exception as exc:
            logger.debug("Contact date reminder check failed: %s", exc)
            return []


@lru_cache(maxsize=1)
def get_contact_date_reminder_service() -> ContactDateReminderService:
    return ContactDateReminderService()


async def broadcast_contact_reminder(notification: dict[str, Any]) -> int:
    """Emits `nexus.contact.reminder` to all connected WebSocket sessions on `nexus`."""
    from app.communication.websocket_manager import websocket_manager

    payload = {
        "type": "nexus.contact.reminder",
        "notification": notification,
    }
    sent = 0
    for conn in tuple(websocket_manager._connections.values()):
        if conn.channel == "nexus":
            try:
                await websocket_manager.send_json(conn, payload)
                sent += 1
            except Exception as exc:
                logger.debug("Failed to push contact reminder to connection %s: %s", conn.connection_id, exc)
    return sent


async def watch_contact_date_reminders(
    poll_interval: float = 60.0,
    service: ContactDateReminderService | None = None,
) -> None:
    """Async scheduler loop for checking upcoming contact dates."""
    svc = service or get_contact_date_reminder_service()
    while True:
        try:
            cfg = svc.get_config()
            if cfg.get("enabled", True):
                notifications = await svc.check_and_notify_upcoming_dates(days_window=(1, 3))
                if notifications and cfg.get("push_enabled", True):
                    for notification in notifications:
                        sent = await broadcast_contact_reminder(notification)
                        if sent > 0:
                            logger.info("Contact reminder notification sent: %s -> %d connections",
                                        notification.get("message", "unknown"), sent)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("Contact date reminder scheduler tick error: %s", exc)
        await asyncio.sleep(poll_interval)