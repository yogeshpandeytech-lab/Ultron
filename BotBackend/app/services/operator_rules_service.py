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


# Meaning-based match between a task and a rule (BGE-M3, the model RAG already uses; it understands Hindi, Hinglish
# and English, so "gaana chalao" ranks a rule about songs first). It only orders the rules, it never drops one:
# on the owner's real rules the scores sit between 0.27 and 0.43, and general rules ("before any task...") score low
# for every task while still applying to it.


def _relevance(goal: str, rules: list[str]) -> tuple[list[float | None], bool]:
    """Score each rule 0..1 against the goal. Uses the embedding model only if the backend already loaded it
    (never loads 2 GB just for this); otherwise counts shared words. Returns (scores, by_meaning).
    A score of None means there is no goal to compare with."""
    if not goal.strip() or not rules:
        return [None] * len(rules), False
    try:
        from app.core import embedding_model

        embedder = embedding_model._embedder
        if embedder is not None:
            goal_vec = embedder.embed_query(goal)["dense"]
            rule_vecs = [embedder.embed_query(r)["dense"] for r in rules]  # cached per rule text
            return [float(sum(a * b for a, b in zip(goal_vec, vec))) for vec in rule_vecs], True
    except Exception:
        pass
    goal_tokens = _normalize_tokens(goal)
    scores: list[float | None] = []
    for rule in rules:
        rule_tokens = _normalize_tokens(rule)
        shared = len(goal_tokens & rule_tokens)
        scores.append(shared / max(1, min(len(goal_tokens), len(rule_tokens))) if goal_tokens else None)
    return scores, False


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

    def format_rules_for_prompt(self, goal: str = "", max_chars: int = 1500, max_rule_chars: int = 220) -> str:
        """Active rules for a task prompt, kept small so they never crowd out the task itself.

        Rules the owner wrote by hand come first. Learned rules follow, the ones closest in meaning to this goal
        first. Each rule is cut to max_rule_chars and the whole block to max_chars.
        """
        active = self.list_rules(active_only=True)
        if not active:
            return ""
        scores, _by_meaning = _relevance(goal, [str(r.get("rule") or "") for r in active])
        ranked = []
        for rule, score in zip(active, scores):
            by_owner = str(rule.get("learned_from") or "").startswith("manual")
            ranked.append((0 if by_owner else 1, -(score or 0.0), rule))
        ranked.sort(key=lambda item: item[:2])

        lines = ["Owner's standing rules (follow them):"]
        used = len(lines[0])
        for _, _, rule in ranked:
            text = " ".join(str(rule["rule"]).split())
            if len(text) > max_rule_chars:
                text = text[: max_rule_chars - 3].rstrip() + "..."
            line = f"- {text}"
            if used + len(line) + 1 > max_chars:
                break
            lines.append(line)
            used += len(line) + 1
        return "\n".join(lines) if len(lines) > 1 else ""

_singleton: OperatorRulesService | None = None


def get_operator_rules_service() -> OperatorRulesService:
    global _singleton
    if _singleton is None:
        _singleton = OperatorRulesService()
    return _singleton
