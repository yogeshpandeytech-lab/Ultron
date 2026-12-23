"""The bell icon's list: things the owner has not reviewed yet (services/review_items.py)."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from app.api.deps import UserDep
from app.services import review_items

router = APIRouter(prefix="/review", tags=["review"])


class SeenRequest(BaseModel):
    ids: list[str]


@router.get("/pending")
async def get_pending(user: UserDep) -> dict:
    items = review_items.pending(user["user_id"])
    return {"items": items, "count": len(items), "spoken": review_items.spoken_summary(items) if items else ""}


@router.post("/seen")
async def post_seen(payload: SeenRequest, user: UserDep) -> dict:
    return {"marked": review_items.mark_seen(payload.ids)}


@router.post("/remind")
async def post_remind(user: UserDep) -> dict:
    """The app saw the owner idle: say what is waiting and ask "Dikhaun?". The owner answers by voice or typing."""
    from app.communication.websocket_manager import websocket_manager
    from app.services import approval_voice

    items = review_items.pending(user["user_id"])
    if not items:
        return {"asked": False, "count": 0}
    text = review_items.spoken_summary(items)
    review_items.mark_asked(user["user_id"])
    await websocket_manager.send_to_user(
        str(user["user_id"]), {"type": "review.ask", "text": text, "count": len(items), "listen": True}, channel="nexus"
    )
    await approval_voice.speak(str(user["user_id"]), text)
    return {"asked": True, "count": len(items), "text": text}
