import asyncio
import time
from types import SimpleNamespace

import pytest

from app.nexus.application.fast_router import FastIntentRouter
from app.services import laptop_watch as lw


@pytest.fixture(autouse=True)
def _clean(tmp_path, monkeypatch):
    monkeypatch.setattr(lw, "_STATE_FILE", tmp_path / "watch.json")
    for store in (lw._events, lw._last_said, lw._announced):
        store.clear()


@pytest.mark.parametrize("text, mode", [
    ("laptop par nazar rakho", "on"), ("लैपटॉप पर नज़र रखो", "on"), ("nazar rakhna band karo", "off"),
    ("kya hua?", "report"), ("laptop par kya kya hua", "report"), ("क्या हुआ", "report"), ("koi message aaya kya", "report"),
    ("jawab sunao", "read"), ("जवाब सुनाओ", "read"),
])
def test_orders(text, mode):
    assert lw.match_watch(text) == mode
    step = FastIntentRouter().match_plan(text)[0]
    assert (step.action, step.parameters) == ("recipe.laptop_watch", {"mode": mode})


@pytest.mark.parametrize("text", ["kya hua match mein kal", "nazar ka chashma kharido", "message bhejo Rahul ko", "jawab kya hai"])
def test_other_talk_is_left_alone(text):
    assert lw.match_watch(text) is None and lw.expand_order(text) == text


ITEM = {"app": "WhatsApp", "title": "Test Dost", "body": "kal aaoge?"}
DRAFT = {"draft_reply": "Haan, aaunga."}


def test_off_until_asked():
    assert lw.on_notification(ITEM, DRAFT) is None and not lw._events
    assert "nahi rakh raha" in lw.command("report")["summary"]


def test_says_who_but_not_the_message_then_reports_and_sends_only_on_order():
    lw.command("on")
    line = lw.on_notification(ITEM, DRAFT)
    assert "Test Dost" in line and "kal aaoge" not in line
    assert lw.on_notification(ITEM, DRAFT) is None  # not read out message by message
    lw.on_window_events([("opened", "EXCEL.EXE"), ("opened", "powershell.exe"), ("attention", "whatsapp.exe")])
    report = lw.command("report")["summary"]
    assert "kal aaoge?" in report and "Excel khula" in report and "owershell" not in report and "chamka" in report
    assert "naya nahi" in lw.command("report")["summary"]
    assert "Haan, aaunga." in lw.command("read")["summary"]
    assert lw.expand_order("haan jawab bhej do").endswith('from "Test Dost", type and send this reply: Haan, aaunga.')
    lw._announced["at"] -= lw.ORDER_VALID_S + 1
    assert lw.expand_order("jawab bhej do") == "jawab bhej do"
    lw.command("off")
    assert not lw._events and not lw.is_on()


def test_speaks_only_on_the_desktop_app_and_not_during_a_task(monkeypatch):
    from app.communication import websocket_manager as wm

    sent = []

    class Fake:
        _connections = {
            i: SimpleNamespace(user_id=u, channel="nexus", platform=p)
            for i, (u, p) in enumerate([("1", "desktop"), ("1", "browser"), ("2", "desktop")])
        }

        async def send_json(self, conn, message):
            sent.append((conn.user_id, conn.platform, message["type"]))

        async def send_bytes(self, conn, payload):
            sent.append((conn.user_id, conn.platform, payload))

    monkeypatch.setattr(wm, "websocket_manager", Fake())

    async def speak(_):
        return b"wav"

    asyncio.run(lw.say("x", speak, lambda uid: uid == "2"))
    assert sent == [("1", "desktop", "nexus.voice.progress"), ("1", "desktop", b"wav")]
