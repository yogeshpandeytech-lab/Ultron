"""
Inbox & Smart Reply Drafts API routes.
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.api.deps import UserDep
from app.services.notification_drafts import (
    analyze_notification_deep,
    get_inbox_state,
    set_draft_status,
    update_draft_text,
)
from app.services.notification_source import open_exact_path, reply_task

router = APIRouter(prefix="/inbox", tags=["inbox"])


class DraftUpdateRequest(BaseModel):
    draft_reply: str


class NotificationAnalyzeRequest(BaseModel):
    notification_id: str | None = None
    app: str = ""
    title: str = ""
    body: str = ""


class ApproveAndSendRequest(BaseModel):
    reply_text: str | None = None


@router.get("")
async def get_inbox(user: UserDep) -> dict:
    return get_inbox_state()


@router.post("/analyze")
async def analyze_notification(body: NotificationAnalyzeRequest, user: UserDep) -> dict:
    return await analyze_notification_deep(
        notification_id=body.notification_id,
        app=body.app,
        title=body.title,
        body=body.body,
    )


@router.post("/drafts/{draft_id}/approve-and-send")
async def approve_and_send_draft(draft_id: str, body: ApproveAndSendRequest, user: UserDep) -> dict:
    if body.reply_text is not None and body.reply_text.strip():
        update_draft_text(draft_id, body.reply_text.strip())
    updated = set_draft_status(draft_id, "sent")
    if not updated:
        raise HTTPException(status_code=404, detail="Draft not found")
    # First go back to the exact place the notification came from; the task holds the other ways.
    opened = await asyncio.to_thread(open_exact_path, updated.get("source"))
    return {"status": "approved", "draft": updated, "opened": opened, "recommended_task": reply_task(updated, opened)}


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
