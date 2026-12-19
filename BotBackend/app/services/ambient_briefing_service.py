"""
Ambient Proactive Briefings & Action Cards Service (ULT-111).

Inspired by `leon-ai/leon` `ambient-clock.ts`, manages scheduled morning/evening
proactive briefings with once-per-window-per-day deduplication, strict PII
masking before any cloud LLM call, and WebSocket push notifications.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import tempfile
import threading
from datetime import date, datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Literal

from app.core.sanitizer import mask_secrets
from app.services.mcp_manager import get_mcp_manager
from app.services.model_router_service import get_model_router_service
from app.services.notification_drafts import get_inbox_state
from app.services.organizer_service import OrganizerService, get_organizer_service

logger = logging.getLogger(__name__)

BriefingWindow = Literal["morning", "evening"]
VALID_WINDOWS: frozenset[str] = frozenset({"morning", "evening"})

DEFAULT_STATE_PATH = Path(__file__).resolve().parents[2] / "data" / "ambient_state.json"

DEFAULT_CONFIG: dict[str, Any] = {
    "enabled": True,
    "morning_hour": 8,
    "evening_hour": 19,
    "push_enabled": True,
}

# Email and phone patterns for strict PII masking before any cloud LLM call.
_RE_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_RE_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_RE_PHONE = re.compile(
    r"(?<!\d)(?:\+\d{1,3}[\s.-]?)?(?:\(\d{2,4}\)|\d{2,5})[\s.-]?\d{3,4}[\s.-]?\d{3,5}(?!\d)"
)


def mask_briefing_pii(text: str | None) -> str:
    """
    Strictly masks sensitive PII (emails, phone numbers, secrets/OTPs/keys)
    from briefing context before any cloud LLM call or external dispatch.
    """
    if not text:
        return ""
    masked, _ = mask_secrets(str(text))
    masked = _RE_EMAIL.sub("[REDACTED_EMAIL]", masked)

    def _replace_phone(match: re.Match[str]) -> str:
        raw = match.group(0).strip()
        if _RE_ISO_DATE.match(raw):
            return raw
        digits = sum(ch.isdigit() for ch in raw)
        if digits < 7:
            return raw
        return "[REDACTED_PHONE]"

    return _RE_PHONE.sub(_replace_phone, masked)


def _default_state() -> dict[str, Any]:
    return {
        "config": dict(DEFAULT_CONFIG),
        "last_triggered": {
            "morning": None,
            "evening": None,
        },
        "last_briefing": None,
    }


def _validate_hour(value: Any, name: str) -> int:
    try:
        hour = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid {name}: expected integer 0..23") from exc
    if not (0 <= hour <= 23):
        raise ValueError(f"Invalid {name} '{hour}': expected 0..23")
    return hour


def _normalize_window(window: str | None, now: datetime | None = None, evening_hour: int = 19) -> BriefingWindow:
    if window is not None:
        cleaned = window.strip().lower()
        if cleaned not in VALID_WINDOWS:
            raise ValueError(f"Invalid briefing window '{window}': expected 'morning' or 'evening'")
        return cleaned  # type: ignore[return-value]
    current = now or datetime.now().astimezone()
    if current.hour >= max(12, min(evening_hour, 23)) or current.hour < 4:
        return "evening"
    return "morning"


class AmbientBriefingService:
    """Builds proactive morning/evening briefings and enforces once-per-window-per-day triggers."""

    def __init__(
        self,
        state_path: Path | str | None = None,
        *,
        organizer_service: OrganizerService | None = None,
        inbox_loader: Callable[[], dict[str, Any]] | None = None,
        contacts_loader: Callable[[date, int], Any] | None = None,
        model_router: Any | None = None,
        mcp_manager: Any | None = None,
    ) -> None:
        self.state_path = Path(state_path) if state_path is not None else DEFAULT_STATE_PATH
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._organizer = organizer_service
        self._inbox_loader = inbox_loader or get_inbox_state
        self._contacts_loader = contacts_loader
        self._model_router = model_router
        self._mcp_manager = mcp_manager

    def _load_state(self) -> dict[str, Any]:
        with self._lock:
            state = _default_state()
            if not self.state_path.exists():
                return state
            try:
                raw = json.loads(self.state_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    cfg = raw.get("config")
                    if isinstance(cfg, dict):
                        state["config"].update({
                            "enabled": bool(cfg.get("enabled", DEFAULT_CONFIG["enabled"])),
                            "morning_hour": _validate_hour(
                                cfg.get("morning_hour", DEFAULT_CONFIG["morning_hour"]),
                                "morning_hour",
                            ),
                            "evening_hour": _validate_hour(
                                cfg.get("evening_hour", DEFAULT_CONFIG["evening_hour"]),
                                "evening_hour",
                            ),
                            "push_enabled": bool(cfg.get("push_enabled", DEFAULT_CONFIG["push_enabled"])),
                        })
                    lt = raw.get("last_triggered")
                    if isinstance(lt, dict):
                        state["last_triggered"]["morning"] = lt.get("morning")
                        state["last_triggered"]["evening"] = lt.get("evening")
                    if isinstance(raw.get("last_briefing"), dict):
                        state["last_briefing"] = raw["last_briefing"]
            except Exception as exc:
                logger.warning("Failed to load ambient_state.json (%s); using defaults.", exc)
            return state

    def _save_state(self, state: dict[str, Any]) -> None:
        with self._lock:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                prefix="ambient_state_",
                suffix=".tmp",
                dir=str(self.state_path.parent),
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump(state, handle, ensure_ascii=False, indent=2)
                os.replace(tmp_name, self.state_path)
            except Exception:
                try:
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
        morning_hour: int | None = None,
        evening_hour: int | None = None,
        push_enabled: bool | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            state = self._load_state()
            cfg = state["config"]
            if enabled is not None:
                cfg["enabled"] = bool(enabled)
            if morning_hour is not None:
                cfg["morning_hour"] = _validate_hour(morning_hour, "morning_hour")
            if evening_hour is not None:
                cfg["evening_hour"] = _validate_hour(evening_hour, "evening_hour")
            if push_enabled is not None:
                cfg["push_enabled"] = bool(push_enabled)
            self._save_state(state)
            return dict(cfg)

    def should_auto_trigger(self, window: BriefingWindow, target_date: str | None = None) -> bool:
        """Returns True if `window` has not yet been triggered on `target_date` (YYYY-MM-DD)."""
        if window not in VALID_WINDOWS:
            raise ValueError(f"Invalid briefing window '{window}'")
        date_str = target_date or date.today().isoformat()
        state = self._load_state()
        return state["last_triggered"].get(window) != date_str

    def mark_triggered(self, window: BriefingWindow, target_date: str | None = None, briefing: dict[str, Any] | None = None) -> None:
        if window not in VALID_WINDOWS:
            raise ValueError(f"Invalid briefing window '{window}'")
        date_str = target_date or date.today().isoformat()
        with self._lock:
            state = self._load_state()
            state["last_triggered"][window] = date_str
            if briefing is not None:
                state["last_briefing"] = briefing
            self._save_state(state)

    def _gather_tasks(self, today_str: str) -> list[dict[str, Any]]:
        try:
            organizer = self._organizer or get_organizer_service()
            return organizer.list_tasks(target_date=today_str)
        except Exception as exc:
            logger.debug("Ambient briefing organizer gather skipped: %s", exc)
            return []

    def _gather_inbox_drafts(self) -> list[dict[str, Any]]:
        try:
            inbox = self._inbox_loader() or {}
            drafts = inbox.get("drafts") or []
            return [
                d for d in drafts
                if isinstance(d, dict) and (d.get("status") or "pending") == "pending"
            ]
        except Exception as exc:
            logger.debug("Ambient briefing inbox gather skipped: %s", exc)
            return []

    async def _gather_upcoming_contacts(self, today_d: date, days: int = 7) -> list[dict[str, Any]]:
        if self._contacts_loader is not None:
            try:
                res = self._contacts_loader(today_d, days)
                if asyncio.iscoroutine(res):
                    res = await res
                return list(res or [])
            except Exception as exc:
                logger.debug("Ambient briefing custom contacts loader failed: %s", exc)
                return []

        try:
            from sqlalchemy import select
            from app.db.session import SessionMaker
            from app.db.tables import Contact, ContactDate

            async with SessionMaker() as db:
                stmt = (
                    select(ContactDate, Contact.name, Contact.relationship)
                    .join(Contact, ContactDate.contact_id == Contact.id)
                    .where(ContactDate.date_type.in_(["birthday", "anniversary"]))
                )
                result = await asyncio.wait_for(db.execute(stmt), timeout=2.5)
                rows = result.all()

            upcoming: list[dict[str, Any]] = []
            for cd, c_name, c_rel in rows:
                try:
                    candidate = cd.date_value.replace(year=today_d.year)
                except ValueError:
                    candidate = date(today_d.year, 2, 28)
                if candidate < today_d:
                    try:
                        candidate = cd.date_value.replace(year=today_d.year + 1)
                    except ValueError:
                        candidate = date(today_d.year + 1, 2, 28)
                delta = (candidate - today_d).days
                if 0 <= delta <= days:
                    upcoming.append({
                        "contact_name": mask_briefing_pii(c_name),
                        "relationship": mask_briefing_pii(c_rel or ""),
                        "date_type": str(cd.date_type),
                        "days_until": delta,
                    })
            upcoming.sort(key=lambda item: (item["days_until"], item["contact_name"]))
            return upcoming
        except Exception as exc:
            logger.debug("Ambient briefing contacts gather skipped: %s", exc)
            return []

    def _gather_system_readiness(self) -> dict[str, Any]:
        chains_summary: dict[str, str] = {}
        try:
            router = self._model_router or get_model_router_service()
            for pipeline in ("chat", "stt", "tts"):
                chain = router.get_chain(pipeline)
                if chain:
                    primary = chain[0]
                    chains_summary[pipeline] = f"{primary.provider}/{primary.model}"
                else:
                    chains_summary[pipeline] = "unconfigured"
        except Exception as exc:
            logger.debug("Ambient briefing model router gather skipped: %s", exc)

        mcp_total = 0
        mcp_ready = 0
        try:
            mgr = self._mcp_manager or get_mcp_manager()
            servers = mgr.list_servers_masked()
            statuses = mgr.list_statuses()
            enabled_servers = [s for s in servers if s.get("enabled", True)]
            mcp_total = len(enabled_servers)
            mcp_ready = sum(
                1 for s in enabled_servers
                if statuses.get(s.get("id", ""), {}).get("connected")
                or statuses.get(s.get("id", ""), {}).get("status") == "connected"
            )
        except Exception as exc:
            logger.debug("Ambient briefing MCP gather skipped: %s", exc)

        return {
            "chains": chains_summary,
            "mcp_total": mcp_total,
            "mcp_ready": mcp_ready,
        }

    async def build_briefing(
        self,
        window: str | None = None,
        *,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Builds a structured ambient briefing payload with PII-masked summaries & action cards."""
        cfg = self.get_config()
        resolved_window = _normalize_window(window, now=now, evening_hour=cfg["evening_hour"])
        current_dt = now or datetime.now().astimezone()
        today_d = current_dt.date()
        today_str = today_d.isoformat()

        tasks = self._gather_tasks(today_str)
        pending_tasks = [t for t in tasks if not t.get("completed_for_date")]
        completed_tasks = [t for t in tasks if t.get("completed_for_date")]

        pending_drafts = self._gather_inbox_drafts()
        upcoming_contacts = await self._gather_upcoming_contacts(today_d)
        system_info = self._gather_system_readiness()

        cards: list[dict[str, Any]] = []

        # 1. Organizer Tasks card
        if pending_tasks:
            top_titles = ", ".join(mask_briefing_pii(t.get("title", "")) for t in pending_tasks[:3])
            cards.append({
                "id": f"tasks-{today_str}",
                "kind": "tasks",
                "title": f"{len(pending_tasks)} pending task{'s' if len(pending_tasks) != 1 else ''} today",
                "subtitle": mask_briefing_pii(f"Next: {top_titles}"),
                "action_route": "/organizer",
                "action_label": "Open Organizer",
                "priority": "high" if len(pending_tasks) >= 3 else "medium",
            })
        elif tasks:
            cards.append({
                "id": f"tasks-{today_str}",
                "kind": "tasks",
                "title": f"All {len(completed_tasks)} tasks completed",
                "subtitle": "Your schedule for today is clear.",
                "action_route": "/organizer",
                "action_label": "View Organizer",
                "priority": "low",
            })

        # 2. Pending Inbox Smart Drafts card
        if pending_drafts:
            draft_titles = ", ".join(
                mask_briefing_pii(f"{d.get('app', 'Inbox')}: {d.get('sender', 'Message')}")
                for d in pending_drafts[:2]
            )
            cards.append({
                "id": f"inbox-{today_str}",
                "kind": "inbox",
                "title": f"{len(pending_drafts)} pending smart reply draft{'s' if len(pending_drafts) != 1 else ''}",
                "subtitle": mask_briefing_pii(draft_titles),
                "action_route": "/inbox",
                "action_label": "Review Drafts",
                "priority": "high" if len(pending_drafts) >= 2 else "medium",
            })

        # 3. Upcoming Contact Dates / Birthdays card (strictly PII-masked)
        if upcoming_contacts:
            first = upcoming_contacts[0]
            c_name = mask_briefing_pii(str(first.get("contact_name") or "Contact"))
            c_type = mask_briefing_pii(str(first.get("date_type") or "event"))
            days_until = int(first.get("days_until", 0))
            when_str = "today" if days_until == 0 else f"in {days_until}d"
            cards.append({
                "id": f"contacts-{today_str}",
                "kind": "contacts",
                "title": f"{c_name}'s {c_type} ({when_str})",
                "subtitle": (
                    f"{len(upcoming_contacts)} upcoming date{'s' if len(upcoming_contacts) != 1 else ''} this week."
                ),
                "action_route": "/contacts",
                "action_label": "View Contacts",
                "priority": "medium" if days_until <= 2 else "low",
            })

        # 4. System Readiness (Active Model Chains & MCP Servers) card
        chains = system_info.get("chains") or {}
        chat_model = chains.get("chat", "unconfigured")
        mcp_ready = system_info.get("mcp_ready", 0)
        mcp_total = system_info.get("mcp_total", 0)
        cards.append({
            "id": f"system-{today_str}",
            "kind": "system",
            "title": "System & Model Readiness",
            "subtitle": f"Chat: {chat_model} | MCP: {mcp_ready}/{mcp_total} ready",
            "action_route": "/settings",
            "action_label": "System Settings",
            "priority": "low",
        })

        greeting = (
            "Good morning. Here is your daily briefing."
            if resolved_window == "morning"
            else "Good evening. Here is your end-of-day briefing."
        )
        summary_parts = [
            f"{len(pending_tasks)} pending task(s)",
            f"{len(pending_drafts)} pending inbox draft(s)",
            f"{len(upcoming_contacts)} upcoming contact date(s)",
            f"MCP {mcp_ready}/{mcp_total} ready",
        ]
        summary = mask_briefing_pii(f"{resolved_window.capitalize()} briefing: " + ", ".join(summary_parts) + ".")

        return {
            "window": resolved_window,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "greeting": greeting,
            "summary": summary,
            "tasks_due": len(pending_tasks),
            "cards": cards,
        }

    async def try_auto_trigger(
        self,
        window: BriefingWindow,
        *,
        now: datetime | None = None,
    ) -> tuple[bool, dict[str, Any] | None]:
        """
        Triggers an automatic briefing at most once per window per calendar date.
        Returns `(True, briefing)` if triggered, `(False, None)` if already triggered or disabled.
        """
        cfg = self.get_config()
        if not cfg.get("enabled", True):
            return False, None

        current_dt = now or datetime.now().astimezone()
        date_str = current_dt.date().isoformat()

        with self._lock:
            if not self.should_auto_trigger(window, target_date=date_str):
                return False, None
            briefing = await self.build_briefing(window=window, now=current_dt)
            self.mark_triggered(window, target_date=date_str, briefing=briefing)
            return True, briefing

    async def trigger_manual(
        self,
        window: str | None = None,
        *,
        force: bool = True,
        now: datetime | None = None,
    ) -> tuple[bool, dict[str, Any]]:
        """
        Manual trigger used by `POST /api/v1/ambient/trigger`.
        If `force=False`, respects once-per-day deduplication.
        """
        cfg = self.get_config()
        current_dt = now or datetime.now().astimezone()
        resolved_window = _normalize_window(window, now=current_dt, evening_hour=cfg["evening_hour"])
        date_str = current_dt.date().isoformat()

        if not force and not self.should_auto_trigger(resolved_window, target_date=date_str):
            state = self._load_state()
            cached = state.get("last_briefing")
            if isinstance(cached, dict) and cached.get("window") == resolved_window:
                return False, cached
            briefing = await self.build_briefing(window=resolved_window, now=current_dt)
            return False, briefing

        briefing = await self.build_briefing(window=resolved_window, now=current_dt)
        self.mark_triggered(resolved_window, target_date=date_str, briefing=briefing)
        if cfg.get("push_enabled", True):
            await broadcast_ambient_briefing(briefing)
        return True, briefing


