"""Offers to save the people the owner talks about as contacts, and saves them after a yes.

Flow (chat, voice, task bar and approvals all go through `live_memory.remember`):
1. `ask_in_background` reads the request without any model (`find_people`):
   - a person the owner wants to reach: "Neeraj ko hello bhejo", "नीरज को मैसेज करो", "send a mail to Priya Sharma"
   - a number or email given for a person: "Neeraj ka number 98765 43210 hai", "Priya ki email priya@x.com"
2. People already saved with the same details are skipped. For the rest ULTRON asks once, aloud and on screen:
   "Kya main Neeraj ko contacts mein save kar doon?" ("nexus.contact.suggest"; the app then opens the mic).
3. The owner's next words answer it, spoken or typed (`answer_contact_question`, called by voice, chat and the
   task bar before anything else), or the Save / Skip buttons (POST /contacts/suggestion).
4. On a yes, `save_people` adds new contacts or fills an empty email/phone. It never overwrites what is saved.
A question not answered within 5 minutes is dropped.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import date
from typing import Any

logger = logging.getLogger(__name__)

_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE_RE = re.compile(r"(?<![\w])\+?\d[\d \-]{8,14}\d(?![\w])")

# Words that come before "ko"/"se" but are not people.
_NOT_NAMES = {
    w.lower()
    for w in """
    mujhe mujh mere meri mera apne apna apni usko isko unko inko sabko kisiko kisi koi sab hum ham tum aap use ise
    unhe inhe isse usse unse inse yeh ye woh wo voh kal aaj abhi phir fir bhi aur ya to me main mai
    notepad chrome edge teams whatsapp gmail outlook claude ultron file files folder app apps window screen task
    email mail message msg boss sir madam team group desktop browser google youtube system pc laptop computer
    document documents report sheet excel word code project page link photo image video call phone number
    him her them everyone someone it this that the all customer client manager hr office ghar
    mein par pe ka ki ke ne na nahi please plz zara jaldi turant
    """.split()
} | {"मुझे", "उसको", "इसको", "उनको", "इनको", "सबको", "किसी", "आप", "तुम", "हम", "मेरे", "अपने"}

_REACH_WORDS = (
    r"bhej|bhejo|bhejna|message|msg|mail|email|call|phone|ring|bol|bolo|bata|batao|reply|whatsapp|text|"
    r"hello|hi|puch|pucho|poochh|milna|milo|meeting|invite|remind|yaad"
)
_HINGLISH_RE = re.compile(rf"\b([A-Za-z]{{2,20}}(?: [A-Z][a-z]{{1,20}})?) (?:ko|se)\b(?=[^.?!]*\b(?:{_REACH_WORDS}))", re.I)
_DEVANAGARI_RE = re.compile(
    r"([\u0900-\u097F]{2,20}) (?:को|से)(?=[^।.?!]*(?:भेज|मैसेज|मेसेज|मेल|कॉल|फोन|फ़ोन|बोल|बता|पूछ|हेलो|हैलो|मिल))"
)
_ENGLISH_RE = re.compile(
    r"\b(?:send|message|email|mail|call|text|tell|ask|remind|ping|reply to|invite|meet with|meeting with)"
    r"(?: (?:a|an|the)(?: \w+){0,2})?(?: to)? ([A-Z][a-z]{1,20}(?: [A-Z][a-z]{1,20})?)\b"
)
_DETAIL_RE = re.compile(
    r"\b([A-Za-z]{2,20}|[\u0900-\u097F]{2,20}) (?:ka|ki|ke|का|की|के|'s) "
    r"(?:mobile |phone |whatsapp |email |mail )?(?:number|no|phone|mobile|email|mail|id|नंबर|ईमेल)\b",
    re.I,
)


@dataclass
class Person:
    name: str
    emails: list[str] = field(default_factory=list)
    phones: list[str] = field(default_factory=list)


def _clean_name(raw: str) -> str:
    name = " ".join(raw.split())
    if re.fullmatch(r"[A-Za-z ]+", name):
        name = " ".join(part.capitalize() for part in name.split())
    return name


def _is_name(raw: str) -> bool:
    words = raw.split()
    return bool(words) and all(w.lower() not in _NOT_NAMES for w in words) and len(raw) >= 2


def find_people(text: str) -> list[Person]:
    """People named in one request, with any email or phone given for them. No model is used."""
    text = " ".join(str(text or "").split())
    if not text:
        return []
    found: dict[str, Person] = {}

    def add(raw: str) -> Person | None:
        words = raw.split()
        while words and words[0].lower() in _NOT_NAMES:  # "mein Neeraj" -> "Neeraj"
            words.pop(0)
        raw = " ".join(words)
        if not _is_name(raw):
            return None
        name = _clean_name(raw)
        return found.setdefault(name.lower(), Person(name))

    for regex in (_HINGLISH_RE, _DEVANAGARI_RE, _ENGLISH_RE):
        for match in regex.finditer(text):
            add(match.group(1))

    emails = _EMAIL_RE.findall(text)
    phones = [re.sub(r"[ \-]", "", p) for p in _PHONE_RE.findall(text)]
    detail_people = [p for p in (add(m.group(1)) for m in _DETAIL_RE.finditer(text)) if p]
    # A number or email belongs to a person only when there is no doubt whose it is.
    owners = detail_people or list(found.values())
    if len({p.name for p in owners}) == 1:
        owners[0].emails.extend(e for e in emails if e not in owners[0].emails)
        owners[0].phones.extend(p for p in phones if p not in owners[0].phones)
    return list(found.values())


QUESTION_TTL_SECONDS = 300
_YES_RE = re.compile(
    r"^(haan|haa|ha|han|hanji|haanji|ji|jee|yes|yeah|yep|ok|okay|theek|thik|sure|save|kar|karo|kardo|please|"
    r"हाँ|हां|हा|जी|ठीक|सेव|करो|कर)(?=\s|$)"  # not \b: Hindi vowel signs are not word characters to \b
)
_NO_RE = re.compile(r"^(nahi|nahin|nai|na|no|nope|mat|skip|rehne|rahne|cancel|chhodo|नहीं|नही|ना|मत|रहने|छोड़ो)(?=\s|$)")

# user id -> (people waiting for a yes/no, when asked)
_pending: dict[str, tuple[list[Person], float]] = {}


def parse_yes_no(text: str) -> bool | None:
    """True = yes, False = no, None = not a short yes/no answer."""
    cleaned = " ".join(re.sub(r"[.,!?।'’\-]+", " ", (text or "").casefold()).split())
    if not cleaned or len(cleaned.split()) > 6:
        return None
    if cleaned.split()[0] in {"kar", "karo", "please", "कर", "करो"} and len(cleaned.split()) > 3:
        return None  # "karo Chrome band" is an order, not a yes
    if _NO_RE.match(cleaned):
        return False
    if _YES_RE.match(cleaned):
        return True
    return None


def question_for(people: list[Person]) -> str:
    names = ", ".join(p.name for p in people)
    details = [d for p in people for d in (p.phones[:1] + p.emails[:1])]
    extra = f" ({', '.join(details)})" if details else ""
    return f"Kya main {names}{extra} ko contacts mein save kar doon? Haan ya na boliye."


async def _new_people(uid: int, people: list[Person]) -> list[Person]:
    """Only people not saved yet, or saved without the email/phone given now."""
    from sqlalchemy import func, select

    from app.db.session import SessionMaker
    from app.db.tables import Contact

    fresh: list[Person] = []
    async with SessionMaker() as db:
        for person in people:
            existing = (
                await db.execute(
                    select(Contact).where(Contact.user_id == uid, func.lower(Contact.name) == person.name.lower())
                )
            ).scalars().first()
            if existing is None or (person.emails and not existing.primary_email) or (
                person.phones and not existing.phone
            ):
                fresh.append(person)
    return fresh


async def save_people(user_id: Any, people: list[Person]) -> tuple[list[str], list[str]]:
    """Save these people as contacts of this user. Returns (added names, updated names). Never raises."""
    try:
        uid = int(str(user_id))
    except ValueError:
        return [], []
    added: list[str] = []
    updated: list[str] = []
    try:
        from sqlalchemy import func, select

        from app.db.session import SessionMaker
        from app.db.tables import Contact

        async with SessionMaker() as db:
            for person in people:
                existing = (
                    await db.execute(
                        select(Contact).where(Contact.user_id == uid, func.lower(Contact.name) == person.name.lower())
                    )
                ).scalars().first()
                if existing is None:
                    db.add(
                        Contact(
                            user_id=uid,
                            name=person.name[:255],
                            relationship=None,
                            primary_email=(person.emails[0][:255] if person.emails else None),
                            phone=(person.phones[0][:50] if person.phones else None),
                            last_contact_date=date.today(),
                        )
                    )
                    added.append(person.name)
                    continue
                if person.emails and not existing.primary_email:
                    existing.primary_email = person.emails[0][:255]
                    updated.append(person.name)
                if person.phones and not existing.phone:
                    existing.phone = person.phones[0][:50]
                    if person.name not in updated:
                        updated.append(person.name)
            await db.commit()
    except Exception as exc:
        logger.warning("Could not save contacts: %s", type(exc).__name__)
        return [], []
    logger.info("Contacts saved after the owner's yes: %d added, %d updated", len(added), len(updated))
    return added, updated


async def _speak_to_app(user_id: str, event: dict[str, Any], spoken: str) -> None:
    """Send the event to the user's app, then the spoken line as audio (the app plays it)."""
    from app.communication.websocket_manager import websocket_manager

    await websocket_manager.send_to_user(user_id, event, channel="nexus")
    try:
        from app.api.v1.nexus import _tts_provider

        audio = await _tts_provider.generate_speech(spoken, language="hi")
        await websocket_manager.send_bytes_to_user(user_id, audio, channel="nexus")
    except Exception as exc:
        logger.debug("Could not speak the contact question: %s", type(exc).__name__)


