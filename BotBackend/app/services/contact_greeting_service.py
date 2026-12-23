"""Local Zero-PII Contact Lookup, Email Dispatch & Greeting Delivery Service for ULTRON."""

from __future__ import annotations

import logging
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_send_email_service
from app.config import settings
from app.db.session import SessionMaker
from app.db.tables import Contact, ContactDate, MemoryAuditLog

logger = logging.getLogger(__name__)

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_GREETING_HINT_RE = re.compile(
    r"\b(happy\s+birthday|happy\s+anniversary|birthday|anniversary|greeting|congratulations|wish|bday|b'day)\b",
    re.IGNORECASE,
)
_EMAIL_VERB_RE = re.compile(
    r"\b(send|bhej|bhejo|mail|email|e-mail|gmail|compose|write)\b",
    re.IGNORECASE,
)


def mask_email(email: str | None) -> str:
    raw = (email or "").strip()
    if "@" not in raw:
        return "***"
    local, domain = raw.split("@", 1)
    if len(local) <= 2:
        masked_local = local[:1] + "*" * max(1, len(local) - 1)
    else:
        masked_local = local[:2] + "***"
    return f"{masked_local}@{domain}"


def mask_phone(phone: str | None) -> str:
    digits = re.sub(r"\D+", "", phone or "")
    if len(digits) <= 4:
        return "***" if not digits else f"***{digits[-2:]}"
    return f"***{digits[-4:]}"


def build_greeting_content(
    contact_name: str,
    date_type: str = "birthday",
    custom_message: str | None = None,
    custom_subject: str | None = None,
) -> tuple[str, str]:
    clean_name = (contact_name or "Friend").strip()
    dtype = (date_type or "birthday").strip().lower()
    if dtype == "anniversary":
        default_subject = f"Happy Anniversary, {clean_name}!"
        default_body = (
            f"Happy anniversary {clean_name}! May your journey together continue to be filled "
            "with love, adventure, and beautiful memories."
        )
    elif dtype == "custom":
        default_subject = f"Warm Wishes, {clean_name}!"
        default_body = f"Hi {clean_name}, wishing you a wonderful day ahead!"
    else:
        default_subject = f"Happy Birthday, {clean_name}!"
        default_body = (
            f"Happy birthday {clean_name}! Wishing you a wonderful day filled with joy, "
            "laughter, and all your favorite things."
        )
    subject = (custom_subject or "").strip() or default_subject
    body = (custom_message or "").strip() or default_body
    return subject, body


def looks_like_greeting_or_send_text(text: str) -> bool:
    clean = (text or "").strip()
    if not clean:
        return False
    return bool(_GREETING_HINT_RE.search(clean) or _EMAIL_VERB_RE.search(clean))


def _serialize_contact_row(contact: Contact, dates: list[ContactDate]) -> dict[str, Any]:
    return {
        "id": int(contact.id),
        "name": str(contact.name or "").strip(),
        "relationship": contact.relationship,
        "primary_email": (contact.primary_email or "").strip() or None,
        "phone": (contact.phone or "").strip() or None,
        "has_email": bool((contact.primary_email or "").strip()),
        "has_phone": bool((contact.phone or "").strip()),
        "email_masked": mask_email(contact.primary_email) if contact.primary_email else None,
        "phone_masked": mask_phone(contact.phone) if contact.phone else None,
        "dates": [
            {
                "date_type": str(d.date_type),
                "date_value": d.date_value.isoformat() if d.date_value else "",
                "label": d.label,
            }
            for d in dates
        ],
    }


def _score_contact_match(contact_name: str, query_text: str) -> int:
    cname = (contact_name or "").strip().lower()
    q = (query_text or "").strip().lower()
    if not cname or not q:
        return 0
    if cname == q:
        return 100
    # Whole-word or phrase boundary inside query/greeting text
    if re.search(rf"(?<!\w){re.escape(cname)}(?!\w)", q):
        return 85 + min(10, len(cname))
    tokens = [t for t in re.split(r"\s+", cname) if len(t) >= 3]
    matched_tokens = sum(1 for t in tokens if re.search(rf"(?<!\w){re.escape(t)}(?!\w)", q))
    if tokens and matched_tokens == len(tokens):
        return 75
    if matched_tokens > 0:
        return 40 + matched_tokens * 10
    if q in cname:
        return 50
    return 0


