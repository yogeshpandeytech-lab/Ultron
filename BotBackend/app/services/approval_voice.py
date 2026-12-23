"""Ask for an approval aloud, so the owner can answer by voice or with the Approve button.

When a task waits for the owner's approval ("nexus.task.waiting_confirmation"), the app shows the
Approve box. Here ULTRON also says what it wants to do; the event gets `listen: True`, so the app opens
the mic once the question has been spoken. "haan approve karo" / "nahi" is then read by the app
(lib/voiceApproval.ts) like a click on Approve / Decline.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

MAX_WHAT_CHARS = 80


def question_for(event: dict[str, Any]) -> str:
    """"Manzoori chahiye: WhatsApp par message bhejna. Approve karun? Haan ya nahi boliye." """
    what = str(event.get("title") or "").strip() or str(event.get("action") or "yeh kaam").replace(".", " ")
    return f"Manzoori chahiye: {what[:MAX_WHAT_CHARS]}. Approve karun? Haan ya nahi boliye."


def prepare(event: Any) -> str | None:
    """Mark an approval event for listening. Returns the question to speak, or None for other events."""
    if not isinstance(event, dict) or event.get("type") != "nexus.task.waiting_confirmation":
        return None
    question = question_for(event)
    event["spoken_question"] = question
    event["listen"] = True
    return question


async def speak(user_id: str, question: str | None) -> None:
    """Send the spoken question to the app as audio (after the event itself). Never raises."""
    if not question:
        return
    try:
        from app.api.v1.nexus import _tts_provider
        from app.communication.websocket_manager import websocket_manager

        audio = await _tts_provider.generate_speech(question, language="hi")
        await websocket_manager.send_bytes_to_user(str(user_id), audio, channel="nexus")
    except Exception as exc:
        logger.debug("Could not speak the approval question: %s", type(exc).__name__)