async def ask_about_contacts(user_id: Any, text: str) -> list[Person]:
    """Ask the owner whether to save the people in `text`. Returns the people asked about. Never raises."""
    people = find_people(text)
    if not people:
        return []
    try:
        uid = int(str(user_id))
        fresh = await _new_people(uid, people)
    except Exception as exc:
        logger.debug("Contact check skipped: %s", type(exc).__name__)
        return []
    if not fresh:
        return []
    key = str(user_id)
    # Wait for the task the words belong to, so the question does not talk over its answer.
    try:
        from app.api.v1.nexus import _orchestrator

        for _ in range(300):
            if not _orchestrator.is_working(key):
                break
            await asyncio.sleep(1)
    except Exception:
        pass
    _pending[key] = (fresh, time.time())
    question = question_for(fresh)
    logger.info("Asked the owner about %d new contact(s)", len(fresh))
    await _speak_to_app(
        key,
        {
            "type": "nexus.contact.suggest",
            "question": question,
            "people": [{"name": p.name, "email": (p.emails or [None])[0], "phone": (p.phones or [None])[0]} for p in fresh],
            "listen": True,
        },
        question,
    )
    return fresh


def has_open_question(user_id: Any) -> bool:
    entry = _pending.get(str(user_id))
    if entry and time.time() - entry[1] > QUESTION_TTL_SECONDS:
        _pending.pop(str(user_id), None)
        return False
    return entry is not None


