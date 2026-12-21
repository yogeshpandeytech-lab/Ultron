import pytest

from app.nexus.application.fast_router import match_media
from app.nexus.application.orchestrator import _command_timeout
from app.nexus.infrastructure import media_control as mc


@pytest.mark.parametrize("text,action", [
    ("gaana roko", "pause"), ("gaana band karo", "pause"), ("pause the music", "pause"), ("गाना बंद करो", "pause"),
    ("gaana wapas chalao", "play"), ("resume the song", "play"), ("agla gaana chalao", "next"),
    ("YouTube pe kesariya gaana chalao", None), ("gaana chalao", None), ("notepad band karo", None), ("gaana mat roko", None),
])
def test_media_phrases(text, action):
    assert match_media(text) == action


def _fake(monkeypatch, states):
    sent = []
    monkeypatch.setattr(mc, "media_sessions", lambda: states.pop(0) if len(states) > 1 else states[0])
    monkeypatch.setattr(mc, "_send", lambda app, action: sent.append((app, action)))
    return sent


def test_pause_is_only_claimed_when_windows_shows_it(monkeypatch):
    on, off = {"app": "Chrome", "status": "Playing", "title": "Song"}, {"app": "Chrome", "status": "Paused", "title": "Song"}
    sent = _fake(monkeypatch, [[on], [off]])
    assert mc.control_media("pause")["verified"] and sent == [("Chrome", "pause")]
    _fake(monkeypatch, [[on]])
    assert mc.control_media("pause", timeout_s=0.1)["ok"] is False
    sent = _fake(monkeypatch, [[off]])
    assert mc.control_media("pause")["ok"] and sent == []
    _fake(monkeypatch, [[]])
    assert mc.control_media("pause")["ok"] is False


def test_playing_a_video_gets_time_to_load():
    assert _command_timeout("browser.open_url", {"play": True}) >= 90 > _command_timeout("browser.open_url", {})
