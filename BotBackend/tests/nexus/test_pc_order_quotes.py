"""A "?" inside quoted text to be typed is not the owner asking a question."""

from app.nexus.application.fast_router import is_pc_order


def test_quoted_question_is_still_an_order():
    text = 'Claude app kholo aur yeh prompt likh kar bhejo: "Branch mein koi dikkat hai?" Phir jawab batao.'
    assert is_pc_order(text)


def test_real_question_is_not_an_order():
    assert not is_pc_order("kya notepad khul sakta hai?")
    assert is_pc_order("notepad kholo")


def test_typing_box_found_by_what_it_does():
    from app.nexus.infrastructure.screen_text import choose_items

    items = [
        {"kind": "Button", "name": "New session", "x": 1, "y": 1},
        {"kind": "Edit", "name": "Prompt", "x": 5, "y": 640},
    ]
    assert [i["name"] for i in choose_items(items, "text input box for typing a message")] == ["Prompt"]
    assert choose_items(items, "Settings") == []


def test_terminal_box_is_not_a_chat_box():
    from app.nexus.infrastructure.screen_text import choose_items

    items = [
        {"kind": "Edit", "name": "Terminal input, ULTRON services", "x": 5, "y": 700},
        {"kind": "Edit", "name": "Prompt", "x": 5, "y": 640},
    ]
    assert [i["name"] for i in choose_items(items, "message input box")][0] == "Prompt"
    assert [i["name"] for i in choose_items(items, "terminal input")][0].startswith("Terminal")


def test_opening_a_missing_file_is_refused(tmp_path):
    from app.nexus.application.orchestrator import _missing_file_to_open

    real = tmp_path / "saved.txt"
    real.write_text("ok")
    missing = tmp_path / "never_saved.txt"
    assert _missing_file_to_open("app.open", {"app": "notepad", "path": str(missing)}) == str(missing)
    assert _missing_file_to_open("app.open", {"app": "notepad", "path": str(real)}) == ""
    assert _missing_file_to_open("system.shell_exec", {"command": f'start notepad "{missing}"'}) == str(missing)
    assert _missing_file_to_open("system.shell_exec", {"command": f'Get-Content "{missing}"'}) == ""