async def find_owner_contacts(
    user_id: int | str,
    query: str = "",
    *,
    contact_id: int | None = None,
    session: AsyncSession | None = None,
) -> list[dict[str, Any]]:
    """Locally resolves owner contacts without leaking raw PII to cloud LLMs or logs."""
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return []

    async def _run(db: AsyncSession) -> list[dict[str, Any]]:
        stmt = select(Contact).where(Contact.user_id == uid)
        if contact_id is not None:
            stmt = stmt.where(Contact.id == int(contact_id))
        res = await db.execute(stmt.order_by(Contact.id.asc()))
        rows = list(res.scalars().all())
        if not rows:
            return []

        ids = [int(c.id) for c in rows]
        d_res = await db.execute(select(ContactDate).where(ContactDate.contact_id.in_(ids)))
        dates_by_cid: dict[int, list[ContactDate]] = {}
        for d in d_res.scalars().all():
            dates_by_cid.setdefault(int(d.contact_id), []).append(d)

        items = [_serialize_contact_row(c, dates_by_cid.get(int(c.id), [])) for c in rows]
        if contact_id is not None or not (query or "").strip():
            return items

        scored: list[tuple[int, dict[str, Any]]] = []
        for item in items:
            score = _score_contact_match(item["name"], query)
            if score > 0:
                scored.append((score, item))
        scored.sort(key=lambda pair: (-pair[0], len(pair[1]["name"])))
        return [item for _, item in scored]

    if session is not None:
        return await _run(session)
    async with SessionMaker() as db:
        return await _run(db)


async def send_direct_email(
    *,
    to_email: str,
    subject: str,
    body: str,
    email_service: Any | None = None,
) -> dict[str, Any]:
    """Send an email directly via configured provider (SMTP/Gmail) with honest verification."""
    clean_to = (to_email or "").strip()
    clean_subject = (subject or "").strip()
    clean_body = (body or "").strip()

    if not _EMAIL_RE.match(clean_to):
        return {
            "ok": False,
            "sent": False,
            "error": "Invalid recipient email address.",
        }
    if not clean_subject or not clean_body:
        return {
            "ok": False,
            "sent": False,
            "error": "Both email subject and body are required.",
        }

    svc = email_service or get_send_email_service()
    # Same HTML layout as every other mail (templates/emails/base.html); each line of the text is one paragraph
    # (HTML would join plain line breaks into one long line).
    from app.services.on_behalf import sign

    paragraphs = [line.strip() for line in sign(clean_body).splitlines() if line.strip()]
    await svc.send_template(to=clean_to, subject=clean_subject, title=clean_subject, body_lines=paragraphs)
    logger.info(
        "Direct email dispatched via provider=%s subject_len=%d body_len=%d",
        settings.EMAIL_PROVIDER,
        len(clean_subject),
        len(clean_body),
    )
    return {
        "ok": True,
        "sent": True,
        "channel": "email",
        "provider": settings.EMAIL_PROVIDER,
        "to_masked": mask_email(clean_to),
        "subject": clean_subject,
    }


async def _audit_greeting_email(contact_id: int, session: AsyncSession | None) -> None:
    """Note the sent greeting in client.memory_audit_logs. Never raises: the mail has already gone out.

    The table only allows action READ / WRITE / DELETE (migration 20261104), so a sent greeting is a WRITE
    on entity "greeting_email". Before 23 Dec this wrote action "GREETING_EMAIL": the database refused it,
    the app showed an error for a mail that was sent, and the owner sent it again.
    """
    entry = MemoryAuditLog(action="WRITE", entity="greeting_email", entity_id=str(contact_id))
    try:
        if session is not None:
            session.add(entry)
            await session.commit()
        else:
            async with SessionMaker() as db:
                db.add(entry)
                await db.commit()
    except Exception as exc:
        logger.warning("Greeting email sent, but its audit entry was not saved: %s", type(exc).__name__)
        if session is not None:
            try:
                await session.rollback()
            except Exception:
                pass


