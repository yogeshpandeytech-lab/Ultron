"""
Personal Contacts API with Field-Level Encryption & Zero-PII Audit Logging.

Rules:
- Owner only (require_role("admin")).
- Field encryption for notes (AES-256-GCM, AAD="client.contacts|notes_encrypted|<id>").
- If vault is locked, returns HTTP 423.
- mask_secrets run on all free-text fields (name, notes, label).
- Names/emails/phones/notes must NEVER appear in log lines (IDs and lengths only)
  and must NEVER be sent to cloud LLM.
- Hard delete only (no soft delete for personal data).
- Memory audit logs written for all operations (action, entity, entity_id, timestamp; NO content).
"""

from __future__ import annotations

import calendar
import logging
from datetime import date, datetime
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field, ConfigDict
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import DbDep
from app.core.crypto import decrypt_field, encrypt_field
from app.core.exceptions import VaultLockedError
from app.core.middleware.jwt_handler import require_role
from app.core.sanitizer import describe_masking, mask_secrets
from app.core.vault import MemoryVault
from app.db.session import read_with_deadlock_retry
from app.db.tables import Contact, ContactDate, MemoryAuditLog

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/contacts", tags=["Contacts"])


# ============================================================
# Request / Response Schemas
# ============================================================

DateType = Literal["birthday", "anniversary", "custom"]


class ContactDateBase(BaseModel):
    date_type: DateType = Field(..., description="birthday, anniversary, or custom")
    date_value: date = Field(..., description="Date of the event")
    label: Optional[str] = Field(None, max_length=100, description="Optional label for the date")
    reminder_days_before: int = Field(0, ge=0, le=365, description="Days before event to trigger reminder")


class ContactDateCreate(ContactDateBase):
    pass


class ContactDateResponse(ContactDateBase):
    id: int
    contact_id: int
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)


class ContactCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    relationship: Optional[str] = Field(None, max_length=100)
    primary_email: Optional[str] = Field(None, max_length=255)
    phone: Optional[str] = Field(None, max_length=50)
    notes: Optional[str] = None
    last_contact_date: Optional[date] = None
    dates: list[ContactDateCreate] = Field(default_factory=list)


class ContactUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=255)
    relationship: Optional[str] = Field(None, max_length=100)
    primary_email: Optional[str] = Field(None, max_length=255)
    phone: Optional[str] = Field(None, max_length=50)
    notes: Optional[str] = None
    last_contact_date: Optional[date] = None
    dates: Optional[list[ContactDateCreate]] = None


class ContactResponse(BaseModel):
    id: int
    user_id: int
    name: str
    relationship: Optional[str] = None
    primary_email: Optional[str] = None
    phone: Optional[str] = None
    notes: Optional[str] = None
    notes_locked: bool = False
    last_contact_date: Optional[date] = None
    created_at: datetime
    updated_at: datetime
    dates: list[ContactDateResponse] = Field(default_factory=list)
    masked_items: list[str] = Field(default_factory=list)
    masking_summary: Optional[str] = None
    model_config = ConfigDict(from_attributes=True)


class UpcomingDateResponse(BaseModel):
    contact_id: int
    contact_name: str
    relationship: Optional[str] = None
    primary_email: Optional[str] = None
    phone: Optional[str] = None
    has_email: bool = False
    has_phone: bool = False
    date_type: str
    date_value: date
    event_date: date
    label: Optional[str] = None
    days_until: int


class SendGreetingRequest(BaseModel):
    channel: Literal["email", "whatsapp", "teams"] = "email"
    date_type: DateType = "birthday"
    subject: Optional[str] = Field(None, max_length=200)
    message: Optional[str] = Field(None, max_length=4000)


class SendGreetingResponse(BaseModel):
    ok: bool
    sent: bool
    channel: str
    provider: Optional[str] = None
    contact_id: int
    to_masked: Optional[str] = None
    subject: Optional[str] = None
    requires_desktop_automation: bool = False
    recommended_task: Optional[str] = None
    summary: Optional[str] = None
    error: Optional[str] = None