async def answer_contact_question(user_id: Any, text: str | bool) -> str | None:
    """If ULTRON is waiting for a yes/no about contacts and `text` is one, act on it and return the reply.

    `text` may be the owner's words or True/False from the Save / Skip buttons. Anything else returns None,
    so the caller handles the words as usual (and the question stays open until it expires).
    """
    key = str(user_id)
    if not has_open_question(key):
        return None
    decision = text if isinstance(text, bool) else parse_yes_no(text)
    if decision is None:
        return None
    people, _ = _pending.pop(key)
    names = ", ".join(p.name for p in people)
    if not decision:
        reply = f"Theek hai, {names} ko save nahi kiya."
    else:
        added, updated = await save_people(key, people)
        if added or updated:
            reply = f"{names} ko contacts mein save kar diya."
        else:
            reply = "Contact save nahi ho paaya, database se jawab nahi mila."
    from app.communication.websocket_manager import websocket_manager

    await websocket_manager.send_to_user(
        key, {"type": "nexus.contact.answered", "saved": bool(decision), "text": reply}, channel="nexus"
    )
    return reply


_running: set[asyncio.Task] = set()


def ask_in_background(user_id: Any, text: str) -> None:
    """Start ask_about_contacts without waiting for it (the request must not wait for the database)."""
    if not find_people(text):
        return
    try:
        task = asyncio.get_running_loop().create_task(ask_about_contacts(user_id, text))
    except RuntimeError:
        return
    _running.add(task)
    task.add_done_callback(_running.discard)
