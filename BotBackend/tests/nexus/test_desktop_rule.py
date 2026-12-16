"""
Unit tests for Desktop Rule Safety.

Covers:
1. Desktop (explorer.exe, desktop class Progman/WorkerW, empty title) -> ALLOWED.
2. Any other process with an empty title -> BLOCKED (fail-closed).
3. Empty process and empty title -> BLOCKED (fail-closed).
4. File Explorer window titled 'Passwords' -> goes through normal sensitive check -> BLOCKED.
   File Explorer window titled 'Documents' -> goes through normal sensitive check -> ALLOWED.
5. get_active_window error (is_blocked_flag=True or empty info) -> BLOCKED.
"""

from app.api.v1.nexus import evaluate_screen_frame_security


def test_desktop_allowed():
    """Case 1: desktop (explorer.exe, desktop class Progman/WorkerW, empty title) allowed."""
    is_sensitive, reason = evaluate_screen_frame_security(
        fg_title="",
        proc_name="explorer.exe",
        class_name="Progman",
    )
    assert is_sensitive is False
    assert reason == ""

    is_sensitive, reason = evaluate_screen_frame_security(
        fg_title="",
        proc_name="explorer.exe",
        class_name="WorkerW",
    )
    assert is_sensitive is False
    assert reason == ""


def test_other_process_with_empty_title_blocked():
    """Case 2: any other process with an empty title blocked (fail-closed)."""
    is_sensitive, reason = evaluate_screen_frame_security(
        fg_title="",
        proc_name="notepad.exe",
        class_name="Notepad",
    )
    assert is_sensitive is True
    assert reason == "Foreground window indeterminate"

    is_sensitive, reason = evaluate_screen_frame_security(
        fg_title="",
        proc_name="chrome.exe",
        class_name="Chrome_WidgetWin_1",
    )
    assert is_sensitive is True
    assert reason == "Foreground window indeterminate"


def test_empty_process_and_empty_title_blocked():
    """Case 3: empty process and empty title blocked."""
    is_sensitive, reason = evaluate_screen_frame_security(
        fg_title="",
        proc_name="",
        class_name="",
    )
    assert is_sensitive is True
    assert reason == "Foreground window indeterminate"


def test_file_explorer_passwords_goes_through_sensitive_check():
    """Case 4: File Explorer window titled 'Passwords' goes through sensitive check."""
    # Sensitive title in explorer -> blocked
    is_sensitive, reason = evaluate_screen_frame_security(
        fg_title="Passwords",
        proc_name="explorer.exe",
        class_name="CabinetWClass",
    )
    assert is_sensitive is True
    assert reason == "Sensitive window active"

    # Non-sensitive title in explorer -> allowed
    is_sensitive, reason = evaluate_screen_frame_security(
        fg_title="Documents",
        proc_name="explorer.exe",
        class_name="CabinetWClass",
    )
    assert is_sensitive is False
    assert reason == ""


def test_get_active_window_error_blocked():
    """Case 5: get_active_window error / indeterminate blocked."""
    is_sensitive, reason = evaluate_screen_frame_security(
        fg_title="",
        proc_name="",
        class_name="",
        is_blocked_flag=True,
    )
    assert is_sensitive is True
    assert reason == "Sensitive window active"

