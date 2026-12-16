"""
Inbox & Smart Reply Drafts API routes.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.api.deps import UserDep
from app.services.notification_drafts import (
    get_inbox_state,
    set_draft_status,
    update_draft_text,
)

router = APIRouter(prefix="/inbox", tags=["inbox"])


class DraftUpdateRequest(BaseModel):
    draft_reply: str


@router.get("")
async def get_inbox(user: UserDep) -> dict:
    return get_inbox_state()


@router.patch("/drafts/{draft_id}")
async def edit_draft(draft_id: str, body: DraftUpdateRequest, user: UserDep) -> dict:
    updated = update_draft_text(draft_id, body.draft_reply)
    if not updated:
        raise HTTPException(status_code=404, detail="Draft not found")
    return updated


@router.post("/drafts/{draft_id}/dismiss")
async def dismiss_draft(draft_id: str, user: UserDep) -> dict:
    updated = set_draft_status(draft_id, "dismissed")
    if not updated:
        raise HTTPException(status_code=404, detail="Draft not found")
    return updated


@router.post("/drafts/{draft_id}/sent")
async def mark_draft_sent(draft_id: str, user: UserDep) -> dict:
    updated = set_draft_status(draft_id, "sent")
    if not updated:
        raise HTTPException(status_code=404, detail="Draft not found")
    return updated
