"""Admin API for dynamic multi-model priority & fallback chains (ULT-103)."""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import AdminDep
from app.services.engine_warmup_service import get_engine_warmup_service
from app.services.model_router_service import (
    ModelChainEntry,
    ModelRouterService,
    get_model_router_service,
)

router = APIRouter(prefix="/admin/models", tags=["Admin Models"])

# Listing every provider's models takes about seven seconds, so opening the page reuses a recent answer.
_DISCOVERY_REUSE_SECONDS = 120.0
_last_discovery: tuple[float, dict[str, Any]] | None = None

LOOPBACK_CLIENT_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}


def _verify_localhost(request: Request) -> None:
    """Strictly restrict model routing configuration to local loopback requests."""
    client_host = request.client.host if request.client else ""
    if client_host not in LOOPBACK_CLIENT_HOSTS:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Model routing management is strictly restricted to local loopback (localhost).",
        )


class ModelConfigUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chains: dict[str, list[ModelChainEntry]] | None = None
    pipelines: dict[str, list[ModelChainEntry]] | None = None


class ModelProbeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pipeline: str = "chat"
    provider: str = Field(..., min_length=1)
    model: str = Field(..., min_length=1)
    base_url: str | None = None
    api_key_env: str | None = None
    timeout_seconds: float | None = Field(default=None, gt=0.0, le=600.0)


@router.get("/config")
async def get_models_config(
    request: Request,
    _admin: AdminDep,
    router_svc: ModelRouterService = Depends(get_model_router_service),
) -> dict[str, Any]:
    """Return all 6 ordered capability chains plus supported providers."""
    _verify_localhost(request)
    return router_svc.get_config()


@router.put("/config")
async def update_models_config(
    payload: ModelConfigUpdateRequest,
    request: Request,
    _admin: AdminDep,
    router_svc: ModelRouterService = Depends(get_model_router_service),
) -> dict[str, Any]:
    """Validate, atomically persist, and sync model priority chains."""
    _verify_localhost(request)
    try:
        source_chains = payload.chains if payload.chains is not None else payload.pipelines
        if not source_chains:
            raise ValueError("chains (or pipelines) must be a non-empty mapping.")
        raw_chains = {
            pipeline: [entry.model_dump(exclude={"local"}) for entry in entries]
            for pipeline, entries in source_chains.items()
        }
        updated = router_svc.update_config(raw_chains)
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc
    return {
        "status": "ok",
        **updated,
    }


@router.get("/discover")
async def discover_models(
    request: Request,
    _admin: AdminDep,
    router_svc: ModelRouterService = Depends(get_model_router_service),
    refresh: bool = True,
) -> dict[str, Any]:
    """Discover installed local Ollama models/capabilities and configured cloud models."""
    global _last_discovery
    _verify_localhost(request)
    if not refresh and _last_discovery and time.monotonic() - _last_discovery[0] < _DISCOVERY_REUSE_SECONDS:
        return _last_discovery[1]
    found = await router_svc.discover_models()
    _last_discovery = (time.monotonic(), found)
    return found


@router.post("/test")
async def test_model_entry(
    payload: ModelProbeRequest,
    request: Request,
    _admin: AdminDep,
    router_svc: ModelRouterService = Depends(get_model_router_service),
) -> dict[str, Any]:
    """Probe a single model entry and return {ok, latency_ms, error?}."""
    _verify_localhost(request)
    try:
        return await router_svc.test_model(
            pipeline=payload.pipeline,
            provider=payload.provider,
            model=payload.model,
            base_url=payload.base_url,
            api_key_env=payload.api_key_env,
            timeout_seconds=payload.timeout_seconds,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc


@router.get("/warmup")
async def get_models_warmup_status(
    request: Request,
    _admin: AdminDep,
) -> dict[str, Any]:
    """Return sequential engine warmup pipeline snapshot."""
    _verify_localhost(request)
    return get_engine_warmup_service().get_snapshot()


@router.post("/warmup/trigger")
async def trigger_models_warmup(
    request: Request,
    _admin: AdminDep,
) -> dict[str, Any]:
    """Start (or return active) sequential engine warmup pipeline."""
    _verify_localhost(request)
    svc = get_engine_warmup_service()
    svc.start_background_warmup()
    return svc.get_snapshot()
