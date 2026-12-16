"""Self-evolving Owner Rules & Preference Learning Service for ULTRON.

Automatically extracts, deduplicates, and persists owner behavioral rules from
chat, voice, and explicit feedback interactions into ``BotBackend/data/operator_rules.json``.
"""

from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.core.sanitizer import mask_secrets

_DATA_DIR = Path(__file__).resolve().parents[2] / "data"
_DEFAULT_RULES_PATH = _DATA_DIR / "operator_rules.json"

_FEEDBACK_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"\b(always|never|from now on|next time|remember to|don'?t ever|do not)\b", re.IGNORECASE),
    re.compile(r"\b(hamesha|kabhi mat|kabhi nahi|agle baar|mere hisaab se|rule bana|apne rule|mat kholo|mat chalao|bina puche)\b", re.IGNORECASE),
    re.compile(r"\b(prefer|instead of opening|same tab|pehle band|close old|replace in[- ]place)\b", re.IGNORECASE),
]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 2}


class OperatorRulesService:
    """Manages persistent owner behavioral rules and auto-learns from interactions."""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path else _DEFAULT_RULES_PATH
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _load(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            rules = data.get("rules") if isinstance(data, dict) else []
            return [r for r in rules if isinstance(r, dict) and r.get("rule")]
        except Exception:
            return []

    def _save(self, rules: list[dict[str, Any]]) -> None:
        tmp = self.path.with_suffix(".json.tmp")
        payload = json.dumps({"rules": rules}, indent=2, ensure_ascii=False)
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, self.path)

    def list_rules(self, active_only: bool = False) -> list[dict[str, Any]]:
        rules = self._load()
        if active_only:
            return [r for r in rules if r.get("active", True)]
        return rules

    def add_or_update_rule(
        self,
        rule_text: str,
        *,
        category: str = "general_intelligence",
        learned_from: str = "feedback",
        active: bool = True,
    ) -> dict[str, Any]:
        clean_rule, _ = mask_secrets(rule_text.strip())
        if not clean_rule:
            raise ValueError("Rule text cannot be empty.")

        rules = self._load()
        new_tokens = _normalize_tokens(clean_rule)

        # Deduplicate / update highly overlapping rule (>= 70% token overlap)
        for existing in rules:
            ex_tokens = _normalize_tokens(str(existing.get("rule") or ""))
            if not new_tokens or not ex_tokens:
                continue
            overlap = len(new_tokens & ex_tokens) / max(len(new_tokens), len(ex_tokens))
            if overlap >= 0.7:
                existing["rule"] = clean_rule
                existing["category"] = category or existing.get("category", "general_intelligence")
                existing["learned_from"] = learned_from
                existing["active"] = active
                existing["updated_at"] = _utc_now_iso()
                self._save(rules)
                return existing

        entry = {
            "id": f"rule-{uuid.uuid4().hex[:8]}",
            "category": category,
            "rule": clean_rule,
            "learned_from": learned_from,
            "active": active,
            "created_at": _utc_now_iso(),
            "updated_at": _utc_now_iso(),
        }
        rules.append(entry)
        self._save(rules)
        return entry

    def toggle_rule(self, rule_id: str, active: bool) -> dict[str, Any] | None:
        rules = self._load()
        for r in rules:
            if r.get("id") == rule_id:
                r["active"] = active
                r["updated_at"] = _utc_now_iso()
                self._save(rules)
                return r
        return None

    def delete_rule(self, rule_id: str) -> bool:
        rules = self._load()
        filtered = [r for r in rules if r.get("id") != rule_id]
        if len(filtered) == len(rules):
            return False
        self._save(filtered)
        return True

    def detect_preference_signal(self, text: str) -> bool:
        s = (text or "").strip()
        if len(s) < 12 or len(s) > 600:
            return False
        return any(p.search(s) for p in _FEEDBACK_PATTERNS)

    def learn_from_interaction(self, text: str, *, source: str = "chat") -> dict[str, Any] | None:
        """Inspects a chat/voice message and auto-saves a rule if it contains owner preference/feedback."""
        if not self.detect_preference_signal(text):
            return None
        lower = text.lower()
        category = "general_intelligence"
        if any(k in lower for k in ("song", "music", "gaana", "youtube", "tab", "browser", "video")):
            category = "media_and_browser"
        elif any(k in lower for k in ("voice", "speak", "bol", "tts", "audio")):
            category = "voice_and_persona"
        elif any(k in lower for k in ("file", "folder", "delete", "code")):
            category = "system_and_files"
        return self.add_or_update_rule(
            text.strip(),
            category=category,
            learned_from=f"auto:{source}",
            active=True,
        )

    def format_rules_for_prompt(self, max_rules: int = 20) -> str:
        active = self.list_rules(active_only=True)[-max_rules:]
        if not active:
            return ""
        lines = ["OWNER-LEARNED BEHAVIORAL RULES (ALWAYS FOLLOW):"]
        for idx, r in enumerate(active, start=1):
            lines.append(f"{idx}. [{r.get('category', 'general')}] {r['rule']}")
        return "\n".join(lines)


_singleton: OperatorRulesService | None = None


def get_operator_rules_service() -> OperatorRulesService:
    global _singleton
    if _singleton is None:
        _singleton = OperatorRulesService()
    return _singleton
