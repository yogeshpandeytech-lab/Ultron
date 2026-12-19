"""Admin API for dynamic .env inspection, validation, atomic update, and hot-reload (ULT-102)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import AdminDep
from app.services.env_manager import EnvManager, get_env_manager

router = APIRouter(prefix="/admin/env", tags=["Admin Environment"])

LOOPBACK_CLIENT_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}


def _verify_localhost(request: Request) -> None:
    """Strictly restrict dynamic .env management to local loopback requests."""
    client_host = request.client.host if request.client else ""
    if client_host not in LOOPBACK_CLIENT_HOSTS:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Environment management is strictly restricted to local loopback (localhost).",
        )


class EnvUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    updates: dict[str, str | int | float | bool | list[str] | None] = Field(default_factory=dict)
    custom_vars: dict[str, str | int | float | bool | None] = Field(default_factory=dict)
    clear_keys: list[str] = Field(default_factory=list)
    delete_keys: list[str] = Field(default_factory=list)


@router.get("")
async def get_env_config(
    request: Request,
    _admin: AdminDep,
    manager: EnvManager = Depends(get_env_manager),
) -> dict[str, Any]:
    """Return categorized environment schema & values with all secrets strictly masked."""
    _verify_localhost(request)
    return manager.get_snapshot()


@router.put("")
async def update_env_config(
    payload: EnvUpdateRequest,
    request: Request,
    _admin: AdminDep,
    manager: EnvManager = Depends(get_env_manager),
) -> dict[str, Any]:
    """Validate, backup (.env.bak), atomically write .env, and hot-reload Settings in-place."""
    _verify_localhost(request)
    try:
        result = manager.update_env(
            updates=payload.updates,
            custom_vars=payload.custom_vars,
            clear_keys=payload.clear_keys,
            delete_keys=payload.delete_keys,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc
    return {
        "status": "ok",
        **result,
    }


@router.post("/reload")
async def reload_env_config(
    request: Request,
    _admin: AdminDep,
    manager: EnvManager = Depends(get_env_manager),
) -> dict[str, Any]:
    """Reload .env from disk into os.environ + live Settings and refresh provider caches."""
    _verify_localhost(request)
    result = manager.reload_env()
    return {
        "status": "ok",
        **result,
    }