async def send_greeting_for_contact(
    user_id: int | str,
    *,
    contact_id: int | None = None,
    contact_name: str | None = None,
    channel: str = "email",
    date_type: str = "birthday",
    message: str | None = None,
    subject: str | None = None,
    session: AsyncSession | None = None,
    email_service: Any | None = None,
) -> dict[str, Any]:
    """Resolve an owner's saved contact locally and deliver/prepare a verified greeting."""
    clean_channel = (channel or "email").strip().lower()
    matches = await find_owner_contacts(
        user_id,
        query=(contact_name or "").strip(),
        contact_id=contact_id,
        session=session,
    )
    if not matches:
        return {
            "ok": False,
            "sent": False,
            "error": f"No saved contact found matching '{contact_name or contact_id}'.",
        }

    contact = matches[0]
    cid = int(contact["id"])
    final_subject, final_body = build_greeting_content(
        contact["name"],
        date_type=date_type,
        custom_message=message,
        custom_subject=subject,
    )

    if clean_channel in {"email", "mail", "smtp", "auto"}:
        email_addr = contact.get("primary_email")
        if email_addr:
            res = await send_direct_email(
                to_email=email_addr,
                subject=final_subject,
                body=final_body,
                email_service=email_service,
            )
            if not res.get("ok"):
                return res
            await _audit_greeting_email(cid, session)
            logger.info("Sent email greeting contact_id=%d body_len=%d", cid, len(final_body))
            return {
                "ok": True,
                "sent": True,
                "channel": "email",
                "provider": res.get("provider"),
                "contact_id": cid,
                "to_masked": mask_email(email_addr),
                "subject": final_subject,
                "summary": (
                    f"Birthday/greeting email actually sent to {contact['name']} "
                    f"({mask_email(email_addr)}) via {res.get('provider')}."
                ),
            }
        if clean_channel != "auto":
            return {
                "ok": False,
                "sent": False,
                "contact_id": cid,
                "error": f"Contact '{contact['name']}' does not have an email address saved.",
            }

    if clean_channel in {"whatsapp", "teams", "auto"}:
        phone = contact.get("phone")
        target_app = "Teams" if clean_channel == "teams" else "WhatsApp"
        if clean_channel == "whatsapp" and not phone and not contact.get("name"):
            return {
                "ok": False,
                "sent": False,
                "contact_id": cid,
                "error": f"Contact '{contact['name']}' does not have a phone number saved.",
            }
        handle_hint = f" ({phone})" if phone and target_app == "WhatsApp" else ""
        if target_app == "WhatsApp":
            recommended_task = (
                f"Try opening WhatsApp Desktop (or open https://web.whatsapp.com in browser if desktop app is not installed), "
                f"verify the window opened, search for \"{contact['name']}\"{handle_hint}, "
                f"type and send this exact greeting: {final_body}"
            )
        else:
            recommended_task = (
                f"Open {target_app}, verify the window opened, search for \"{contact['name']}\"{handle_hint}, "
                f"type and send this exact greeting: {final_body}"
            )
        return {
            "ok": True,
            "sent": False,
            "requires_desktop_automation": True,
            "channel": target_app.lower(),
            "contact_id": cid,
            "handle_masked": mask_phone(phone) if phone else None,
            "recommended_task": recommended_task,
            "summary": f"Prepared {target_app} greeting task for {contact['name']}. Desktop automation required to deliver.",
        }

    return {
        "ok": False,
        "sent": False,
        "error": f"Unsupported greeting channel '{clean_channel}'. Choose email, whatsapp, or teams.",
    }
