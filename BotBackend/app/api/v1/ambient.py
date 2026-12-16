"""
Ambient Proactive Briefings & Action Cards API (ULT-111).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field

from app.core.middleware.jwt_handler import require_role
from app.services.ambient_briefing_service import (
    AmbientBriefingService,
    get_ambient_briefing_service,
)

router = APIRouter(prefix="/ambient", tags=["Ambient"])

AmbientUserDep = Depends(require_role("user", "admin"))


class AmbientConfigUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    morning_hour: int | None = Field(default=None, ge=0, le=23)
    evening_hour: int | None = Field(default=None, ge=0, le=23)
    push_enabled: bool | None = None


@router.get("/briefing")
async def get_ambient_briefing(
    window: str | None = Query(default=None, description="Optional 'morning' or 'evening'"),
    _user: dict[str, Any] = AmbientUserDep,
    service: AmbientBriefingService = Depends(get_ambient_briefing_service),
) -> dict[str, Any]:
    try:
        briefing = await service.build_briefing(window=window)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    return {"briefing": briefing}


@router.post("/trigger")
async def trigger_ambient_briefing(
    window: str | None = Query(default=None, description="Optional 'morning' or 'evening'"),
    force: bool = Query(default=True, description="Bypass once-per-day deduplication when true"),
    _user: dict[str, Any] = AmbientUserDep,
    service: AmbientBriefingService = Depends(get_ambient_briefing_service),
) -> dict[str, Any]:
    try:
        triggered, briefing = await service.trigger_manual(window=window, force=force)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    return {"triggered": triggered, "briefing": briefing}


@router.get("/config")
async def get_ambient_config(
    _user: dict[str, Any] = AmbientUserDep,
    service: AmbientBriefingService = Depends(get_ambient_briefing_service),
) -> dict[str, Any]:
    return {"config": service.get_config()}


@router.put("/config")
async def update_ambient_config(
    payload: AmbientConfigUpdateRequest,
    _user: dict[str, Any] = AmbientUserDep,
    service: AmbientBriefingService = Depends(get_ambient_briefing_service),
) -> dict[str, Any]:
    try:
        updated = service.update_config(
            enabled=payload.enabled,
            morning_hour=payload.morning_hour,
            evening_hour=payload.evening_hour,
            push_enabled=payload.push_enabled,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    return {"config": updated}
