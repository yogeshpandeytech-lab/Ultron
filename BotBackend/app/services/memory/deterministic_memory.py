"""
Deterministic Contact & Birthday Memory Service.

Rules:
- Executed strictly LOCALLY before any LLM calls (cloud LLMs never see contact data).
- Handles Hinglish & English remember, ask, forget, and confirmation intents.
- Fuzzy matches contact names; detects ambiguity and asks for clarification.
- Validates dates (including relative dates and numerical ambiguity).
- Confirm-before-write: shows confirm card with exact changes before modifying the database.
- Locked vault handling: asks user to unlock instead of crashing.
- Uses persona line banks and templates respecting language, roast level, and nickname.
- Proactive daily birthday nudges in chat (once per person per day, enabled by default).
- Zero-PII logging: no names or dates in logs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
import difflib
import json
import logging
import re
from typing import Any, Optional

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.vault import MemoryVault
from app.db.tables import Contact, ContactDate, MemoryAuditLog, OwnerPersona
from app.persona.template_banks import get_template_line
from app.schemas.chat import TurnResponse
from app.services.memory.date_parser import format_date_display, parse_date_string

logger = logging.getLogger(__name__)


# ============================================================================
# Intent Definitions
# ============================================================================

INTENT_FORGET = "forget"
INTENT_ASK = "ask"
INTENT_REMEMBER = "remember"
INTENT_CONFIRM = "confirm"
INTENT_CANCEL = "cancel"


@dataclass
class MemoryAction:
    intent: str  # remember, ask, forget, confirm, cancel
    name: Optional[str] = None
    event_type: str = "birthday"  # birthday, anniversary, custom
    raw_date: Optional[str] = None
    parsed_date: Optional[date] = None
    is_ambiguous_date: bool = False
    ambiguity_options: list[str] = field(default_factory=list)
    query_scope: Optional[str] = None  # today, tomorrow, upcoming, person


# ============================================================================
# Intent Classifier & Extractor (Deterministic - Zero LLM)
# ============================================================================

class DeterministicMemoryClassifier:
    """Parses Hinglish and English queries for contact/birthday actions."""

    # Confirmation & Cancellation Patterns
    CONFIRM_RE = re.compile(
        r"^(haan|ha|yes|y|theek\s+hai|thik\s+hai|kar\s+do|save\s+kar\s+do|confirm|proceed|ok|okay|sure|kardo|ha\s+bhai|haanji)$",
        re.I,
    )
    CANCEL_RE = re.compile(
        r"^(nahi|na|no|n|cancel|abort|ruk\s+ja|mat\s+karo|rehnde|rehne\s+do|don'?t|stop)$",
        re.I,
    )

    # Forget Patterns
    FORGET_KEYWORDS = [
        "bhool ja", "bhool jao", "bhula do", "bhoolna hai", "forget",
        "delete", "remove", "hata do", "hatao", "erase"
    ]

    # Ask Patterns
    ASK_KEYWORDS = [
        "kab hai", "kab aata hai", "when is", "kiska birthday", "kiska bday",
        "who has a birthday", "whose birthday", "any birthdays", "any birthday",
        "aaj kiska", "kal kiska", "upcoming birthdays", "list birthdays"
    ]

    # Remember Patterns
    _OCCASION_RE = re.compile(r"birthday|anniversary|saalgirah|janamdin|janmdin|bday")
    _FILE_TASK_RE = re.compile(r"\bfile\b|\bfolder\b|\.txt\b|\.docx?\b|\.pdf\b|notepad|documents|desktop par|desktop pe")

    REMEMBER_KEYWORDS = [
        "yaad rakh", "yaad rakhna", "yaad rakho", "remember", "save",
        "save kar", "save karo", "save kar lo", "save kar do", "store",
        "note kar", "note karo", "note:", "note ", "record", "add kar", "add karo", "set birthday", "register"
    ]

    @classmethod
    def classify_and_extract(cls, query: str) -> Optional[MemoryAction]:
        clean = query.strip()
        lower = clean.lower()

        # 1. Direct Confirm / Cancel
        if cls.CONFIRM_RE.match(lower):
            return MemoryAction(intent=INTENT_CONFIRM)
        if cls.CANCEL_RE.match(lower):
            return MemoryAction(intent=INTENT_CANCEL)

        # 2. Forget Intent
        is_forget = any(kw in lower for kw in cls.FORGET_KEYWORDS)
        if is_forget:
            name, event_type = cls._extract_name_and_event(clean, is_forget=True)
            if name:
                return MemoryAction(intent=INTENT_FORGET, name=name, event_type=event_type)

        # 3. Ask Intent
        is_ask = any(kw in lower for kw in cls.ASK_KEYWORDS)
        if is_ask:
            # Check scope: today, tomorrow, upcoming
            if any(w in lower for w in ["aaj", "today"]):
                return MemoryAction(intent=INTENT_ASK, query_scope="today")
            if any(w in lower for w in ["kal", "tomorrow"]):
                return MemoryAction(intent=INTENT_ASK, query_scope="tomorrow")
            if any(w in lower for w in ["upcoming", "aane wale", "agle"]):
                return MemoryAction(intent=INTENT_ASK, query_scope="upcoming")

            name, event_type = cls._extract_name_and_event(clean)
            if name:
                return MemoryAction(intent=INTENT_ASK, name=name, event_type=event_type, query_scope="person")
            # Default general birthday query
            return MemoryAction(intent=INTENT_ASK, query_scope="today")

        # 4. Remember Intent
        is_remember = any(kw in lower for kw in cls.REMEMBER_KEYWORDS)
        if is_remember or ("birthday" in lower and any(w in lower for w in ["hai", "is", "ko", "on"])):
            name, event_type = cls._extract_name_and_event(clean)
            date_res = parse_date_string(clean)
            # "save"/"note"/"store" also appear in desktop tasks ("...file mein save karo"). Only a birthday or
            # anniversary, or a date, makes it a contact memory; file and app words never do.
            about_an_occasion = bool(cls._OCCASION_RE.search(lower)) or date_res is not None
            about_files = bool(cls._FILE_TASK_RE.search(lower))
            if not about_an_occasion or about_files:
                return None

            if name:
                if date_res:
                    return MemoryAction(
                        intent=INTENT_REMEMBER,
                        name=name,
                        event_type=event_type,
                        raw_date=date_res.raw_match,
                        parsed_date=date_res.date_value,
                        is_ambiguous_date=date_res.is_ambiguous,
                        ambiguity_options=date_res.ambiguity_options,
                    )
                else:
                    # Incomplete: contact identified, but date is missing
                    return MemoryAction(
                        intent=INTENT_REMEMBER,
                        name=name,
                        event_type=event_type,
                        is_ambiguous_date=True,
                    )

        return None

    @classmethod
    def _extract_name_and_event(cls, text: str, is_forget: bool = False) -> tuple[Optional[str], str]:
        event_type = "anniversary" if "anniversary" in text.lower() or "saalgirah" in text.lower() else "birthday"
        clean_input = re.sub(r"^note\s*:\s*", "", text, flags=re.I).strip()

        # Regex patterns to isolate the subject name
        patterns = [
            # Hinglish: "Mom ka birthday", "Rahul ki anniversary", "Priya ko bhool ja"
            r"([A-Za-z0-9_\s]+?)\s+(?:ka|ki|ke|ko)\s+(?:birthday|bday|anniversary|saalgirah|contact)?",
            # English: "Mom's birthday", "Rahul's anniversary"
            r"(?:remember|save|store|record|register|set|when is|forget|delete|note)\s+([A-Za-z0-9_\s]+?)(?:'s|’s)?\s+(?:birthday|bday|anniversary|contact)?",
            # Trailing target: "forget Rahul", "delete Mom"
            r"(?:forget|delete|remove)\s+([A-Za-z0-9_\s]+)",
        ]

        # Stop words to trim from candidate name
        stop_words = {
            "remember", "save", "store", "record", "register", "set", "forget", "delete", "remove", "note",
            "that", "this", "yeh", "ki", "ka", "ke", "ko", "hai", "is", "on", "as",
            "ko aata hai", "kab", "birthday", "bday", "anniversary", "yaad", "rakh",
            "rakhna", "rakho", "bhool", "ja", "jao", "kal", "aaj", "parso", "from",
            "contacts", "the", "please", "jarvis", "can you", "tell me"
        }

        for pat in patterns:
            match = re.search(pat, clean_input, re.I)
            if match:
                raw_name = match.group(1).strip()
                words = [w for w in raw_name.split() if w.lower() not in stop_words]
                if words:
                    candidate = " ".join(words).strip()
                    # Filter out purely numeric or invalid words
                    if candidate and not candidate.isdigit() and len(candidate) >= 2:
                        return candidate.title(), event_type

        # Fallback: scan for capitalized single names
        words = clean_input.split()
        for w in words:
            clean_w = re.sub(r"[^\w]", "", w)
            if clean_w.istitle() and clean_w.lower() not in stop_words and len(clean_w) >= 2:
                return clean_w, event_type

        return None, event_type


# ============================================================================
# Deterministic Contact Memory Service
# ============================================================================

class DeterministicContactMemoryService:
    """Manages chat-based contacts & birthday memory without calling cloud LLMs."""

    def __init__(self, redis_client=None):
        self._redis = redis_client

    async def _get_redis(self):
        if self._redis is not None:
            return self._redis
        try:
            from app.core.redis_client import get_redis
            self._redis = get_redis()
            return self._redis
        except Exception as exc:
            logger.warning("Redis client unavailable in memory service: %s", exc)
            return None

    async def _get_persona_details(self, session: AsyncSession, user_id: int) -> tuple[str, int, str]:
        """Returns (lang, roast_level, nickname). Defaults to ('hinglish', 1, 'Boss')."""
        try:
            result = await session.execute(
                select(OwnerPersona).where(OwnerPersona.owner_id == user_id)
            )
            p = result.scalar_one_or_none()
            if p:
                return p.primary_language, p.roast_level, p.owner_nickname
        except Exception:
            pass
        return "hinglish", 1, "Boss"

    # ------------------------------------------------------------------------
    # Public Entry Point
    # ------------------------------------------------------------------------

    async def process_chat_message(
        self,
        user_id: str,
        query: str,
        db: AsyncSession,
        memory_key: str,
    ) -> Optional[TurnResponse]:
        """
        Intercepts message before any LLM calls.
        Returns TurnResponse if handled deterministically, else None.
        """
        uid = int(user_id) if str(user_id).isdigit() else 1
        lang, roast, nick = await self._get_persona_details(db, uid)
        r = await self._get_redis()

        # 1. Check for Pending Confirmation
        pending_key = f"memory:pending:{uid}"
        pending_data = None
        if r is not None:
            try:
                raw_pending = await r.get(pending_key)
                if raw_pending:
                    pending_data = json.loads(raw_pending)
            except Exception as exc:
                logger.warning("Failed to check pending confirmation: %s", exc)

        action = DeterministicMemoryClassifier.classify_and_extract(query)

        # Handle pending confirmation response
        if pending_data:
            if action and action.intent == INTENT_CONFIRM:
                await r.delete(pending_key)
                return await self._execute_confirmed_action(db, uid, pending_data, lang, roast, nick)
            elif action and action.intent == INTENT_CANCEL:
                await r.delete(pending_key)
                cancel_line = get_template_line("declined_cancelled", language=lang, roast_level=roast, nickname=nick)
                return TurnResponse(
                    query=query,
                    answer=f"{cancel_line}\n\nOperation cancelled. No changes were made.",
                )
            else:
                # If neither confirm nor cancel, clear stale pending action
                await r.delete(pending_key)

        # If not a recognized memory action, pass through to LLM pipeline
        if not action:
            return None

        # 2. Check Vault Status for State Modifications
        if action.intent in (INTENT_REMEMBER, INTENT_FORGET):
            vault = MemoryVault.get_instance()
            if not vault.is_unlocked():
                if lang == "hinglish":
                    msg = (
                        f"Vault abhi locked hai {nick}. Personal memory update karne ke liye "
                        "pehle master password se vault unlock karein."
                    )
                else:
                    msg = (
                        f"The memory vault is currently locked {nick}. Please unlock the vault "
                        "with your master password before modifying personal contacts."
                    )
                return TurnResponse(
                    query=query,
                    answer=msg,
                )

        # 3. Route Action
        if action.intent == INTENT_REMEMBER:
            return await self._handle_remember(db, uid, action, r, pending_key, lang, roast, nick, query)
        elif action.intent == INTENT_ASK:
            return await self._handle_ask(db, uid, action, lang, roast, nick, query)
        elif action.intent == INTENT_FORGET:
            return await self._handle_forget(db, uid, action, r, pending_key, lang, roast, nick, query)

        return None

    # ------------------------------------------------------------------------
    # Remember Handler (Confirm-Before-Write)
    # ------------------------------------------------------------------------

    async def _handle_remember(
        self,
        db: AsyncSession,
        user_id: int,
        action: MemoryAction,
        redis,
        pending_key: str,
        lang: str,
        roast: int,
        nick: str,
        query: str,
    ) -> TurnResponse:
        # Check missing date
        if not action.parsed_date and not action.is_ambiguous_date:
            if lang == "hinglish":
                msg = f"{action.name} ka {action.event_type} kis date ko aata hai {nick}?"
            else:
                msg = f"On which date is {action.name}'s {action.event_type} {nick}?"
            return TurnResponse(query=query, answer=msg)

        # Check ambiguous date (e.g. 3/4)
        if action.is_ambiguous_date and action.ambiguity_options:
            opts = " ya ".join(action.ambiguity_options) if lang == "hinglish" else " or ".join(action.ambiguity_options)
            if lang == "hinglish":
                msg = f"Date thodi ambiguous lag rahi hai {nick}. Kya aapka matlab {opts} hai?"
            else:
                msg = f"The date is ambiguous {nick}. Did you mean {opts}?"
            return TurnResponse(query=query, answer=msg)

        # Disambiguate contact name
        matched_contacts = await self._find_matching_contacts(db, user_id, action.name or "")
        if len(matched_contacts) > 1:
            names_str = ", ".join(f"'{c.name}'" for c in matched_contacts)
            if lang == "hinglish":
                msg = f"Mujhe '{action.name}' naam ke {len(matched_contacts)} contacts mile: {names_str}. Aap kiske baare mein keh rahe hain?"
            else:
                msg = f"I found {len(matched_contacts)} matching contacts: {names_str}. Which one do you mean?"
            return TurnResponse(query=query, answer=msg)

        target_contact = matched_contacts[0] if matched_contacts else None
        target_name = target_contact.name if target_contact else (action.name or "Contact")
        formatted_date = format_date_display(action.parsed_date) if action.parsed_date else ""

        # Prepare Pending Action Payload
        pending_payload = {
            "type": "remember",
            "name": target_name,
            "contact_id": target_contact.id if target_contact else None,
            "event_type": action.event_type,
            "date_value": action.parsed_date.isoformat() if action.parsed_date else None,
            "display_date": formatted_date,
        }

        if redis is not None:
            await redis.set(pending_key, json.dumps(pending_payload), ex=300)

        # Generate Confirm Card (Fact string verbatim)
        confirm_intro = get_template_line("serious_confirm", language=lang, roast_level=roast, nickname=nick)
        action_desc = "Update existing date" if target_contact else "Add new contact & date"
        card = (
            f"{confirm_intro}\n\n"
            f"📋 **Confirm Memory Entry**\n"
            f"- **Contact**: {target_name}\n"
            f"- **Event**: {action.event_type.capitalize()}\n"
            f"- **Date**: {formatted_date}\n"
            f"- **Action**: {action_desc}\n\n"
            f"Type **yes** / **haan** to save, or **cancel** / **nahi** to abort."
        )
        return TurnResponse(
            query=query,
            answer=card,
            media={"confirm_card": pending_payload},
        )

    # ------------------------------------------------------------------------
    # Forget Handler (Confirm-First)
    # ------------------------------------------------------------------------

    async def _handle_forget(
        self,
        db: AsyncSession,
        user_id: int,
        action: MemoryAction,
        redis,
        pending_key: str,
        lang: str,
        roast: int,
        nick: str,
        query: str,
    ) -> TurnResponse:
        matched_contacts = await self._find_matching_contacts(db, user_id, action.name or "")
        if not matched_contacts:
            if lang == "hinglish":
                msg = f"Mujhe contacts mein '{action.name}' nahi mila {nick}."
            else:
                msg = f"I couldn't find '{action.name}' in your contacts {nick}."
            return TurnResponse(query=query, answer=msg)

        if len(matched_contacts) > 1:
            names_str = ", ".join(f"'{c.name}'" for c in matched_contacts)
            if lang == "hinglish":
                msg = f"Mujhe '{action.name}' ke {len(matched_contacts)} contacts mile: {names_str}. Kise delete karna hai?"
            else:
                msg = f"I found {len(matched_contacts)} contacts matching '{action.name}': {names_str}. Which one should be removed?"
            return TurnResponse(query=query, answer=msg)

        contact = matched_contacts[0]

        pending_payload = {
            "type": "forget",
            "name": contact.name,
            "contact_id": contact.id,
            "event_type": action.event_type,
        }

        if redis is not None:
            await redis.set(pending_key, json.dumps(pending_payload), ex=300)

        confirm_intro = get_template_line("serious_confirm", language=lang, roast_level=roast, nickname=nick)
        card = (
            f"{confirm_intro}\n\n"
            f"⚠️ **Confirm Deletion**\n"
            f"- **Contact**: {contact.name}\n"
            f"- **Action**: Permanently delete contact and all associated dates\n\n"
            f"Type **yes** / **haan** to proceed, or **cancel** / **nahi** to abort."
        )
        return TurnResponse(
            query=query,
            answer=card,
            media={"confirm_card": pending_payload},
        )

    # ------------------------------------------------------------------------
    # Confirmed Write / Delete Execution
    # ------------------------------------------------------------------------

    async def _execute_confirmed_action(
        self,
        db: AsyncSession,
        user_id: int,
        data: dict[str, Any],
        lang: str,
        roast: int,
        nick: str,
    ) -> TurnResponse:
        action_type = data.get("type")
        success_line = get_template_line("success", language=lang, roast_level=roast, nickname=nick)

        if action_type == "remember":
            name = data["name"]
            c_id = data.get("contact_id")
            event_type = data["event_type"]
            dt_val = date.fromisoformat(data["date_value"])
            display_dt = data["display_date"]

            if c_id:
                contact = (await db.execute(select(Contact).where(Contact.id == c_id))).scalar_one_or_none()
            else:
                contact = Contact(user_id=user_id, name=name)
                db.add(contact)
                await db.flush()

            # Check if this date type already exists for contact
            dt_res = await db.execute(
                select(ContactDate).where(
                    ContactDate.contact_id == contact.id,
                    ContactDate.date_type == event_type,
                )
            )
            existing_date = dt_res.scalar_one_or_none()
            if existing_date:
                existing_date.date_value = dt_val
            else:
                db.add(ContactDate(contact_id=contact.id, date_type=event_type, date_value=dt_val))

            await db.execute(
                MemoryAuditLog.__table__.insert().values(
                    action="WRITE",
                    entity="contact_date",
                    entity_id=str(contact.id),
                    timestamp=datetime.now(timezone.utc),
                )
            )
            await db.commit()

            logger.info("Deterministic memory saved contact_id=%d event_type=%s", contact.id, event_type)

            fact_str = f"{name} ka {event_type} {display_dt} save ho gaya hai." if lang == "hinglish" else f"{name}'s {event_type} on {display_dt} has been saved."
            return TurnResponse(answer=f"{success_line}\n\n{fact_str}")

        elif action_type == "forget":
            contact_id = data["contact_id"]
            name = data["name"]

            # Cascade delete contact & dates
            await db.execute(delete(ContactDate).where(ContactDate.contact_id == contact_id))
            await db.execute(delete(Contact).where(Contact.id == contact_id))
            await db.execute(
                MemoryAuditLog.__table__.insert().values(
                    action="DELETE",
                    entity="contact",
                    entity_id=str(contact_id),
                    timestamp=datetime.now(timezone.utc),
                )
            )
            await db.commit()

            logger.info("Deterministic memory forgot contact_id=%d", contact_id)

            fact_str = f"{name} ko memory se delete kar diya gaya hai." if lang == "hinglish" else f"{name} has been removed from memory."
            return TurnResponse(answer=f"{success_line}\n\n{fact_str}")

        return TurnResponse(answer="Action completed.")

    # ------------------------------------------------------------------------
    # Ask Handler (Zero LLM, Instant SQL Lookup)
    # ------------------------------------------------------------------------

    async def _handle_ask(
        self,
        db: AsyncSession,
        user_id: int,
        action: MemoryAction,
        lang: str,
        roast: int,
        nick: str,
        query: str,
    ) -> TurnResponse:
        today = date.today()

        # 1. Ask Today: "aaj kiska birthday hai"
        if action.query_scope == "today":
            stmt = (
                select(Contact.name, ContactDate.date_type)
                .join(ContactDate, Contact.id == ContactDate.contact_id)
                .where(Contact.user_id == user_id)
                .where(ContactDate.date_type == "birthday")
            )
            res = await db.execute(stmt)
            rows = res.all()
            todays_people = [name for name, _ in rows if any(
                cd.date_value.month == today.month and cd.date_value.day == today.day
                for cd in (await db.execute(select(ContactDate).where(ContactDate.contact_id == Contact.id))).scalars().all()
                if cd.contact.name == name
            )] if not rows else []

            # Exact SQL date comparison for today
            stmt2 = (
                select(Contact.name)
                .join(ContactDate, Contact.id == ContactDate.contact_id)
                .where(Contact.user_id == user_id)
                .where(ContactDate.date_type == "birthday")
            )
            res2 = await db.execute(stmt2)
            all_c = res2.scalars().all()

            matches = []
            stmt_all = (
                select(Contact.name, ContactDate.date_value)
                .join(ContactDate, Contact.id == ContactDate.contact_id)
                .where(Contact.user_id == user_id)
                .where(ContactDate.date_type == "birthday")
            )
            for c_name, c_dt in (await db.execute(stmt_all)).all():
                if c_dt.month == today.month and c_dt.day == today.day:
                    matches.append(c_name)

            if matches:
                names = ", ".join(matches)
                if lang == "hinglish":
                    msg = f"🎉 Aaj {names} ka birthday hai! Wish karna mat bhoolna {nick}."
                else:
                    msg = f"🎉 Today is {names}'s birthday! Don't forget to wish them {nick}."
            else:
                if lang == "hinglish":
                    msg = f"Aaj kisi ka birthday nahi hai {nick}."
                else:
                    msg = f"No birthdays today {nick}."
            return TurnResponse(query=query, answer=msg)

        # 2. Ask Tomorrow: "kal kiska birthday hai"
        if action.query_scope == "tomorrow":
            tomorrow = today + timedelta(days=1)
            stmt_all = (
                select(Contact.name, ContactDate.date_value)
                .join(ContactDate, Contact.id == ContactDate.contact_id)
                .where(Contact.user_id == user_id)
                .where(ContactDate.date_type == "birthday")
            )
            matches = [
                c_name for c_name, c_dt in (await db.execute(stmt_all)).all()
                if c_dt.month == tomorrow.month and c_dt.day == tomorrow.day
            ]
            if matches:
                names = ", ".join(matches)
                if lang == "hinglish":
                    msg = f"Kal {names} ka birthday hai {nick}."
                else:
                    msg = f"Tomorrow is {names}'s birthday {nick}."
            else:
                if lang == "hinglish":
                    msg = f"Kal kisi ka birthday nahi hai {nick}."
                else:
                    msg = f"No birthdays tomorrow {nick}."
            return TurnResponse(query=query, answer=msg)

        # 3. Ask Upcoming: "upcoming birthdays"
        if action.query_scope == "upcoming":
            from app.api.v1.contacts import _get_annual_event_date
            stmt_all = (
                select(Contact.name, ContactDate.date_value)
                .join(ContactDate, Contact.id == ContactDate.contact_id)
                .where(Contact.user_id == user_id)
                .where(ContactDate.date_type == "birthday")
            )
            upcoming = []
            for c_name, c_dt in (await db.execute(stmt_all)).all():
                cand = _get_annual_event_date(c_dt, today.year)
                if cand < today:
                    cand = _get_annual_event_date(c_dt, today.year + 1)
                delta = (cand - today).days
                if 0 <= delta <= 30:
                    upcoming.append((delta, c_name, format_date_display(cand)))

            upcoming.sort(key=lambda x: x[0])
            if upcoming:
                lines = [f"- **{name}**: {d_str} ({delta} din bache hain)" for delta, name, d_str in upcoming]
                header = f"Agle 30 din ke birthdays {nick}:\n\n" if lang == "hinglish" else f"Upcoming birthdays in next 30 days {nick}:\n\n"
                msg = header + "\n".join(lines)
            else:
                msg = f"Agle 30 din mein koi birthday nahi hai {nick}." if lang == "hinglish" else f"No upcoming birthdays in the next 30 days {nick}."
            return TurnResponse(query=query, answer=msg)

        # 4. Ask Specific Person: "Mom ka birthday kab hai"
        matched = await self._find_matching_contacts(db, user_id, action.name or "")
        if not matched:
            if lang == "hinglish":
                msg = f"Mujhe contacts mein '{action.name}' nahi mila {nick}."
            else:
                msg = f"I couldn't find '{action.name}' in your contacts {nick}."
            return TurnResponse(query=query, answer=msg)

        if len(matched) > 1:
            names_str = ", ".join(f"'{c.name}'" for c in matched)
            if lang == "hinglish":
                msg = f"Mujhe '{action.name}' ke {len(matched)} contacts mile: {names_str}. Aap kiske baare mein pooch rahe hain?"
            else:
                msg = f"I found {len(matched)} contacts matching '{action.name}': {names_str}. Which one?"
            return TurnResponse(query=query, answer=msg)

        contact = matched[0]
        dt_res = await db.execute(
            select(ContactDate).where(
                ContactDate.contact_id == contact.id,
                ContactDate.date_type == action.event_type,
            )
        )
        c_date = dt_res.scalar_one_or_none()
        if not c_date:
            if lang == "hinglish":
                msg = f"{contact.name} mere contacts mein hain, par unka {action.event_type} save nahi hai {nick}."
            else:
                msg = f"{contact.name} is in your contacts, but their {action.event_type} is not saved {nick}."
            return TurnResponse(query=query, answer=msg)

        from app.api.v1.contacts import _get_annual_event_date
        cand = _get_annual_event_date(c_date.date_value, today.year)
        if cand < today:
            cand = _get_annual_event_date(c_date.date_value, today.year + 1)
        delta = (cand - today).days

        formatted = format_date_display(c_date.date_value)
        if delta == 0:
            time_phrase = "aaj hi hai!" if lang == "hinglish" else "is today!"
        elif delta == 1:
            time_phrase = "kal hai!" if lang == "hinglish" else "is tomorrow!"
        else:
            time_phrase = f"ko aata hai ({delta} din bache hain)" if lang == "hinglish" else f"({delta} days remaining)"

        if lang == "hinglish":
            msg = f"{contact.name} ka {action.event_type} {formatted} {time_phrase} {nick}."
        else:
            msg = f"{contact.name}'s {action.event_type} is on {formatted} {time_phrase} {nick}."

        return TurnResponse(query=query, answer=msg)

    # ------------------------------------------------------------------------
    # Fuzzy Contact Matching & Disambiguation
    # ------------------------------------------------------------------------

    async def _find_matching_contacts(self, db: AsyncSession, user_id: int, query_name: str) -> list[Contact]:
        """Looks up contacts with exact, relationship, substring, and fuzzy matching."""
        if not query_name:
            return []

        q_clean = query_name.strip().lower()
        res = await db.execute(select(Contact).where(Contact.user_id == user_id))
        all_contacts = res.scalars().all()
        if not all_contacts:
            return []

        # 1. Exact match on name or relationship
        exact = [c for c in all_contacts if c.name.lower() == q_clean or (c.relationship and c.relationship.lower() == q_clean)]
        if exact:
            return exact

        # 2. Substring match
        substr = [c for c in all_contacts if q_clean in c.name.lower() or (c.relationship and q_clean in c.relationship.lower())]
        if substr:
            return substr

        # 3. Fuzzy match using difflib
        names_map = {c.name.lower(): c for c in all_contacts}
        close_names = difflib.get_close_matches(q_clean, names_map.keys(), n=3, cutoff=0.7)
        if close_names:
            return [names_map[n] for n in close_names]

        return []

    # ------------------------------------------------------------------------
    # Daily Birthday Nudge
    # ------------------------------------------------------------------------

    async def check_daily_birthday_nudge(self, db: AsyncSession, user_id: int) -> Optional[str]:
        """
        Returns persona-style birthday nudge if today is someone's birthday
        and they haven't been nudged today. Once per person per day.
        """
        if not getattr(settings, "BIRTHDAY_NUDGES_ENABLED", True):
            return None

        today = date.today()
        stmt = (
            select(Contact.name, Contact.id, ContactDate.date_value)
            .join(ContactDate, Contact.id == ContactDate.contact_id)
            .where(Contact.user_id == user_id)
            .where(ContactDate.date_type == "birthday")
        )
        res = await db.execute(stmt)
        rows = res.all()

        todays_birthdays = [(name, cid) for name, cid, dt in rows if dt.month == today.month and dt.day == today.day]
        if not todays_birthdays:
            return None

        r = await self._get_redis()
        lang, roast, nick = await self._get_persona_details(db, user_id)

        for name, cid in todays_birthdays:
            nudge_key = f"nudge:birthday:{user_id}:{cid}:{today.isoformat()}"
            if r is not None:
                try:
                    already_nudged = await r.get(nudge_key)
                    if already_nudged:
                        continue
                    # Set key for 24h
                    await r.set(nudge_key, "1", ex=86400)
                except Exception:
                    pass

            if lang == "hinglish":
                return f"🎂 By the way, aaj {name} ka birthday hai! Wish karna mat bhoolna {nick}."
            else:
                return f"🎂 By the way, today is {name}'s birthday! Don't forget to wish them {nick}."

        return None
