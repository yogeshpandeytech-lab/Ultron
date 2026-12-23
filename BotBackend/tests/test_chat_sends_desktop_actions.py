"""Chat messages that ask to make or open something on the computer go to the task loop, not to an answer."""
from app.services.memory.deterministic_memory import DeterministicMemoryClassifier
from app.services.routes.chat_service import _asks_for_desktop_action

DEMO = ("Aaj ki top 3 technology news web par dhoondho, har ek ka 2 line ka saar banao, aur woh saar "
        "Documents folder mein ULTRON_demo_news.txt naam ki nayi file mein save karo. Phir woh file Notepad mein kholo.")


def test_file_and_app_work_is_a_task():
    assert _asks_for_desktop_action(DEMO)
    assert _asks_for_desktop_action("notepad kholo")
    assert _asks_for_desktop_action("resume ka pdf bana do")


def test_questions_stay_answers():
    assert not _asks_for_desktop_action("python mein file kaise open karte hain?")
    assert not _asks_for_desktop_action("how to open a pdf file")
    assert not _asks_for_desktop_action("aaj ka mausam batao")


def test_saving_a_file_is_not_a_contact_memory():
    assert DeterministicMemoryClassifier.classify_and_extract(DEMO) is None
    assert DeterministicMemoryClassifier.classify_and_extract("Rahul ka birthday 5 March hai yaad rakhna").intent == "remember"
