"""When ULTRON is stuck and the owner adds guidance, the task continues with the guidance, not instead of it."""
from app.nexus.application.orchestrator import _keep_goal


def test_guidance_is_added_to_the_task():
    q = _keep_goal("Teams mein Rahul ko report bhejo", "Rahul Sharma wala, IT team ka")
    assert q.startswith("Teams mein Rahul ko report bhejo") and "Rahul Sharma wala, IT team ka" in q


def test_no_guidance_keeps_the_task():
    assert _keep_goal("notepad kholo", "") == "notepad kholo"


def test_guidance_that_already_holds_the_task_is_used_as_is():
    assert _keep_goal("notepad kholo", "notepad kholo aur hello likho") == "notepad kholo aur hello likho"


def test_a_refusal_or_a_lost_address_is_not_used_as_the_translation():
    from app.nexus.application.orchestrator import _translation_is_usable

    asked = "https://example.com ki pehli line batao"
    assert not _translation_is_usable(asked, "I'm sorry, but I can't help with that.")
    assert not _translation_is_usable(asked, "tell the first line of the page")
    assert _translation_is_usable(asked, "tell the first line of https://example.com")
