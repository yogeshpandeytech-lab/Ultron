"""
Opt-In Owner Visual Presence & Source-Named Update Gate API.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from app.core.middleware.jwt_handler import require_role
from app.services.presence_service import PresenceService, get_presence_service

router = APIRouter(prefix="/presence", tags=["Presence"])

PresenceUserDep = Depends(require_role("user", "admin"))


class PresenceConfigUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    cooldown_seconds: int | None = Field(default=None, ge=0, le=86400)
    threshold: float | None = Field(default=None, ge=0.0, le=1.0)


class PresenceImageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    image_base64: str = Field(..., min_length=1)


@router.get("/status")
async def get_presence_status(
    _user: dict[str, Any] = PresenceUserDep,
    service: PresenceService = Depends(get_presence_service),
) -> dict[str, Any]:
    return service.get_status()


@router.put("/config")
async def update_presence_config(
    payload: PresenceConfigUpdateRequest,
    _user: dict[str, Any] = PresenceUserDep,
    service: PresenceService = Depends(get_presence_service),
) -> dict[str, Any]:
    try:
        return service.update_config(
            enabled=payload.enabled,
            cooldown_seconds=payload.cooldown_seconds,
            threshold=payload.threshold,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


@router.post("/enroll")
async def enroll_owner_presence(
    payload: PresenceImageRequest,
    _user: dict[str, Any] = PresenceUserDep,
    service: PresenceService = Depends(get_presence_service),
) -> dict[str, Any]:
    try:
        return service.enroll(payload.image_base64)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


@router.delete("/enroll")
async def clear_owner_presence_enrollment(
    _user: dict[str, Any] = PresenceUserDep,
    service: PresenceService = Depends(get_presence_service),
) -> dict[str, Any]:
    return service.clear_enrollment()


@router.post("/verify")
async def verify_owner_presence(
    payload: PresenceImageRequest,
    _user: dict[str, Any] = PresenceUserDep,
    service: PresenceService = Depends(get_presence_service),
) -> dict[str, Any]:
    try:
        return service.verify(payload.image_base64)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