# ============================================================
# Helpers
# ============================================================

async def _audit(db: AsyncSession, action: str, entity: str, entity_id: str | int) -> None:
    """Inserts a non-PII audit record into client.memory_audit_logs."""
    log_entry = MemoryAuditLog(
        action=action,
        entity=entity,
        entity_id=str(entity_id),
    )
    db.add(log_entry)


def _get_annual_event_date(orig_date: date, target_year: int) -> date:
    """Calculates event date in target_year, properly handling Feb 29 on non-leap years."""
    m = orig_date.month
    d = orig_date.day
    if m == 2 and d == 29:
        if not calendar.isleap(target_year):
            return date(target_year, 2, 28)
    return date(target_year, m, d)


# ============================================================
# Endpoints
# ============================================================

@router.get("", response_model=list[ContactResponse])
async def list_contacts(
    db: DbDep,
    request: Request,
    query: Optional[str] = Query(None, description="Search term for name or relationship"),
    current_user: dict = Depends(require_role("admin")),
):
    """
    List all contacts for the authenticated owner with dates and decrypted notes.
    Raises VaultLockedError (423) if encrypted notes cannot be decrypted.
    """
    user_id = int(current_user.get("user_id") or current_user.get("sub") or 1)
    stmt = select(Contact).where(Contact.user_id == user_id).order_by(Contact.name.asc())
    if query:
        term = f"%{query.strip()}%"
        stmt = stmt.where((Contact.name.ilike(term)) | (Contact.relationship.ilike(term)))

    result = await read_with_deadlock_retry(db, stmt)
    contacts = result.scalars().all()

    # Log only counts and lengths
    logger.info("Listing contacts for user_id=%d count=%d has_query=%s", user_id, len(contacts), bool(query))

    response_list: list[ContactResponse] = []
    for c in contacts:
        # Load dates
        dates_result = await db.execute(select(ContactDate).where(ContactDate.contact_id == c.id))
        c_dates = dates_result.scalars().all()

        decrypted_notes: Optional[str] = None
        notes_locked = False
        if c.notes_encrypted:
            try:
                decrypted_notes = decrypt_field("client.contacts", "notes_encrypted", c.id, c.notes_encrypted)
            except VaultLockedError:
                decrypted_notes = None
                notes_locked = True

        resp = ContactResponse(
            id=c.id,
            user_id=c.user_id,
            name=c.name,
            relationship=c.relationship,
            primary_email=c.primary_email,
            phone=c.phone,
            notes=decrypted_notes,
            notes_locked=notes_locked,
            last_contact_date=c.last_contact_date,
            created_at=c.created_at,
            updated_at=c.updated_at,
            dates=[ContactDateResponse.model_validate(d) for d in c_dates],
        )
        response_list.append(resp)

    await _audit(db, "READ", "contacts", "list")
    await db.commit()
    return response_list


class SuggestionAnswer(BaseModel):
    save: bool


@router.post("/suggestion")
async def answer_contact_suggestion(
    payload: SuggestionAnswer,
    current_user: dict = Depends(require_role("user", "admin")),
) -> dict:
    """Save / Skip buttons for ULTRON's "save as contact?" question (contact_learner)."""
    from app.services.contact_learner import answer_contact_question

    reply = await answer_contact_question(str(current_user["user_id"]), payload.save)
    return {"answered": reply is not None, "text": reply or "No contact question is open."}


