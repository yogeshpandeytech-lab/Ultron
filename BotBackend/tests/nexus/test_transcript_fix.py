import pytest

from app.nexus.application.transcript_fix import fix_transcript


def _model(reply):
    async def generate(_system, _text):
        if isinstance(reply, Exception):
            raise reply
        return reply

    return generate


@pytest.mark.asyncio
async def test_uses_the_correction():
    assert await fix_transcript("नोडपेड खूलो", _model('"नोटपैड खोलो"')) == "नोटपैड खोलो"


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", [RuntimeError("down"), "", "Sure! " * 60])
async def test_keeps_the_original_when_the_model_fails_or_rambles(reply):
    assert await fix_transcript("notepad kholo", _model(reply)) == "notepad kholo"


def test_screen_actions_and_invented_lines():
    from app.nexus.application.fast_router import is_invented_transcript, is_screen_action

    assert is_screen_action("is channel ko subscribe karo")
    assert is_screen_action("click the blue button")
    assert not is_screen_action("I like this song")
    assert is_invented_transcript("Subscribe to our YouTube channel for more videos like this.")
    assert is_invented_transcript("Thanks for watching!")
    assert not is_invented_transcript("is channel ko subscribe karo")


def test_order_wording_and_one_odd_word():
    from app.nexus.application.fast_router import is_pc_order
    from app.providers.classifiers.gibberish_detection_api import GibberishDetectionModel

    assert is_pc_order("Chrome ke liye YouTube ka channel kholo aur use samne rakho.")
    assert is_pc_order("is channel ko subscribe karo")
    assert not is_pc_order("notepad kaise kholo?")
    assert not is_pc_order("aaj mausam kaisa hai")
    check = GibberishDetectionModel().predict
    odd = check("Chrome mein YouTube kholo aur brghtskl channel par jao phir use subscribe kar do")
    assert not odd.has_partial_gibberish and not odd.is_gibberish
    assert check("brghtskl kholo").has_partial_gibberish
