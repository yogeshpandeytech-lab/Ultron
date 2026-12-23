"""Short spoken updates while a voice request is still being worked on.

Each update names the step actually running ("Chrome khol raha hoon", "YouTube par 'kesariya' dhoondh
raha hoon"), taken from the command just sent to the desktop. A line is never repeated on a loop: when
the same step is still running, ULTRON says so once and then stays quiet until the step changes.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any, NamedTuple
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

FIRST_AFTER_S = 8.0
EVERY_S = 15.0
MAX_NAME_CHARS = 40


class Line(NamedTuple):
    screen: str  # Hinglish in Latin script, shown in the app
    voice: str  # the same in Devanagari: the voice reads Hindi clearly only in its own script


_last_step: dict[str, tuple[str, dict[str, Any]]] = {}

THINKING = Line("Aapki baat samajh raha hoon, thoda waqt lag raha hai.", "आपकी बात समझ रहा हूँ, थोड़ा वक़्त लग रहा है।")
STILL_ON_IT = Line("Abhi bhi isi par laga hoon.", "अभी भी इसी पर लगा हूँ।")
NEXT_STEP = Line("Agla step kar raha hoon.", "अगला स्टेप कर रहा हूँ।")

# Steps that name their target: (action prefixes, parameter keys to look in, screen template, voice template).
_NAMED = (
    (("app.close", "app.kill"), ("app_name", "app", "name", "process"), "{} band kar raha hoon.", "{} बंद कर रहा हूँ।"),
    (("app.",), ("app_name", "app", "name", "application"), "{} khol raha hoon.", "{} खोल रहा हूँ।"),
    (("recipe.youtube",), ("query", "song", "search", "title"), "YouTube par '{}' dhoondh raha hoon.", "YouTube पर '{}' ढूँढ रहा हूँ।"),
    (("web.search", "browser.search", "web.deep_search"), ("query", "q", "search"), "Internet par '{}' dhoondh raha hoon.", "इंटरनेट पर '{}' ढूँढ रहा हूँ।"),
    (("browser.open", "web.fetch", "web.open"), ("url", "link", "site"), "{} khol raha hoon.", "{} खोल रहा हूँ।"),
    (("ui.click", "input.mouse", "background.click"), ("target", "name", "label", "text", "element"), "'{}' dhoondh kar daba raha hoon.", "'{}' ढूँढ कर दबा रहा हूँ।"),
    (("file.",), ("filename", "name", "path", "file"), "{} file par kaam kar raha hoon.", "{} फ़ाइल पर काम कर रहा हूँ।"),
)

# Steps without a useful name: what kind of work it is.
_KINDS = (
    (("recipe.laptop_watch",), Line("Laptop ki halchal dekh raha hoon.", "लैपटॉप की हलचल देख रहा हूँ।")),
    (("media.",), Line("Gaane ka control dekh raha hoon.", "गाने का कंट्रोल देख रहा हूँ।")),
    (("recipe.notepad",), Line("Notepad mein likh raha hoon.", "नोटपैड में लिख रहा हूँ।")),
    (("screen.", "vision."), Line("Screen padh raha hoon.", "स्क्रीन पढ़ रहा हूँ।")),
    (("ui.type", "input.type", "input.keyboard"), Line("Likh raha hoon.", "लिख रहा हूँ।")),
    (("ui.", "input.", "background."), Line("App ke andar kaam kar raha hoon.", "ऐप के अंदर काम कर रहा हूँ।")),
    (("recipe.youtube", "browser."), Line("Browser mein kaam kar raha hoon.", "ब्राउज़र में काम कर रहा हूँ।")),
    (("web.",), Line("Internet par dhoondh raha hoon.", "इंटरनेट पर ढूँढ रहा हूँ।")),
    (("system.", "code."), Line("Computer par command chala raha hoon.", "कंप्यूटर पर कमांड चला रहा हूँ।")),
    (("email.", "contacts.", "connector."), Line("Judi hui service se kaam kar raha hoon.", "जुड़ी हुई सर्विस से काम कर रहा हूँ।")),
)


def note_step(user_id: str, action: str | None, parameters: dict[str, Any] | None = None) -> None:
    """Remember the step now running for this user, so the next spoken update can name it."""
    if action:
        _last_step[str(user_id)] = (str(action), dict(parameters or {}))


def _name_in(parameters: dict[str, Any], keys: tuple[str, ...], is_web: bool) -> str:
    for key in keys:
        value = parameters.get(key)
        if isinstance(value, str) and value.strip():
            name = value.strip()
            if is_web and "://" in name:
                name = urlparse(name).netloc.removeprefix("www.") or name
            if not is_web and ("\\" in name or "/" in name):
                name = name.replace("\\", "/").rsplit("/", 1)[-1]  # a file path: say only the file name
            return name[:MAX_NAME_CHARS]
    return ""


def phrase_for(action: str | None, parameters: dict[str, Any] | None = None) -> Line:
    if not action:
        return THINKING
    params = parameters or {}
    if action.startswith("mcp__"):
        server = action.split("__")[1] if action.count("__") >= 2 else ""
        if server:
            return Line(f"{server} plugin se kaam kar raha hoon.", f"{server} प्लगिन से काम कर रहा हूँ।")
    for starts, keys, screen, voice in _NAMED:
        if action.startswith(starts):
            name = _name_in(params, keys, is_web=action.startswith(("browser.", "web.")))
            if name:
                return Line(screen.format(name), voice.format(name))
            break
    return next((line for starts, line in _KINDS if action.startswith(starts)), NEXT_STEP)


async def narrate(
    user_id: str,
    speak: Callable[[str, str], Awaitable[None]],
    still_running: Callable[[], bool],
) -> None:
    """Say which step is running: first after a few seconds, then when the step changes. Ends with the request."""
    _last_step.pop(str(user_id), None)
    said: Line | None = None
    said_still_on_it = False
    wait = FIRST_AFTER_S
    while True:
        await asyncio.sleep(wait)
        wait = EVERY_S
        if not still_running():
            return
        action, params = _last_step.get(str(user_id), (None, {}))
        line = phrase_for(action, params)
        if line == said:
            if said_still_on_it:
                continue  # already told the owner it is the same step; no loop of the same sentence
            line, said_still_on_it = STILL_ON_IT, True
        else:
            said, said_still_on_it = line, False
        try:
            await speak(line.screen, line.voice)
        except Exception as exc:  # an update is a courtesy; the work goes on without it
            logger.debug("Spoken update skipped: %s", type(exc).__name__)
