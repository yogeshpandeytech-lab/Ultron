import pytest

from app.nexus.application.fast_router import FastIntentRouter, match_note
from app.nexus.infrastructure import notepad_note, situation


@pytest.mark.parametrize("text,note", [
    ("Notepad kholo aur usme ULTRON live test likho", "ULTRON live test"),
    ("notepad mein kal 5 baje meeting hai likho", "kal 5 baje meeting hai"),
    ("open notepad and write buy milk", "buy milk"), ("type hello world in notepad", "hello world"),
    ("Notepad kholo", None), ("notepad mein ek kavita likho", None), ("open notepad and write a story about space", None),
    ("notepad mein hello likho aur neeraj ko bhejo", None),
])
def test_note_phrases(text, note):
    assert match_note(text) == note


def test_note_reaches_the_tool():
    plan = FastIntentRouter().match_plan("Notepad kholo aur usme ULTRON live test likho")
    assert plan[0].action == "recipe.notepad_note" and plan[0].parameters == {"text": "ULTRON live test"}


def test_note_is_written_and_only_claimed_when_the_window_is_there(monkeypatch, tmp_path):
    from app.nexus.application import recipes

    path = tmp_path / "ULTRON Note.txt"
    monkeypatch.setattr(notepad_note, "_note_path", lambda: path)
    monkeypatch.setattr(recipes, "open_in_notepad", lambda p: None)
    monkeypatch.setattr(situation, "list_windows", lambda **k: [{"process": "Notepad.exe", "title": "ULTRON Note.txt - Notepad"}])
    assert notepad_note.write_note("hello")["verified"] and path.read_text(encoding="utf-8") == "hello\n"
    assert notepad_note.write_note("other")["ok"] is False and path.read_text(encoding="utf-8") == "hello\n"
    path.unlink()
    monkeypatch.setattr(situation, "list_windows", lambda **k: [])
    assert notepad_note.write_note("hello", timeout_s=0.1)["ok"] is False


def test_finished_note_counts_as_the_writing():
    from app.nexus.application.orchestrator import _missing_evidence

    goal = "Notepad kholo aur usme ULTRON live test likho"
    assert _missing_evidence(goal, [{"action": "recipe.notepad_note", "ok": True}]) is None
    assert _missing_evidence(goal, [{"action": "app.open", "ok": True}])
