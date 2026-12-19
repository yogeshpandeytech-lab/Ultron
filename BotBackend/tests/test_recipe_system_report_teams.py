"""Fixed recipe: system report -> Notepad -> Teams, without asking an AI for each step."""
import asyncio

import pytest

from app.nexus.application import recipes
from app.nexus.application.fast_router import FastIntentRouter


@pytest.mark.parametrize(
    "query,person",
    [
        ("system check kro, notepad mai system ke baare mai likh kr teams kholo or neeraj pandey ko send kro", "Neeraj Pandey"),
        ("hn system check kro or notpad mai system ke baare mai likh kr teams khol or neeraj pandey ko send kro", "Neeraj Pandey"),
        ("Check the system, write about the system in Notepad, open Teams, and send it to Neeraj Pandey.", "Neeraj Pandey"),
        ("send my system report to rahul on teams", "Rahul"),
    ],
)
def test_recipe_matches_phrasings(query, person):
    assert recipes.match_system_report_teams(query) == person


@pytest.mark.parametrize("query", ["open teams", "check system info", "send hii to neeraj on teams", "system volume 40"])
def test_recipe_ignores_other_tasks(query):
    assert recipes.match_system_report_teams(query) is None


def test_fast_router_routes_to_recipe():
    plan = FastIntentRouter().match_plan("system check kro or teams pe neeraj pandey ko send kro")
    assert plan and plan[0].action == "recipe.system_report_teams"
    assert plan[0].parameters == {"person": "Neeraj Pandey"}


def test_chat_title_check():
    assert recipes.chat_is_with("Chat | Neeraj Pandey | Microsoft Teams", "Neeraj Pandey")
    assert not recipes.chat_is_with("Chat | Rajendra Arora | Microsoft Teams", "Neeraj Pandey")


def _patch_common(monkeypatch, tmp_path, email="neeraj@example.com"):
    monkeypatch.setattr(recipes, "collect_system_report", lambda: "System Report\nCPU: test")
    monkeypatch.setattr(recipes, "save_report", lambda text: tmp_path / "r.txt")
    monkeypatch.setattr(recipes, "open_in_notepad", lambda path: None)

    async def fake_find(user_id, person):
        return ("Neeraj Pandey", email) if email else None

    monkeypatch.setattr(recipes, "_find_contact_email", fake_find)


def test_recipe_does_not_send_without_confirmation(monkeypatch, tmp_path):
    _patch_common(monkeypatch, tmp_path)
    opened = []
    monkeypatch.setattr(recipes.os, "startfile", lambda link: opened.append(link), raising=False)
    res = asyncio.run(recipes.run_system_report_teams(person="Neeraj Pandey", confirmed=False))
    assert res["sent"] is False and not opened



def test_recipe_stops_when_wrong_chat_opens(monkeypatch, tmp_path):
    _patch_common(monkeypatch, tmp_path)
    monkeypatch.setattr(recipes.os, "startfile", lambda link: None, raising=False)
    monkeypatch.setattr(recipes, "_teams_window_title", lambda: "Chat | Rajendra Arora | Microsoft Teams")

    async def no_sleep(_):
        return None

    monkeypatch.setattr(recipes.asyncio, "sleep", no_sleep)
    res = asyncio.run(recipes.run_system_report_teams(person="Neeraj Pandey", confirmed=True))
    assert res["sent"] is False and "Nothing was sent" in res["error"]


def test_recipe_sends_after_checking_chat(monkeypatch, tmp_path):
    _patch_common(monkeypatch, tmp_path)
    links = []
    monkeypatch.setattr(recipes.os, "startfile", lambda link: links.append(link), raising=False)
    monkeypatch.setattr(recipes, "_teams_window_title", lambda: "Chat | Neeraj Pandey | Microsoft Teams")

    async def no_sleep(_):
        return None

    monkeypatch.setattr(recipes.asyncio, "sleep", no_sleep)
    sends = []
    monkeypatch.setattr(recipes, "send_in_open_chat", lambda person, msg, paste=True: sends.append((person, paste)) or (True, ""))
    res = asyncio.run(recipes.run_system_report_teams(person="Neeraj Pandey", confirmed=True))
    assert res["sent"] is True
    assert links[0].startswith("msteams:/l/chat/0/0?users=neeraj%40example.com&message=System%20Report")
    assert sends == [("Neeraj Pandey", False)]


