import asyncio

from app.nexus.application import spoken_status as st
from app.nexus.application.fast_router import FastIntentRouter


def test_says_what_is_happening_and_stops_with_the_work(monkeypatch):
    monkeypatch.setattr(st, "FIRST_AFTER_S", 0.01)
    monkeypatch.setattr(st, "EVERY_S", 0.01)
    said = []

    async def speak(text):
        said.append(text)
        st.note_step("7", "screen.read")

    asyncio.run(st.narrate("7", speak, lambda: len(said) < 3))
    assert said == ["Aapki baat samajh raha hoon, thoda waqt lag raha hai.", "Screen padh raha hoon.", "Abhi bhi isi par laga hoon."]


def test_quick_work_is_not_commented(monkeypatch):
    monkeypatch.setattr(st, "FIRST_AFTER_S", 0.01)
    said = []
    asyncio.run(st.narrate("7", said.append, lambda: False))
    assert said == []


def test_polite_forms_of_play_are_direct():
    for text in ("YouTube pe Kesariya gaana chalaye", "YouTube par Kesariya gaana chalaiye"):
        assert FastIntentRouter().match_plan(text)[0].parameters["play"] is True


def test_every_line_has_hindi_for_the_voice():
    lines = [text for _, text in st._PHRASES] + [st.phrase_for(None), st.phrase_for("unknown.step"), "Abhi bhi isi par laga hoon."]
    assert all(st.for_voice(line) != line for line in lines)
