import asyncio
import subprocess
import sys
import time

import pytest

from app.nexus.infrastructure import window_events as we


@pytest.fixture(autouse=True)
def _quick(monkeypatch):
    monkeypatch.setattr(we, "OPEN_WAIT_S", 0.6)
    monkeypatch.setattr(we, "CLOSE_WAIT_S", 0.6)
    monkeypatch.setattr(we, "_GRACE_S", 0.3)
    monkeypatch.setattr(we, "is_listening", lambda: True)
    we._events.clear()


def _open(monkeypatch, app, before, after):
    monkeypatch.setattr(we, "_windows", lambda: before)

    async def run():
        proof = await we.watch("app.open", {"app_name": app})
        monkeypatch.setattr(we, "_windows", lambda: after)
        for hwnd in after.keys() - before.keys():
            we._events.append((time.monotonic(), we._SHOW, hwnd))
        return await proof.result()

    return asyncio.run(run())


def test_open_needs_a_window(monkeypatch):
    chrome = {1: ("chrome.exe", "how to use notepad - Google Chrome")}
    assert _open(monkeypatch, "notepad", chrome, {**chrome, 2: ("Notepad.exe", "Untitled - Notepad")})["hwnd"] == 2
    no = _open(monkeypatch, "notepad", chrome, chrome)
    assert no["confirmed"] is False and "nahi khula" in no["message"]


def test_already_open_and_differently_named(monkeypatch):
    calc = {5: ("ApplicationFrameHost.exe", "Calculator")}
    assert "pehle se" in _open(monkeypatch, "calculator", calc, calc)["message"]
    other = _open(monkeypatch, "my tool", {}, {7: ("mt64.exe", "Start")})
    assert other["confirmed"] and "mt64" in other["message"]
    # ULTRON's own command window is no proof.
    assert _open(monkeypatch, "my tool", {}, {8: ("powershell.exe", "Windows PowerShell")})["confirmed"] is False


@pytest.mark.parametrize("gone", [True, False])
def test_close_needs_the_process_gone(monkeypatch, gone):
    monkeypatch.setattr(we, "_windows", lambda: {})
    monkeypatch.setattr(we, "_processes", lambda app: {(10, 1.0)})

    async def run():
        proof = await we.watch("app.close", {"app": "notepad.exe"})
        if gone:
            monkeypatch.setattr(we, "_processes", lambda app: {(11, 2.0)})  # a new one is not the old one
        return await proof.result()

    assert asyncio.run(run())["confirmed"] is gone


def test_other_actions_are_not_watched():
    assert asyncio.run(we.watch("media.control", {"app": "x"})) is None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_real_windows_events(monkeypatch):
    monkeypatch.undo()
    we.start()
    assert we._listening.wait(5)
    code = "import tkinter as t;r=t.Tk();r.title('ultronproof');r.after(60000,r.destroy);r.mainloop()"

    async def run():
        proof = await we.watch("app.open", {"app_name": "ultronproof"})
        child = subprocess.Popen([sys.executable, "-c", code])
        try:
            result = await proof.result()
            assert result["confirmed"] and any(h == result["hwnd"] for _, _, h in tuple(we._events))
        finally:
            child.kill()
            child.wait()
        for _ in range(40):
            if any(e == we._DESTROY and h == result["hwnd"] for _, e, h in tuple(we._events)):
                return
            await asyncio.sleep(0.1)
        raise AssertionError("no close event from Windows")

    try:
        asyncio.run(run())
    finally:
        we.stop()
    assert not we.is_listening()