@router.get("/upcoming", response_model=list[UpcomingDateResponse])
async def get_upcoming_dates(
    db: DbDep,
    days: int = Query(14, ge=1, le=365, description="Number of days to look ahead"),
    current_user: dict = Depends(require_role("admin")),
):
    """
    Returns upcoming birthdays and anniversaries in the next `days` days.
    Handles leap years (Feb 29) and year-wrapping seamlessly.
    """
    user_id = int(current_user.get("user_id") or current_user.get("sub") or 1)
    today = date.today()

    stmt = (
        select(ContactDate, Contact.name, Contact.relationship, Contact.primary_email, Contact.phone)
        .join(Contact, ContactDate.contact_id == Contact.id)
        .where(Contact.user_id == user_id)
        .where(ContactDate.date_type.in_(["birthday", "anniversary"]))
    )
    result = await read_with_deadlock_retry(db, stmt)
    rows = result.all()

    logger.info("Checking upcoming dates user_id=%d candidate_dates=%d days_ahead=%d", user_id, len(rows), days)

    upcoming: list[tuple[int, UpcomingDateResponse]] = []
    for cd, c_name, c_rel, c_email, c_phone in rows:
        target_year = today.year
        candidate = _get_annual_event_date(cd.date_value, target_year)
        if candidate < today:
            candidate = _get_annual_event_date(cd.date_value, target_year + 1)

        delta = (candidate - today).days
        if 0 <= delta <= days:
            clean_email = (c_email or "").strip() or None
            clean_phone = (c_phone or "").strip() or None
            item = UpcomingDateResponse(
                contact_id=cd.contact_id,
                contact_name=c_name,
                relationship=c_rel,
                primary_email=clean_email,
                phone=clean_phone,
                has_email=bool(clean_email),
                has_phone=bool(clean_phone),
                date_type=cd.date_type,
                date_value=cd.date_value,
                event_date=candidate,
                label=cd.label,
                days_until=delta,
            )
            upcoming.append((delta, item))

    # Sort by days_until ascending
    upcoming.sort(key=lambda x: (x[0], x[1].contact_name))
    res = [item for _, item in upcoming]

    await _audit(db, "READ", "contacts_upcoming", "upcoming")
    await db.commit()
    return res


@router.post("/{contact_id}/send-greeting", response_model=SendGreetingResponse)
async def send_contact_greeting(
    contact_id: int,
    payload: SendGreetingRequest,
    db: DbDep,
    current_user: dict = Depends(require_role("admin")),
):
    """Send a verified greeting to a saved contact via configured Email/SMTP or prepare desktop delivery."""
    from app.services.contact_greeting_service import send_greeting_for_contact

    user_id = int(current_user.get("user_id") or current_user.get("sub") or 1)
    try:
        res = await send_greeting_for_contact(
            user_id=user_id,
            contact_id=contact_id,
            channel=payload.channel,
            date_type=payload.date_type,
            message=payload.message,
            subject=payload.subject,
            session=db,
        )
    except Exception as exc:
        logger.warning("Greeting delivery error contact_id=%d err=%s", contact_id, type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc) or "Email delivery failed",
        ) from exc

    if not res.get("ok"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(res.get("error") or "Unable to send greeting"),
        )
    return SendGreetingResponse(**res)


@router.get("/{contact_id}", response_model=ContactResponse)
async def get_contact(
    contact_id: int,
    db: DbDep,
    current_user: dict = Depends(require_role("admin")),
):
    """
    Get a single contact by ID with decrypted notes and all dates.
    Raises 423 if vault is locked and contact has encrypted notes.
    """
    user_id = int(current_user.get("user_id") or current_user.get("sub") or 1)
    result = await db.execute(select(Contact).where(Contact.id == contact_id, Contact.user_id == user_id))
    contact = result.scalar_one_or_none()
    if not contact:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Contact not found.")

    dates_res = await db.execute(select(ContactDate).where(ContactDate.contact_id == contact_id))
    c_dates = dates_res.scalars().all()

    decrypted_notes: Optional[str] = None
    if contact.notes_encrypted:
        decrypted_notes = decrypt_field("client.contacts", "notes_encrypted", contact.id, contact.notes_encrypted)

    logger.info("Retrieved contact id=%d has_notes=%s", contact_id, bool(contact.notes_encrypted))

    await _audit(db, "READ", "contact", str(contact_id))
    await db.commit()

    return ContactResponse(
        id=contact.id,
        user_id=contact.user_id,
        name=contact.name,
        relationship=contact.relationship,
        primary_email=contact.primary_email,
        phone=contact.phone,
        notes=decrypted_notes,
        last_contact_date=contact.last_contact_date,
        created_at=contact.created_at,
        updated_at=contact.updated_at,
        dates=[ContactDateResponse.model_validate(d) for d in c_dates],
    )