def test_recipe_needs_confirmation_in_policy():
    from app.nexus.application.policy import ACTION_POLICY_TIERS

    risk, needs_confirm, _ = ACTION_POLICY_TIERS["recipe.system_report_teams"]
    assert needs_confirm is True


def test_gui_path_used_when_no_email(monkeypatch, tmp_path):
    _patch_common(monkeypatch, tmp_path, email=None)
    calls = []
    monkeypatch.setattr(recipes, "open_teams_chat_by_gui", lambda person: calls.append(("open", person)) or (True, ""))
    monkeypatch.setattr(recipes, "send_in_open_chat", lambda person, msg, paste=True: calls.append(("send", person)) or (True, ""))
    res = asyncio.run(recipes.run_system_report_teams(person="Neeraj Pandey", confirmed=True))
    assert res["sent"] is True
    assert calls == [("open", "Neeraj Pandey"), ("send", "Neeraj Pandey")]


def test_gui_path_stops_when_chat_not_found(monkeypatch, tmp_path):
    _patch_common(monkeypatch, tmp_path, email=None)
    monkeypatch.setattr(recipes, "open_teams_chat_by_gui", lambda person: (False, "Teams has 7 people called Neeraj Pandey."))
    sent = []
    monkeypatch.setattr(recipes, "send_in_open_chat", lambda *a, **k: sent.append(a) or (True, ""))
    res = asyncio.run(recipes.run_system_report_teams(person="Neeraj Pandey", confirmed=True))
    assert res["sent"] is False and not sent and "7 people" in res["error"]



class _FakeGui:
    """Stands in for pyautogui and UI Automation so the key-press rules can be checked."""

    def __init__(self, title, focused_aid):
        self.title, self.focused_aid, self.keys = title, focused_aid, []

    def uia(self, hwnd, op, want=""):
        out = {"ok": True, "title": self.title, "focused": {"aid": self.focused_aid}}
        if op == "focus_compose":
            out["found"] = True
        if op == "has_message":
            out["found"] = "enter" in self.keys
        if op in {"chats", "people"}:
            out.update(count=0, items=[])
        return out


def _install_fake_gui(monkeypatch, gui):
    import sys
    import types

    fake = types.SimpleNamespace(
        FAILSAFE=True,
        press=lambda k: gui.keys.append(k),
        hotkey=lambda *k: gui.keys.append("+".join(k)),
        click=lambda x, y: gui.keys.append("click"),
    )
    monkeypatch.setitem(sys.modules, "pyautogui", fake)
    monkeypatch.setattr(recipes, "_uia", gui.uia)
    monkeypatch.setattr(recipes, "_bring_teams_forward", lambda timeout=20.0: 1)
    monkeypatch.setattr(recipes, "_teams_window_title", lambda: gui.title)
    monkeypatch.setattr(recipes, "_clipboard_get", lambda: None)
    monkeypatch.setattr(recipes, "_clipboard_set", lambda text: None)
    monkeypatch.setattr(recipes.time, "sleep", lambda s: None)


def test_no_enter_when_other_persons_chat_is_open(monkeypatch):
    gui = _FakeGui("Chat | Rajendra Arora | Microsoft Teams", "new-message-1")
    _install_fake_gui(monkeypatch, gui)
    sent, why = recipes.send_in_open_chat("Neeraj Pandey", "System Report")
    assert not sent and "enter" not in gui.keys and "ctrl+v" not in gui.keys


def test_no_typing_when_search_box_not_focused(monkeypatch):
    # The bug from 07:23: search did not get focus and the name went into another chat.
    gui = _FakeGui("Chat | Rajendra Arora | Microsoft Teams", "new-message-1")
    _install_fake_gui(monkeypatch, gui)
    opened, why = recipes.open_teams_chat_by_gui("Neeraj Pandey")
    assert not opened and "typed nothing" in why
    assert gui.keys == []


def test_send_reports_success_only_when_message_shows_up(monkeypatch):
    gui = _FakeGui("Chat | Neeraj Pandey | Microsoft Teams", "new-message-1")
    _install_fake_gui(monkeypatch, gui)
    sent, why = recipes.send_in_open_chat("Neeraj Pandey", "System Report - test")
    assert sent and gui.keys[-1] == "enter"


def test_send_refuses_when_cursor_not_in_message_box(monkeypatch):
    gui = _FakeGui("Chat | Neeraj Pandey | Microsoft Teams", "ms-searchux-input")
    _install_fake_gui(monkeypatch, gui)
    sent, why = recipes.send_in_open_chat("Neeraj Pandey", "System Report")
    assert not sent and "enter" not in gui.keys
