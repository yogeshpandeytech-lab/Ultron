import asyncio

from app.nexus.application import spoken_status as st
from app.nexus.application.fast_router import FastIntentRouter


def test_names_the_step_and_does_not_repeat_itself(monkeypatch):
    monkeypatch.setattr(st, "FIRST_AFTER_S", 0.01)
    monkeypatch.setattr(st, "EVERY_S", 0.01)
    said = []

    async def speak(screen, voice):
        said.append(screen)
        if len(said) == 1:
            st.note_step("7", "app.open", {"app_name": "Chrome"})

    ticks = iter(range(8))
    asyncio.run(st.narrate("7", speak, lambda: next(ticks, None) is not None))
    # Same step for many ticks: "still on it" is said once, then ULTRON stays quiet.
    assert said == [st.THINKING.screen, "Chrome khol raha hoon.", st.STILL_ON_IT.screen]


def test_quick_work_is_not_commented(monkeypatch):
    monkeypatch.setattr(st, "FIRST_AFTER_S", 0.01)
    said = []

    async def speak(screen, voice):
        said.append(screen)

    asyncio.run(st.narrate("7", speak, lambda: False))
    assert said == []


def test_lines_name_what_is_done():
    assert st.phrase_for("recipe.youtube_play", {"query": "kesariya"}).screen == "YouTube par 'kesariya' dhoondh raha hoon."
    assert st.phrase_for("browser.open_url", {"url": "https://www.example.com/a"}).screen == "example.com khol raha hoon."
    assert st.phrase_for("file.read", {"path": r"C:\Users\me\notes.txt"}).screen == "notes.txt file par kaam kar raha hoon."
    assert st.phrase_for("mcp__fetch__fetch", {}).screen == "fetch plugin se kaam kar raha hoon."
    assert st.phrase_for("app.close", {"app": "calculator"}).voice == "calculator बंद कर रहा हूँ।"
    # Unknown step: no vague "kaam chal raha hai".
    assert st.phrase_for("something.new", {}) == st.NEXT_STEP


def test_polite_forms_of_play_are_direct():
    for text in ("YouTube pe Kesariya gaana chalaye", "YouTube par Kesariya gaana chalaiye"):
        assert FastIntentRouter().match_plan(text)[0].parameters["play"] is True


def test_every_line_has_hindi_for_the_voice():
    lines = [st.THINKING, st.STILL_ON_IT, st.NEXT_STEP, *(line for _, line in st._KINDS)]
    assert all(line.voice != line.screen for line in lines)
