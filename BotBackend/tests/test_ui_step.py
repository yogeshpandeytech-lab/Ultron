"""ui.step against a real little window: find by name, wait, act once, and prove the result."""

from __future__ import annotations

import subprocess
import sys
import time

import pytest

from app.nexus.application.orchestrator import _sends_chat_message
from app.nexus.application.policy import ACTION_POLICY_TIERS
from app.nexus.application.registry import build_default_registry
from app.nexus.infrastructure import windows_ui_step
from app.nexus.infrastructure.windows_ui_step import ui_step

TITLE = "ULTRON step bench"
APP = TITLE

# "Late" turns up after 2 s, "Dead" does nothing, "Busy" never becomes enabled.
WINDOW = r"""
Add-Type -AssemblyName System.Windows.Forms
$f = New-Object Windows.Forms.Form; $f.Text = 'ULTRON step bench'; $f.Width = 420; $f.Height = 420
$y = 10
function Add($type, $text, $name) { $c = New-Object "Windows.Forms.$type"; $c.Text = $text; if ($name) { $c.AccessibleName = $name }; $c.Left = 10; $c.Top = $script:y; $c.Width = 360; $script:y += 32; $f.Controls.Add($c); $c }
$status = Add Label 'Nothing yet' ''
$box = Add TextBox '' 'Customer name'
$pass = Add TextBox '' 'Secret code'; $pass.UseSystemPasswordChar = $true
$chk = Add CheckBox 'Remind me' 'Remind me'
$save = Add Button 'Save order' 'Save order'; $n = 0
$save.Add_Click({ $script:n++; $status.Text = "Saved $($script:n) for $($box.Text)" })
$dead = Add Button 'Dead button' 'Dead button'
$busy = Add Button 'Busy button' 'Busy button'; $busy.Enabled = $false
$send = Add Button 'Send now' 'Send now'; $send.Add_Click({ $status.Text = 'SENT' })
$a = Add Button 'Twin' 'Twin'; $b = Add Button 'Twin' 'Twin'; $b.Add_Click({ $status.Text = 'Second twin' })
$t = New-Object Windows.Forms.Timer; $t.Interval = 2000
$t.Add_Tick({ $t.Stop(); $l = Add Button 'Late button' 'Late button'; $l.Add_Click({ $status.Text = 'Late pressed' }) })
$f.Add_Shown({ $t.Start() })
[Windows.Forms.Application]::Run($f)
"""


@pytest.fixture(scope="module")
def window():
    if sys.platform != "win32":
        pytest.skip("Windows only")
    proc = subprocess.Popen(["powershell", "-NoProfile", "-Command", WINDOW], creationflags=subprocess.CREATE_NO_WINDOW)
    for _ in range(60):
        if windows_ui_step.find_target_binding(APP):
            break
        time.sleep(0.25)
    else:
        proc.kill()
        pytest.skip("no desktop to open a window on")
    yield proc
    proc.kill()


def test_waits_for_a_button_that_appears_late(window):
    res = ui_step(target_app=APP, name="Late button", expect="Late pressed")
    assert res["ok"] and res["verified"], res


def test_typing_and_a_click_are_proven_and_done_once(window):
    typed = ui_step(target_app=APP, do="type", name="Customer name", value="Asha's \"shop\"; $x")
    assert typed["ok"] and typed["verified"], typed
    res = ui_step(target_app=APP, name="Save order", expect="Saved 1 for Asha's")
    assert res["ok"] and res["verified"], res
    again = ui_step(target_app=APP, name="Save order", expect="Saved 2 for")
    assert again["ok"], again


def test_a_click_that_does_nothing_is_a_failure_not_a_success(window):
    res = ui_step(target_app=APP, name="Dead button", expect="Finished", timeout_s=1)
    assert res["ok"] is False and res["stage"] == "check" and res["acted"] is True
    unchecked = ui_step(target_app=APP, name="Dead button", timeout_s=1)
    assert unchecked["ok"] is True and unchecked["verified"] is False


def test_switch_ends_in_the_asked_state(window):
    for _ in range(2):  # asking twice must not flip it back
        res = ui_step(target_app=APP, do="check", name="Remind me")
        assert res["ok"] and res["verified"], res
    assert ui_step(target_app=APP, do="uncheck", name="Remind me")["verified"]


def test_failures_explain_themselves(window):
    missing = ui_step(target_app=APP, name="Checkout", timeout_s=1)
    assert missing["stage"] == "find" and any("Save order" in c for c in missing["controls"]), missing
    busy = ui_step(target_app=APP, name="Busy button", timeout_s=1)
    assert busy["stage"] == "wait", busy
    twins = ui_step(target_app=APP, name="Twin", timeout_s=1)
    assert twins["ok"] is False and len(twins["controls"]) == 2, twins
    assert ui_step(target_app=APP, name="Twin", index=2, expect="Second twin")["ok"]


def test_never_types_a_password_or_presses_send_on_a_loose_match(window):
    assert ui_step(target_app=APP, do="type", name="Secret code", value="x", timeout_s=1).get("blocked") == "password"
    loose = ui_step(target_app=APP, name="Sen", timeout_s=1)
    assert loose["ok"] is False and "exact name" in loose["reason"], loose


def test_ui_step_is_known_everywhere_and_chat_send_needs_a_yes():
    assert build_default_registry().get_handler("ui.step") is not None
    assert "ui.step" in ACTION_POLICY_TIERS
    assert _sends_chat_message("ui.step", {"target_app": "teams", "name": "Send (Ctrl+Enter)"})
    assert not _sends_chat_message("ui.step", {"target_app": "teams", "do": "type", "name": "Type a message", "value": "hi"})
    assert not _sends_chat_message("ui.step", {"target_app": "notepad", "name": "Send"})


def test_whatsapp_web_in_chrome_counts_as_a_chat_app():
    goal = 'WhatsApp kholo, "Vishal Tara Bua" chat mein jao aur yeh message bhejo'
    # 22 Dec: Enter in WhatsApp Web (chrome.exe) sent the message without asking.
    assert _sends_chat_message("input.key_press", {"key": "Enter"}, "chrome.exe", goal)
    assert _sends_chat_message("input.type_text", {"text": "line 1\nline 2"}, "chrome.exe", goal)
    # A browser alone is not a chat: Enter in a search box stays free.
    assert not _sends_chat_message("input.key_press", {"key": "Enter"}, "chrome.exe", "youtube pe kesariya chalao")


def test_enter_in_whatsapp_web_asks_even_when_the_goal_names_no_app(monkeypatch):
    from app.nexus.application import orchestrator

    monkeypatch.setattr(orchestrator, "_chat_target_title", lambda action, params: "(4) WhatsApp - Google Chrome")
    params = {"target_app": "chrome", "text": "good evening", "press_enter": True}
    assert orchestrator._sends_chat_message("background.type", params, "chrome.exe", "ab unko bhej dena")
    assert orchestrator._sends_chat_message("input.key_press", {"key": "Enter"}, "chrome.exe", "bhej dena")
    monkeypatch.setattr(orchestrator, "_chat_target_title", lambda action, params: "Google Search - Google Chrome")
    assert not orchestrator._sends_chat_message("background.type", params, "chrome.exe", "search karo")