@router.post("", response_model=ContactResponse, status_code=status.HTTP_201_CREATED)
async def create_contact(
    payload: ContactCreate,
    db: DbDep,
    current_user: dict = Depends(require_role("admin")),
):
    """
    Create a new personal contact.
    Masks secrets on free-text fields (name, notes, label).
    Encrypts notes using AES-256-GCM (AAD bound to row id).
    Raises 423 if notes provided and vault is locked.
    """
    user_id = int(current_user.get("user_id") or current_user.get("sub") or 1)

    # 1. Mask secrets on all free-text fields
    clean_name, name_spans = mask_secrets(payload.name)
    clean_notes, notes_spans = mask_secrets(payload.notes or "") if payload.notes else (None, [])
    clean_rel, rel_spans = mask_secrets(payload.relationship or "") if payload.relationship else (None, [])

    if clean_notes and not MemoryVault.get_instance().is_unlocked():
        raise VaultLockedError(
            "Memory vault is locked. Unlock the vault to encrypt personal notes."
        )

    all_spans = list(name_spans) + list(notes_spans) + list(rel_spans)

    # 2. Insert Contact row first to obtain primary key ID for AAD
    new_contact = Contact(
        user_id=user_id,
        name=clean_name,
        relationship=clean_rel,
        primary_email=payload.primary_email,
        phone=payload.phone,
        notes_encrypted=None,
        last_contact_date=payload.last_contact_date,
    )
    db.add(new_contact)
    await db.flush()  # Populates new_contact.id

    # 3. Encrypt notes if provided
    if clean_notes:
        new_contact.notes_encrypted = encrypt_field(
            "client.contacts", "notes_encrypted", new_contact.id, clean_notes
        )

    # 4. Add dates
    created_dates: list[ContactDate] = []
    for d in payload.dates:
        clean_lbl, lbl_spans = mask_secrets(d.label or "") if d.label else (None, [])
        all_spans.extend(lbl_spans)
        cd = ContactDate(
            contact_id=new_contact.id,
            date_type=d.date_type,
            date_value=d.date_value,
            label=clean_lbl,
            reminder_days_before=d.reminder_days_before,
        )
        db.add(cd)
        created_dates.append(cd)

    # 5. Audit log (No PII)
    await _audit(db, "WRITE", "contact", str(new_contact.id))
    await db.commit()
    await db.refresh(new_contact)

    masked_types = [s.get("type", "SECRET") for s in all_spans]
    summary = describe_masking(all_spans) if all_spans else None

    logger.info(
        "Created contact id=%d name_len=%d notes_len=%d dates_count=%d masked_count=%d",
        new_contact.id,
        len(clean_name),
        len(clean_notes or ""),
        len(created_dates),
        len(all_spans),
    )

    return ContactResponse(
        id=new_contact.id,
        user_id=new_contact.user_id,
        name=new_contact.name,
        relationship=new_contact.relationship,
        primary_email=new_contact.primary_email,
        phone=new_contact.phone,
        notes=clean_notes,
        last_contact_date=new_contact.last_contact_date,
        created_at=new_contact.created_at,
        updated_at=new_contact.updated_at,
        dates=[ContactDateResponse.model_validate(d) for d in created_dates],
        masked_items=masked_types,
        masking_summary=summary,
    )


