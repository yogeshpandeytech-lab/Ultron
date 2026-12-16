from __future__ import annotations

from pathlib import Path

from app.nexus.application.planner import NexusPlanner
from app.nexus.application.registry import build_default_registry
from app.services.operator_rules_service import OperatorRulesService


def test_auto_learns_english_and_hinglish_preferences_and_deduplicates(tmp_path: Path):
    svc = OperatorRulesService(path=tmp_path / "rules.json")

    # Non-preference message should be ignored
    assert svc.learn_from_interaction("what is the weather today", source="chat") is None

    # Hinglish voice feedback should auto-create a media rule
    r1 = svc.learn_from_interaction(
        "hamesha purana gaana band karke naya gaana same tab me chalao",
        source="voice",
    )
    assert r1 is not None
    assert r1["category"] == "media_and_browser"
    assert r1["learned_from"] == "auto:voice"

    # Highly overlapping repeat should update instead of duplicating
    r2 = svc.learn_from_interaction(
        "hamesha purana gaana band karke naya gaana same tab me chalao!",
        source="chat",
    )
    assert r2 is not None
    assert r2["id"] == r1["id"]
    assert len(svc.list_rules()) == 1


def test_rules_mask_secrets_and_inject_into_planner_prompt(tmp_path: Path, monkeypatch):
    svc = OperatorRulesService(path=tmp_path / "rules.json")
    fake_secret = "sk-" + ("a" * 32)
    entry = svc.add_or_update_rule(
        f"Always confirm before sending email with key {fake_secret}",
        category="general_intelligence",
        learned_from="feedback",
    )
    assert fake_secret not in entry["rule"]

    import app.services.operator_rules_service as mod
    monkeypatch.setattr(mod, "_singleton", svc)

    async def _dummy_llm(sys_p: str, user_p: str) -> str:
        return '{"execution_mode": null, "action": null, "parameters": {}, "gui_goal": null}'

    planner = NexusPlanner(_dummy_llm, build_default_registry())
    prompt = planner._build_system_prompt()
    assert "OWNER-LEARNED BEHAVIORAL RULES" in prompt
    assert "Always confirm before sending email" in prompt
