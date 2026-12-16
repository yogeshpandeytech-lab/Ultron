"""Zero-Trust AI Governor for budget, privacy, kill-switch, and secret-safe audit logging."""

from __future__ import annotations

import json
import logging
import os
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from typing import Any, Literal

from app.core.sanitizer import mask_secrets

logger = logging.getLogger(__name__)

PrivacyMode = Literal["balanced", "local_only"]
MAX_AUDIT_ENTRIES = 200


def _default_storage_path() -> Path:
    base_dir = Path(__file__).resolve().parent.parent.parent
    data_dir = base_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir / "ai_governor.json"


def _today_iso() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _mask_text(value: Any) -> str:
    if value is None:
        return ""
    masked, _ = mask_secrets(str(value))
    return masked


class AIGovernor:
    """
    Thread-safe, atomically persisted Zero-Trust AI Governor.

    Enforces:
    - Global AI Kill-Switch (`global_halted`)
    - Privacy mode (`balanced` vs `local_only` blocking cloud specialists)
    - Daily USD budget cap with automatic calendar-date rollover
    - Secret-masked audit ledger capped at the latest 200 entries
    """

    def __init__(self, storage_path: Path | str | None = None) -> None:
        self._path = Path(storage_path) if storage_path is not None else _default_storage_path()
        self._lock = RLock()
        self._state: dict[str, Any] = self._default_state()
        self._load()

    @staticmethod
    def _default_state() -> dict[str, Any]:
        return {
            "global_halted": False,
            "halt_reason": None,
            "daily_budget_usd": 5.0,
            "spent_today_usd": 0.0,
            "date": _today_iso(),
            "privacy_mode": "balanced",
            "audit_ledger": [],
        }

    def _load(self) -> None:
        with self._lock:
            if not self._path.exists():
                self._state = self._default_state()
                self._persist_locked()
                return
            try:
                raw = json.loads(self._path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    raise ValueError("Invalid governor state format")
            except Exception as exc:
                logger.warning("Failed to load ai_governor.json (%s); resetting to defaults.", exc)
                self._state = self._default_state()
                self._persist_locked()
                return

            defaults = self._default_state()
            merged = {
                "global_halted": bool(raw.get("global_halted", defaults["global_halted"])),
                "halt_reason": raw.get("halt_reason"),
                "daily_budget_usd": max(0.0, float(raw.get("daily_budget_usd", defaults["daily_budget_usd"]))),
                "spent_today_usd": max(0.0, float(raw.get("spent_today_usd", defaults["spent_today_usd"]))),
                "date": str(raw.get("date") or defaults["date"]),
                "privacy_mode": raw.get("privacy_mode") if raw.get("privacy_mode") in ("balanced", "local_only") else "balanced",
                "audit_ledger": list(raw.get("audit_ledger") or [])[-MAX_AUDIT_ENTRIES:],
            }
            self._state = merged
            if self._rollover_date_locked():
                self._persist_locked()

    def _persist_locked(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self._state, indent=2, ensure_ascii=False)
        fd, tmp_name = tempfile.mkstemp(
            prefix=".ai_governor_",
            suffix=".tmp",
            dir=str(self._path.parent),
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            import time
            for attempt in range(4):
                try:
                    os.replace(tmp_name, self._path)
                    break
                except PermissionError:
                    if attempt == 3:
                        raise
                    time.sleep(0.01)
        finally:
            if os.path.exists(tmp_name):
                try:
                    os.remove(tmp_name)
                except OSError:
                    pass

    def _rollover_date_locked(self) -> bool:
        today = _today_iso()
        if self._state.get("date") != today:
            self._state["date"] = today
            self._state["spent_today_usd"] = 0.0
            return True
        return False

    def get_status(self) -> dict[str, Any]:
        """Return a snapshot of the governor policy, spend, and audit ledger."""
        with self._lock:
            if self._rollover_date_locked():
                self._persist_locked()
            budget = float(self._state["daily_budget_usd"])
            spent = float(self._state["spent_today_usd"])
            return {
                "global_halted": bool(self._state["global_halted"]),
                "halt_reason": self._state.get("halt_reason"),
                "daily_budget_usd": budget,
                "spent_today_usd": round(spent, 6),
                "remaining_budget_usd": round(max(0.0, budget - spent), 6),
                "date": self._state["date"],
                "privacy_mode": self._state["privacy_mode"],
                "audit_ledger": list(self._state["audit_ledger"]),
            }

    def update_policy(
        self,
        *,
        daily_budget_usd: float | None = None,
        privacy_mode: PrivacyMode | None = None,
    ) -> dict[str, Any]:
        """Update daily USD budget and/or privacy mode."""
        with self._lock:
            self._rollover_date_locked()
            if daily_budget_usd is not None:
                budget_val = float(daily_budget_usd)
                if budget_val < 0.0:
                    raise ValueError("daily_budget_usd must be >= 0.0")
                self._state["daily_budget_usd"] = budget_val
            if privacy_mode is not None:
                if privacy_mode not in ("balanced", "local_only"):
                    raise ValueError("privacy_mode must be 'balanced' or 'local_only'")
                self._state["privacy_mode"] = privacy_mode
            self._persist_locked()
            return self.get_status()

    def halt_all(self, reason: str | None = None) -> dict[str, Any]:
        """Activate the Global AI Kill-Switch, blocking all new delegations."""
        with self._lock:
            self._rollover_date_locked()
            clean_reason = _mask_text(reason).strip() if reason else "Global AI Kill-Switch activated"
            self._state["global_halted"] = True
            self._state["halt_reason"] = clean_reason
            self._append_audit_locked(
                agent_id="governor",
                action="halt_all",
                status="halted",
                cost_usd=0.0,
                verified=True,
                summary=clean_reason,
            )
            self._persist_locked()
            return self.get_status()

    def resume_all(self) -> dict[str, Any]:
        """Deactivate the Global AI Kill-Switch and resume delegations."""
        with self._lock:
            self._rollover_date_locked()
            self._state["global_halted"] = False
            self._state["halt_reason"] = None
            self._append_audit_locked(
                agent_id="governor",
                action="resume_all",
                status="resumed",
                cost_usd=0.0,
                verified=True,
                summary="Global AI execution resumed by operator.",
            )
            self._persist_locked()
            return self.get_status()

    def check_allowed(
        self,
        agent_id: str,
        is_cloud: bool = False,
        estimated_cost_usd: float = 0.0,
    ) -> dict[str, Any]:
        """
        Evaluate whether an agent delegation is permitted under Zero-Trust policies.

        Returns `{ allowed: bool, status: str, reason: str, detail: str }`.
        """
        with self._lock:
            if self._rollover_date_locked():
                self._persist_locked()

            if self._state.get("global_halted"):
                return {
                    "allowed": False,
                    "status": "halted",
                    "reason": "halted",
                    "detail": self._state.get("halt_reason") or "Global AI Kill-Switch is active.",
                }

            if self._state.get("privacy_mode") == "local_only" and is_cloud:
                return {
                    "allowed": False,
                    "status": "blocked",
                    "reason": "privacy_local_only",
                    "detail": f"Cloud specialist '{agent_id}' is blocked under local_only privacy mode.",
                }

            est_cost = max(0.0, float(estimated_cost_usd))
            budget = float(self._state["daily_budget_usd"])
            spent = float(self._state["spent_today_usd"])
            if spent + est_cost > budget + 1e-9:
                return {
                    "allowed": False,
                    "status": "blocked",
                    "reason": "budget_exceeded",
                    "detail": (
                        f"Estimated cost ${est_cost:.4f} exceeds remaining daily budget "
                        f"(${max(0.0, budget - spent):.4f} of ${budget:.2f})."
                    ),
                }

            return {
                "allowed": True,
                "status": "allowed",
                "reason": "ok",
                "detail": "Delegation permitted.",
            }

    def _append_audit_locked(
        self,
        *,
        agent_id: str,
        action: str,
        status: str,
        cost_usd: float = 0.0,
        verified: bool = False,
        summary: str = "",
    ) -> dict[str, Any]:
        cost = round(max(0.0, float(cost_usd)), 6)
        if cost > 0.0:
            self._state["spent_today_usd"] = round(float(self._state["spent_today_usd"]) + cost, 6)

        entry = {
            "id": uuid.uuid4().hex[:12],
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "agent_id": _mask_text(agent_id),
            "action": _mask_text(action),
            "status": _mask_text(status),
            "cost_usd": cost,
            "verified": bool(verified),
            "summary": _mask_text(summary),
        }
        ledger = list(self._state.get("audit_ledger") or [])
        ledger.append(entry)
        self._state["audit_ledger"] = ledger[-MAX_AUDIT_ENTRIES:]
        return entry

    def record_audit(
        self,
        *,
        agent_id: str,
        action: str,
        status: str,
        cost_usd: float = 0.0,
        verified: bool = False,
        summary: str = "",
    ) -> dict[str, Any]:
        """Sanitize and record an audit entry, updating daily spend atomically."""
        with self._lock:
            self._rollover_date_locked()
            entry = self._append_audit_locked(
                agent_id=agent_id,
                action=action,
                status=status,
                cost_usd=cost_usd,
                verified=verified,
                summary=summary,
            )
            self._persist_locked()
            return entry


_governor_instance: AIGovernor | None = None
_governor_lock = RLock()


def get_ai_governor() -> AIGovernor:
    """Return the process-wide singleton AIGovernor."""
    global _governor_instance
    with _governor_lock:
        if _governor_instance is None:
            _governor_instance = AIGovernor()
        return _governor_instance
