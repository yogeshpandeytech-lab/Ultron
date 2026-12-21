"""ULTRON looks at the PC before each step, hides private window titles, and remembers what it did."""
import json

from app.nexus.application.orchestrator import _command_timeout
from app.nexus.infrastructure import situation


def test_private_titles_are_hidden():
    assert situation.is_private_title("*app password abcd efgh - Notepad")
    assert situation.is_private_title("HDFC Bank - NetBanking")
    assert situation.safe_title("my PIN codes.txt - Notepad", "Notepad.exe") == "[private Notepad window]"
    assert situation.safe_title("Untitled - Notepad", "Notepad.exe") == "Untitled - Notepad"
    assert not situation.is_private_title("Chat | Microsoft Teams")


def test_snapshot_text_mentions_windows_hardware_and_private_rule():
    snap = {
        "windows": [
            {"hwnd": 1, "pid": 1, "process": "Notepad.exe", "title": "[private Notepad window]",
             "private": True, "foreground": True, "minimized": False},
            {"hwnd": 2, "pid": 2, "process": "ms-teams.exe", "title": "Chat | Microsoft Teams",
             "private": False, "foreground": False, "minimized": True},
        ],
        "facts": {"cpu_pct": 12.0, "ram": "5 GB free of 32 GB", "battery": "89%",
                  "busy_apps": ["chrome 900MB"], "services": ["audio=running"]},
    }
    text = situation.format_snapshot(snap)
    assert "In front: Notepad.exe" in text
    assert "ms-teams \"Chat | Microsoft Teams\" (min)" in text
    assert "never type into" in text
    assert "battery=89%" in text and "audio=running" in text


def test_journal_roundtrip_masks_and_limits(tmp_path, monkeypatch):
    path = tmp_path / "journal.jsonl"
    monkeypatch.setenv("ULTRON_ACTION_JOURNAL", str(path))
    monkeypatch.setattr(situation, "_JOURNAL_PATH", path)
    for i in range(5):
        situation.journal_step(goal="send report", plan_id="p1" if i < 3 else "p2", step=i,
                               action="app.open", params={"app_name": "notepad"}, ok=i % 2 == 0, window="Notepad.exe")
    situation.journal_step(goal="x", plan_id="p3", step=1, action="input.type_text",
                           params={"text": "my api key sk-abcdefghijklmnopqrstuvwxyz123456"}, ok=True, window="")
    lines = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 6
    assert "sk-abcdefghijklmnopqrstuvwxyz123456" not in lines[-1]["params"]
    recent = situation.recent_journal(limit=3, exclude_plan="p3")
    assert [r["plan_id"] for r in recent] == ["p1", "p2", "p2"]
    assert "app.open ok in Notepad.exe" in situation.format_journal(recent) or "FAILED" in situation.format_journal(recent)


def test_journal_skipped_in_tests_without_explicit_path(tmp_path, monkeypatch):
    monkeypatch.delenv("ULTRON_ACTION_JOURNAL", raising=False)
    path = tmp_path / "j.jsonl"
    monkeypatch.setattr(situation, "_JOURNAL_PATH", path)
    situation.journal_step(goal="g", plan_id="p", step=1, action="a", params={}, ok=True, window="")
    assert not path.exists()


def test_remembered_window_roundtrip():
    situation.remember_window("Notepad.exe", 4242)
    assert situation.remembered_window("notepad") == 4242


def test_typing_timeout_grows_with_text():
    assert _command_timeout("input.mouse_click") == 25.0
    assert _command_timeout("input.type_text", {"text": "hi"}) < 26
    assert _command_timeout("input.type_text", {"text": "x" * 244}) > 35
    assert _command_timeout("input.type_text", {"text": "x" * 5000}) == 300.0
    assert _command_timeout("app.open", {"app_name": "notepad"}) == 60.0


def test_background_type_refuses_private_window(monkeypatch):
    from app.nexus.infrastructure import windows_background as wb

    target = wb.TargetBinding(pid=1, start_time=0, hwnd=1, title="*app password zzz - Notepad", process_name="Notepad.exe")
    monkeypatch.setattr(wb, "_is_win32", lambda: True)
    monkeypatch.setattr(wb, "find_target_binding", lambda app: target)
    res = wb.background_type(target_app="notepad", text="hello")
    assert res["ok"] is False and res["blocked"] == "private_window"
    assert "zzz" not in json.dumps(res)


def test_chat_send_needs_confirmation():
    from app.nexus.application.orchestrator import _sends_chat_message as sends

    assert sends("background.type", {"target_app": "ms-teams", "text": "Neeraj Pandey", "press_enter": True})
    assert sends("input.type_text", {"text": "hello\n"}, "ms-teams.exe")
    assert sends("input.key_press", {"key": "Enter"}, "WhatsApp.exe")
    assert not sends("background.type", {"target_app": "ms-teams", "text": "Neeraj"})
    assert not sends("input.key_press", {"key": "Enter"}, "Notepad.exe")
    assert not sends("background.type", {"target_app": "notepad", "text": "x", "press_enter": True})


def test_gui_launch_does_not_block_the_shell():
    from app.nexus.application.orchestrator import _detach_gui_launch as detach

    assert detach(r"notepad C:\Users\hp\Desktop\report.txt") == (
        "Start-Process -FilePath 'notepad' -ArgumentList '\"C:\\Users\\hp\\Desktop\\report.txt\"'"
    )
    assert detach("notepad.exe") == "Start-Process -FilePath 'notepad'"
    assert detach("Get-Process notepad") == "Get-Process notepad"
    assert detach("notepad a.txt; calc") == "notepad a.txt; calc"


def test_wrong_teams_chat_is_refused():
    from app.nexus.application.orchestrator import _wrong_chat_reason

    goal = "open teams and send hii to neeraj"
    assert "Rajendra Arora" in _wrong_chat_reason(goal, "Chat | Rajendra Arora | Microsoft Teams")
    assert _wrong_chat_reason(goal, "Chat | Neeraj Pandey | Microsoft Teams") == ""
    assert _wrong_chat_reason(goal, "Microsoft Teams") == ""


def test_press_enter_string_false_does_not_press_enter(monkeypatch):
    from app.nexus.infrastructure import windows_background as wb

    posted = []

    class _U:
        def MapVirtualKeyW(self, *a):
            return 0

        def PostMessageW(self, hwnd, msg, w, l):
            posted.append((msg, w))

    class _W:
        user32 = _U()

    target = wb.TargetBinding(pid=1, start_time=0, hwnd=1, title="Untitled - Notepad", process_name="Notepad.exe")
    monkeypatch.setattr(wb, "_is_win32", lambda: True)
    monkeypatch.setattr(wb, "find_target_binding", lambda app: target)
    monkeypatch.setattr(wb, "_resolve_focus_hwnd", lambda t: 1)
    monkeypatch.setattr(wb.ctypes, "windll", _W(), raising=False)
    wb.background_type(target_app="notepad", text="hi", press_enter="false")
    assert all(w != wb.VK_RETURN for _, w in posted)


def test_help_query_drops_private_bits():
    from app.nexus.application.orchestrator import _help_query, _summarize_help

    q = _help_query('send "my secret note" to a@b.com and +91 98765 43210 on teams', "ms-teams.exe")
    assert "a@b.com" not in q and "98765" not in q and "secret" not in q
    assert q.startswith("how to send") and q.endswith("step by step")
    assert _summarize_help({"summary": "Press Ctrl+E"}) == "Press Ctrl+E"
    assert "Open chat" in _summarize_help({"results": [{"title": "Open chat", "snippet": "Click Chat"}]})
