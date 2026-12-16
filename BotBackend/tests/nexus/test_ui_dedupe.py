"""Unit tests for UI scan deduplication with identical rects in ui_grounding.py.

Verifies that parse_elements in app.nexus.application.ui_grounding:
1. Prefers enabled over disabled (e.g. Chrome Maximize vs Restore).
2. Prefers MenuItem/Edit/Document/CheckBox/ListItem over Button over containers.
3. Drops disabled elements that share a rect with an enabled one (e.g. Forward/Reload).
"""
from app.nexus.application.ui_grounding import parse_elements


def test_chrome_maximize_restore_dedupe():
    # Chrome often dumps both Restore (disabled) and Maximize (enabled) at identical rect
    raw = [
        {"id": 1, "name": "Restore", "type": "Button", "x": 445, "y": 304, "w": 46, "h": 39, "enabled": False, "auto_id": "view_3"},
        {"id": 2, "name": "Maximize", "type": "Button", "x": 445, "y": 304, "w": 46, "h": 39, "enabled": True, "auto_id": "view_2"},
    ]
    out = parse_elements(raw, 1366, 768)
    assert len(out) == 1
    assert out[0].name == "Maximize"
    assert out[0].enabled is True


def test_forward_reload_disabled_drop():
    # Disabled Forward sharing rect with enabled control
    raw = [
        {"id": 1, "name": "Forward", "type": "Button", "x": 79, "y": 349, "w": 34, "h": 34, "enabled": False, "auto_id": "view_1002"},
        {"id": 2, "name": "Reload", "type": "Button", "x": 79, "y": 349, "w": 34, "h": 34, "enabled": True, "auto_id": "view_1003"},
    ]
    out = parse_elements(raw, 1366, 768)
    assert len(out) == 1
    assert out[0].name == "Reload"
    assert out[0].enabled is True


def test_menuitem_over_button_container():
    # Notepad dumps both MenuItem 'File' and Button 'File' at identical rect (62, 94, 41, 32)
    raw = [
        {"id": 1, "name": "File", "type": "Button", "x": 62, "y": 94, "w": 41, "h": 32, "enabled": True, "auto_id": "ContentButton"},
        {"id": 2, "name": "File", "type": "MenuItem", "x": 62, "y": 94, "w": 41, "h": 32, "enabled": True, "auto_id": "File"},
    ]
    out = parse_elements(raw, 1366, 768)
    assert len(out) == 1
    assert out[0].type == "MenuItem"


def test_edit_over_pane_container():
    # Search box sharing rect with its background Pane container
    raw = [
        {"id": 1, "name": "Search container", "type": "Pane", "x": 100, "y": 50, "w": 300, "h": 30, "enabled": True, "auto_id": ""},
        {"id": 2, "name": "Search input", "type": "Edit", "x": 100, "y": 50, "w": 300, "h": 30, "enabled": True, "auto_id": "search_box"},
    ]
    out = parse_elements(raw, 1366, 768)
    assert len(out) == 1
    assert out[0].name == "Search input"
    assert out[0].type == "Edit"


def test_independent_rects_preserved():
    raw = [
        {"id": 1, "name": "Save", "type": "Button", "x": 1200, "y": 720, "w": 80, "h": 40, "enabled": True, "auto_id": "btnSave"},
        {"id": 2, "name": "Text editor", "type": "Document", "x": 10, "y": 60, "w": 1500, "h": 700, "enabled": True, "auto_id": ""},
    ]
    out = parse_elements(raw, 1920, 1080)
    assert len(out) == 2
    assert {e.name for e in out} == {"Save", "Text editor"}

