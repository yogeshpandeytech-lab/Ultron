"""Short spoken updates while a voice request is still being worked on."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

logger = logging.getLogger(__name__)

FIRST_AFTER_S = 8.0
EVERY_S = 15.0

_last_step: dict[str, str] = {}

_PHRASES = (
    (("recipe.youtube", "browser."), "Browser mein kaam kar raha hoon."),
    (("recipe.laptop_watch",), "Laptop ki halchal dekh raha hoon."),
    (("media.",), "Gaane ka control dekh raha hoon."),
    (("recipe.notepad",), "Notepad mein likh raha hoon."),
    (("screen.", "vision."), "Screen padh raha hoon."),
    (("ui.click", "input.mouse", "background.click"), "Sahi button dhoondh raha hoon."),
    (("ui.", "input.", "background."), "App ke andar kaam kar raha hoon."),
    (("app.",), "App khol raha hoon."),
    (("web.",), "Internet par dhoondh raha hoon."),
    (("file.",), "File par kaam kar raha hoon."),
    (("system.", "code."), "Computer par command chala raha hoon."),
    (("email.", "contacts.", "connector.", "mcp__"), "Judi hui service se kaam kar raha hoon."),
)


# The voice reads Hindi clearly only in its own script; the screen shows the Latin text above.
_SPOKEN = {
    "Browser mein kaam kar raha hoon.": "ब्राउज़र में काम कर रहा हूँ।",
    "Laptop ki halchal dekh raha hoon.": "लैपटॉप की हलचल देख रहा हूँ।",
    "Gaane ka control dekh raha hoon.": "गाने का कंट्रोल देख रहा हूँ।",
    "Notepad mein likh raha hoon.": "नोटपैड में लिख रहा हूँ।",
    "Screen padh raha hoon.": "स्क्रीन पढ़ रहा हूँ।",
    "Sahi button dhoondh raha hoon.": "सही बटन ढूँढ रहा हूँ।",
    "App ke andar kaam kar raha hoon.": "ऐप के अंदर काम कर रहा हूँ।",
    "App khol raha hoon.": "ऐप खोल रहा हूँ।",
    "Internet par dhoondh raha hoon.": "इंटरनेट पर ढूँढ रहा हूँ।",
    "File par kaam kar raha hoon.": "फ़ाइल पर काम कर रहा हूँ।",
    "Computer par command chala raha hoon.": "कंप्यूटर पर कमांड चला रहा हूँ।",
    "Judi hui service se kaam kar raha hoon.": "जुड़ी हुई सर्विस से काम कर रहा हूँ।",
    "Aapki baat samajh raha hoon, thoda waqt lag raha hai.": "आपकी बात समझ रहा हूँ, थोड़ा वक़्त लग रहा है।",
    "Kaam chal raha hai.": "काम चल रहा है।",
    "Abhi bhi isi par laga hoon.": "अभी भी इसी पर लगा हूँ।",
}


def for_voice(text: str) -> str:
    return _SPOKEN.get(text, text)


def note_step(user_id: str, action: str | None) -> None:
    if action:
        _last_step[str(user_id)] = str(action)


def phrase_for(action: str | None) -> str:
    if not action:
        return "Aapki baat samajh raha hoon, thoda waqt lag raha hai."
    return next((text for starts, text in _PHRASES if action.startswith(starts)), "Kaam chal raha hai.")


async def narrate(user_id: str, speak: Callable[[str], Awaitable[None]], still_running: Callable[[], bool]) -> None:
    """Say what is being done: first after a few seconds, then now and then. Ends with the request."""
    _last_step.pop(str(user_id), None)
    said = ""
    wait = FIRST_AFTER_S
    while True:
        await asyncio.sleep(wait)
        if not still_running():
            return
        text = phrase_for(_last_step.get(str(user_id)))
        if text == said:
            text = "Abhi bhi isi par laga hoon."
        else:
            said = text
        try:
            await speak(text)
        except Exception as exc:  # an update is a courtesy; the work goes on without it
            logger.debug("Spoken update skipped: %s", type(exc).__name__)
        wait = EVERY_S