async def broadcast_ambient_briefing(briefing: dict[str, Any]) -> int:
    """Emits `nexus.ambient.briefing` to all connected WebSocket sessions on `nexus`."""
    from app.communication.websocket_manager import websocket_manager

    payload = {
        "type": "nexus.ambient.briefing",
        "briefing": briefing,
    }
    sent = 0
    for conn in tuple(websocket_manager._connections.values()):
        if conn.channel == "nexus":
            try:
                await websocket_manager.send_json(conn, payload)
                sent += 1
            except Exception as exc:
                logger.debug("Failed to push ambient briefing to connection %s: %s", conn.connection_id, exc)
    return sent


def _window_for_hour(hour: int, morning_hour: int, evening_hour: int) -> BriefingWindow | None:
    if hour == morning_hour:
        return "morning"
    if hour == evening_hour:
        return "evening"
    return None


async def watch_ambient_briefings(
    poll_interval: float = 60.0,
    service: AmbientBriefingService | None = None,
) -> None:
    """Lightweight async ambient scheduler loop started/stopped cleanly in lifespan.py."""
    svc = service or get_ambient_briefing_service()
    while True:
        try:
            cfg = svc.get_config()
            if cfg.get("enabled", True):
                now = datetime.now().astimezone()
                window = _window_for_hour(now.hour, cfg["morning_hour"], cfg["evening_hour"])
                if window is not None:
                    triggered, briefing = await svc.try_auto_trigger(window, now=now)
                    if triggered and briefing is not None and cfg.get("push_enabled", True):
                        await broadcast_ambient_briefing(briefing)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("Ambient briefing scheduler tick error: %s", exc)
        await asyncio.sleep(poll_interval)


@lru_cache(maxsize=1)
def get_ambient_briefing_service() -> AmbientBriefingService:
    return AmbientBriefingService()
