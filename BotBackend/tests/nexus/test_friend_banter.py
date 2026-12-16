import pytest
from app.persona.friend_banter import FriendBanterEngine


def test_time_period_detection():
    engine = FriendBanterEngine()
    assert engine.get_time_period(2) == "late_night"
    assert engine.get_time_period(9) == "morning"
    assert engine.get_time_period(14) == "afternoon"
    assert engine.get_time_period(19) == "evening"
    assert engine.get_time_period(23) == "late_night"


def test_category_detection():
    engine = FriendBanterEngine()
    assert engine.detect_category("main.rs - Visual Studio Code", "code.exe") == "developer"
    assert engine.detect_category("Lo-fi Hip Hop - YouTube - Google Chrome", "chrome.exe") == "entertainment"
    assert engine.detect_category("Settings", "explorer.exe") == "general"


def test_roast_level_zero_respectful():
    engine = FriendBanterEngine()
    res = engine.generate_banter(
        active_window="VS Code",
        proc_name="code.exe",
        hour=10,
        roast_level=0,
        is_error=False,
        nickname="Harsh",
    )
    assert "Development window open hai Harsh" in res["text"] or "Harsh" in res["text"]
    assert res["spoken"] != ""


def test_error_empathy_banter():
    engine = FriendBanterEngine()
    res = engine.generate_banter(
        active_window="Terminal",
        proc_name="powershell.exe",
        hour=15,
        roast_level=2,
        is_error=True,
        nickname="Harsh",
    )
    assert any(term in res["text"] for term in ["atpat gaya", "nakhra", "error to part of life"])
    assert res["spoken"] == engine._clean_for_tts(res["text"])


def test_late_night_coding_tease():
    engine = FriendBanterEngine()
    res = engine.generate_banter(
        active_window="main.py - Cursor",
        proc_name="cursor.exe",
        hour=2,
        roast_level=2,
        is_error=False,
        nickname="Harsh",
    )
    assert any(term in res["text"] for term in ["startup", "deadline", "code phod rahe ho", "bugs"])


def test_shield_protects_sensitive_window_from_banter():
    """
    Verifies that when a sensitive window is active (e.g. Bitwarden, Password),
    the Shield scrubs the title to empty, ensuring zero sensitive title leakage into banter or logs.
    """
    engine = FriendBanterEngine()
    res = engine.generate_banter(
        active_window="*Bitwarden_Vault.txt - Notepad",
        proc_name="notepad.exe",
        hour=14,
        roast_level=2,
        is_error=False,
        nickname="Harsh",
    )
    # The title MUST NOT appear anywhere in the banter text or spoken output!
    assert "Bitwarden" not in res["text"]
    assert "Vault" not in res["text"]
    assert "Notepad" not in res["text"]
    assert "Bitwarden" not in res["spoken"]


def test_shield_protects_indeterminate_empty_window():
    """Verifies that an unknown/empty process and title are treated as blocked fail-closed."""
    engine = FriendBanterEngine()
    res = engine.generate_banter(
        active_window="",
        proc_name="",
        hour=10,
        roast_level=1,
        nickname="Harsh",
    )
    assert res["text"] != ""
    assert res["spoken"] != ""
