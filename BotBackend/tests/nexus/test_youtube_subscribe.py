import pytest

from app.nexus.application.fast_router import FastIntentRouter, match_subscribe
from app.nexus.infrastructure.youtube_subscribe import choose


@pytest.mark.parametrize("text,expected", [
    ("is channel ko subscribe karo", {}),
    ("Is YouTube channel ko subscribe kar do.", {}),
    ("subscribe karo", {}),
    ("subscribe", {}),
    ("subscribe to this channel", {}),
    ("इस चैनल को सब्सक्राइब करो", {}),
    ("Gropa channel ko subscribe karo.", {"channel": "Gropa"}),
    ("Subscribe to the Gropa channel.", {"channel": "Gropa"}),
    ("is channel ko subscribe karo aur like karo", None),
    ("is channel ko subscribe mat karo", None),
    ("unsubscribe karo", None),
    ("subscribe kaise karte hain", None),
])
def test_subscribe_wording(text, expected):
    assert match_subscribe(text) == expected


def test_router_uses_the_direct_command():
    steps = FastIntentRouter().match_plan("is channel ko subscribe karo")
    assert [s.action for s in steps] == ["recipe.youtube_subscribe"]


def test_which_button():
    own, other = "Subscribe to gropa.", "Subscribe to Zee Music."
    title = "(7) gropa - YouTube - Google Chrome"
    assert choose([own], title) == ("press", own)
    assert choose([own, other], title) == ("press", own)
    assert choose([own], title, "Gropaa") == ("press", own)
    assert choose([own], title, "Zee Music")[0] == "ask"
    assert choose([other, "Subscribe to X1."], title)[0] == "ask"
    # Already subscribed: a recommended channel's button must not be pressed instead.
    assert choose(["Current setting is personalised. Tap to change your notification setting for gropa", other], title) == ("already", "")
    assert choose(["Back"], title) == ("wait", "")
