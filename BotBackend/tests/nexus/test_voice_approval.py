import pytest

from app.nexus.application.voice_approval import parse_decision


@pytest.mark.parametrize("text", [
    "Approve.", "haan approve kar do", "Haan, approve kar do!", "ok confirm", "Ultron approve it",
    "हाँ अप्रूव कर दो", "approved please",
])
def test_clear_approval(text):
    assert parse_decision(text) is True


@pytest.mark.parametrize("text", [
    "cancel", "Nahi.", "no", "approve mat karo", "don't approve", "rehne do", "कैंसल कर दो",
])
def test_clear_refusal(text):
    assert parse_decision(text) is False


@pytest.mark.parametrize("text", [
    "haan", "ok", "theek hai", "", "approve the leave request in teams",
    "mujhe nahi pata approve karna hai ya nahi", "open notepad", "I approve of this song",
])
def test_anything_else_is_not_an_answer(text):
    assert parse_decision(text) is None