@router.put("/{contact_id}", response_model=ContactResponse)
async def update_contact(
    contact_id: int,
    payload: ContactUpdate,
    db: DbDep,
    current_user: dict = Depends(require_role("admin")),
):
    """
    Update an existing contact and dates.
    Masks secrets on free-text fields.
    Re-encrypts notes if updated.
    """
    user_id = int(current_user.get("user_id") or current_user.get("sub") or 1)
    result = await db.execute(select(Contact).where(Contact.id == contact_id, Contact.user_id == user_id))
    contact = result.scalar_one_or_none()
    if not contact:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Contact not found.")

    all_spans = []

    if payload.name is not None:
        clean_name, spans = mask_secrets(payload.name)
        contact.name = clean_name
        all_spans.extend(spans)

    if payload.relationship is not None:
        clean_rel, spans = mask_secrets(payload.relationship) if payload.relationship else (None, [])
        contact.relationship = clean_rel
        all_spans.extend(spans)

    if payload.primary_email is not None:
        contact.primary_email = payload.primary_email

    if payload.phone is not None:
        contact.phone = payload.phone

    if payload.last_contact_date is not None:
        contact.last_contact_date = payload.last_contact_date

    clean_notes = None
    notes_locked = False
    if payload.notes is not None:
        if payload.notes:
            clean_notes, spans = mask_secrets(payload.notes)
            all_spans.extend(spans)
            contact.notes_encrypted = encrypt_field(
                "client.contacts", "notes_encrypted", contact.id, clean_notes
            )
        else:
            contact.notes_encrypted = None
            clean_notes = None
    else:
        if contact.notes_encrypted:
            try:
                clean_notes = decrypt_field("client.contacts", "notes_encrypted", contact.id, contact.notes_encrypted)
            except VaultLockedError:
                clean_notes = None
                notes_locked = True

    if payload.dates is not None:
        # Delete existing dates and replace
        await db.execute(delete(ContactDate).where(ContactDate.contact_id == contact_id))
        for d in payload.dates:
            clean_lbl, spans = mask_secrets(d.label or "") if d.label else (None, [])
            all_spans.extend(spans)
            db.add(
                ContactDate(
                    contact_id=contact.id,
                    date_type=d.date_type,
                    date_value=d.date_value,
                    label=clean_lbl,
                    reminder_days_before=d.reminder_days_before,
                )
            )

    contact.updated_at = datetime.utcnow()
    await _audit(db, "WRITE", "contact", str(contact_id))
    await db.commit()
    await db.refresh(contact)

    dates_res = await db.execute(select(ContactDate).where(ContactDate.contact_id == contact_id))
    c_dates = dates_res.scalars().all()

    logger.info("Updated contact id=%d masked_count=%d", contact_id, len(all_spans))

    return ContactResponse(
        id=contact.id,
        user_id=contact.user_id,
        name=contact.name,
        relationship=contact.relationship,
        primary_email=contact.primary_email,
        phone=contact.phone,
        notes=clean_notes,
        notes_locked=notes_locked,
        last_contact_date=contact.last_contact_date,
        created_at=contact.created_at,
        updated_at=contact.updated_at,
        dates=[ContactDateResponse.model_validate(d) for d in c_dates],
        masked_items=[s.get("type", "SECRET") for s in all_spans],
        masking_summary=describe_masking(all_spans) if all_spans else None,
    )


@router.delete("/{contact_id}", status_code=status.HTTP_200_OK)
async def delete_contact(
    contact_id: int,
    db: DbDep,
    current_user: dict = Depends(require_role("admin")),
):
    """
    Hard deletes the contact and cascaded dates permanently.
    Writes DELETE record to memory_audit_logs.
    """
    user_id = int(current_user.get("user_id") or current_user.get("sub") or 1)
    result = await db.execute(select(Contact).where(Contact.id == contact_id, Contact.user_id == user_id))
    contact = result.scalar_one_or_none()
    if not contact:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Contact not found.")

    await db.execute(delete(Contact).where(Contact.id == contact_id))
    await _audit(db, "DELETE", "contact", str(contact_id))
    await db.commit()

    logger.info("Hard deleted contact id=%d", contact_id)
    return {"success": True, "message": "Contact deleted permanently."}

