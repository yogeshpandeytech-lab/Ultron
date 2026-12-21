import asyncio

from app.api.v1.nexus import _STOP_WORK_RE
from app.nexus.application.orchestrator import NexusOrchestrator, _as_step, _position_known
from app.nexus.infrastructure.screen_text import choose_items, group_words, match_score


def test_buttons_in_one_row_stay_apart():
    rows = [["Home Subscribe now", "Home", 10, 100, 40, 12], ["Home Subscribe now", "Subscribe", 200, 100, 70, 12],
            ["Home Subscribe now", "now", 275, 100, 30, 12]]
    items = group_words(rows, 2.0)
    assert [i["name"] for i in items] == ["Home", "Subscribe now"]
    assert items[0]["x"] == 60 and items[0]["y"] == 212


def test_best_match_first():
    items = [{"kind": "text", "name": "Subscribe", "x": 1, "y": 1}, {"kind": "Button", "name": "Subscribe", "x": 300, "y": 300},
             {"kind": "Button", "name": "Back", "x": 5, "y": 90}]
    found = choose_items(items, "subscribe")
    assert [(i["kind"], i["name"]) for i in found] == [("Button", "Subscribe"), ("text", "Subscribe")]
    assert match_score("Back", "subscribe") == 0


def test_click_needs_a_position_that_was_read():
    seen = [{"action": "screen.read", "output": {"summary": 'Button "Save" at (400,300)'}}]
    assert _position_known({"x": 402, "y": 299}, seen)
    assert not _position_known({"x": 500, "y": 500}, seen)
    assert not _position_known({"x": 500, "y": 500}, [])


def test_step_written_as_tool_call():
    assert _as_step({"name": "ui.step", "arguments": {"do": "click"}})["action"] == "ui.step"
    inner = {"action": "app.open", "parameters": {}}
    assert _as_step({"name": "json", "arguments": inner}) == inner
    assert _as_step({"done": True}) == {"done": True}
    assert _as_step(None) is None


def test_stop_words():
    for text in ("stop", "ruko", "Cancel.", "kaam band karo", "रुको"):
        assert _STOP_WORK_RE.match(text), text
    for text in ("notepad band karo", "stop the music on youtube", "aur like bhi karo"):
        assert not _STOP_WORK_RE.match(text), text


def test_speech_during_work_reaches_the_task():
    orch = NexusOrchestrator.__new__(NexusOrchestrator)
    orch._busy_users, orch._live_notes = {}, {}
    seen = []

    async def inner(*, user_id, query):
        assert orch.is_working(user_id)
        assert orch.add_live_instruction(user_id, "like bhi karo")
        seen.append(orch._live_notes_block(user_id))
        return {}

    orch._plan_and_execute_task = inner
    asyncio.run(orch.plan_and_execute_task(user_id="1", query="x"))
    assert "like bhi karo" in seen[0]
    assert not orch.is_working("1") and not orch._live_notes_block("1")
    assert not orch.add_live_instruction("1", "late")


def test_limited_model_is_not_asked_again_in_vain(monkeypatch):
    from app.core.exceptions import ProviderError
    from app.providers.llm import orchestrator as mod

    monkeypatch.setattr(mod, "_MINUTE_READY", {})
    monkeypatch.setattr(mod, "_QUOTA_COOLDOWN", {})
    mod._note_quota_error("groq/a", ProviderError("Groq 429: tokens per minute (TPM) try again in 20s"))
    assert mod._MINUTE_READY["groq/a"] > mod.time.monotonic() + 15
    mod._note_quota_error("free/auto", ProviderError("All connection attempts failed"))
    assert mod._cooling_down("free/auto") and not mod._cooling_down("groq/a")


def test_similar_name_is_not_an_exact_match():
    assert match_score("Liked videos", "Videos") < 0.95
    assert match_score("Videos", "videos") == 1.0


def test_plain_click_wording():
    from app.nexus.application.fast_router import match_click

    assert match_click("is YouTube page mein Shorts par click karo") == {"name": "Shorts", "where": "YouTube"}
    assert match_click("Click on Shorts in this YouTube page.") == {"name": "Shorts", "where": "YouTube"}
    assert match_click("is YouTube channel ke Videos tab par click karo") == {"name": "Videos", "where": "YouTube"}
    assert match_click("Home button par click karo") == {"name": "Home", "where": ""}
    for text in ("click here", "pehle video par click karo", "Shorts par click karo aur like karo", "neele button ka rang kya hai"):
        assert match_click(text) is None, text


def test_quick_click_never_sends_or_deletes():
    from app.nexus.infrastructure.screen_text import click_and_check

    for name in ("Send", "Delete", "Pay now", "Bhejo"):
        assert click_and_check("no such window", name)["ok"] is False
        assert "ui.step" in click_and_check("no such window", name)["reason"]


def test_missing_control_is_reported_not_searched_for(monkeypatch):
    from app.nexus.infrastructure import screen_text, windows_ui_step

    monkeypatch.setattr(screen_text, "window_state", lambda t: ("Page - YouTube", frozenset()))
    monkeypatch.setattr(screen_text, "_visible_links", lambda t: ["Home", "Shorts"])
    monkeypatch.setattr(windows_ui_step, "ui_step", lambda **k: {"ok": False, "stage": "find", "reason": "No control named 'X' appeared."})
    monkeypatch.setattr(screen_text, "read_window", lambda t, f: {"ok": True, "found": False})
    out = screen_text.click_and_check("youtube", "X")
    assert out["missing"] and "Home, Shorts" in out["reason"] and out["ok"] is False
    monkeypatch.setattr(screen_text, "read_window", lambda t, f: {"ok": True, "found": True, "summary": 'text "X" at (5,5)'})
    assert "missing" not in screen_text.click_and_check("youtube", "X")
