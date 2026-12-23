"""Messages ULTRON sends to other people say who sent them.

The owner asked (22 Dec) that every message or mail ULTRON sends tells the person that it comes from ULTRON,
the owner's assistant, on the owner's behalf. The owner's name is the setting OWNER_FULL_NAME
(Settings > Environment). Used by: email.send, connector.gmail.send/draft, reply drafts, and the rule the
task loop gets for typing messages in chat apps.
"""

from __future__ import annotations

from app.config import settings


def owner_name() -> str:
    return (getattr(settings, "OWNER_FULL_NAME", "") or "").strip() or "the owner"


def _assistant() -> str:
    return (getattr(settings, "ASSISTANT_NAME", "") or "").strip() or "ULTRON"


def signature() -> str:
    """"— ULTRON (Yogesh Pandey ka assistant). Yeh message Yogesh Pandey ki taraf se bheja gaya hai." """
    name = owner_name()
    return f"— {_assistant()} ({name} ka assistant). Yeh message {name} ki taraf se bheja gaya hai."


def is_signed(text: str) -> bool:
    low = (text or "").lower()
    return _assistant().lower() in low and owner_name().lower() in low


def sign(text: str) -> str:
    """Add the signature once, at the end."""
    body = (text or "").rstrip()
    return body if is_signed(body) else f"{body}\n\n{signature()}" if body else signature()


def sign_one_line(text: str) -> str:
    """For chat apps: a line break there can press Enter and send half a message, so stay on one line."""
    body = " ".join((text or "").split())
    return body if is_signed(body) else f"{body} {signature()}".strip()


def looks_like_message(text: str) -> bool:
    """Typing in a chat app is either a search (a name: short) or the message itself."""
    return len((text or "").split()) >= 4 or len(text or "") >= 30


def rule_for_prompt() -> str:
    """The line the task loop and reply drafts get, so typed chat messages carry it too."""
    return (
        f"- Messages to other people carry the line \"{signature()}\". ULTRON adds it by itself when the message is "
        "typed or mailed: write only the message, in the user's words, and never your own version of that line."
    )
