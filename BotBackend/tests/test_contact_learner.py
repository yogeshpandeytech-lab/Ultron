"""People named in a request become contacts (app/services/contact_learner.py)."""

import pytest

from app.services.contact_learner import find_people


@pytest.mark.parametrize(
    "text, name, email, phone",
    [
        ("5 minute baad Teams mein Neeraj ko hello bhej do", "Neeraj", None, None),
        ("Teams mein Neeraj Kumar ko hello bhejo", "Neeraj Kumar", None, None),
        ("नीरज को मैसेज भेजो कि मीटिंग 5 बजे है", "नीरज", None, None),
        ("send a mail to Priya Sharma about the report", "Priya Sharma", None, None),
        ("Rahul ka number 98765 43210 hai, usko kal call karna", "Rahul", None, "9876543210"),
        ("Amit ki email amit.k@example.com hai", "Amit", "amit.k@example.com", None),
        ("Ravi se puchho ki file mili ki nahi", "Ravi", None, None),
    ],
)
def test_people_are_found(text, name, email, phone):
    people = find_people(text)
    assert [p.name for p in people] == [name]
    assert (people[0].emails[:1] or [None])[0] == email
    assert (people[0].phones[:1] or [None])[0] == phone


@pytest.mark.parametrize(
    "text",
    [
        "notepad kholo",
        "mujhe batao kya hua",
        "usko message karo",
        "Chrome ko band karo",
        "call the api again",
        "Teams se mere manager ko message bhejo",
    ],
)
def test_no_contact_from_ordinary_words(text):
    assert find_people(text) == []


def test_a_number_is_not_given_to_one_of_two_people():
    people = find_people("Neeraj ko aur Ravi ko 9876543210 par call karo")
    assert {p.name for p in people} == {"Neeraj", "Ravi"}
    assert all(not p.phones for p in people)


@pytest.mark.parametrize(
    "text, answer",
    [
        ("haan", True), ("हाँ", True), ("हां कर दो", True), ("haan save kar do", True), ("ok", True),
        ("nahi", False), ("नहीं", False), ("rehne do", False), ("na bhai", False),
        ("Neeraj ko call karo", None), ("karo Chrome band abhi", None),
        ("haan aur phir Chrome kholo aur youtube pe gaana chalao", None),
    ],
)
def test_yes_no_answers(text, answer):
    from app.services.contact_learner import parse_yes_no

    assert parse_yes_no(text) is answer


def test_question_names_the_person_and_the_number():
    from app.services.contact_learner import question_for

    q = question_for(find_people("Rahul ka number 98765 43210 hai"))
    assert "Rahul" in q and "9876543210" in q and "save" in q


def test_open_question_is_answered_once(monkeypatch):
    import asyncio
    import time

    from app.services import contact_learner as cl

    saved, sent = [], []

    async def fake_save(user_id, people):
        saved.append([p.name for p in people])
        return [p.name for p in people], []

    class FakeSockets:
        async def send_to_user(self, user_id, message, *, channel="nexus"):
            sent.append(message)

    import app.communication.websocket_manager as ws

    monkeypatch.setattr(cl, "save_people", fake_save)
    monkeypatch.setattr(ws, "websocket_manager", FakeSockets())
    cl._pending["77"] = (find_people("Neeraj ko hello bhejo"), time.time())

    assert asyncio.run(cl.answer_contact_question("77", "Notepad kholo")) is None  # not an answer: stays open
    assert "Neeraj" in asyncio.run(cl.answer_contact_question("77", "haan"))
    assert saved == [["Neeraj"]] and sent[-1]["type"] == "nexus.contact.answered"
    assert asyncio.run(cl.answer_contact_question("77", "haan")) is None  # already answered


def test_an_old_question_expires():
    import asyncio
    import time

    from app.services import contact_learner as cl

    cl._pending["78"] = (find_people("Neeraj ko hello bhejo"), time.time() - cl.QUESTION_TTL_SECONDS - 1)
    assert asyncio.run(cl.answer_contact_question("78", "haan")) is None
