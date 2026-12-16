"""Loopback Admin API for A2A Specialist Swarm & Zero-Trust AI Governor."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import AdminDep
from app.nexus.application.a2a_swarm import (
    A2AAgentCard,
    A2AAgentRegistry,
    SwarmCoordinator,
    get_a2a_registry,
)
from app.services.ai_governor import AIGovernor, get_ai_governor

router = APIRouter(prefix="/admin", tags=["Admin Swarm & Governor"])

LOOPBACK_CLIENT_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}


def _verify_localhost(request: Request) -> None:
    """Strictly restrict Swarm & Governor controls to local loopback requests."""
    client_host = request.client.host if request.client else ""
    if client_host not in LOOPBACK_CLIENT_HOSTS:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Swarm and AI Governor management is strictly restricted to local loopback (localhost).",
        )


class SwarmAgentsUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agents: list[A2AAgentCard] = Field(default_factory=list)


class SwarmRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    goal: str = Field(..., min_length=1, max_length=4000)


class GovernorPolicyUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    daily_budget_usd: float | None = Field(default=None, ge=0.0)
    privacy_mode: Literal["balanced", "local_only"] | None = None


class GovernorHaltRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=512)


@router.get("/swarm/agents")
async def get_swarm_agents(
    request: Request,
    _admin: AdminDep,
    registry: A2AAgentRegistry = Depends(get_a2a_registry),
    governor: AIGovernor = Depends(get_ai_governor),
) -> dict[str, Any]:
    """Return configured A2A specialist capability cards and Zero-Trust AI Governor status."""
    _verify_localhost(request)
    return {
        "agents": registry.list_agents(),
        "governor": governor.get_status(),
    }


@router.put("/swarm/agents")
async def put_swarm_agents(
    payload: SwarmAgentsUpdateRequest,
    request: Request,
    _admin: AdminDep,
    registry: A2AAgentRegistry = Depends(get_a2a_registry),
    governor: AIGovernor = Depends(get_ai_governor),
) -> dict[str, Any]:
    """Save or update A2A specialist capability cards."""
    _verify_localhost(request)
    try:
        agents = registry.save_agents(payload.agents)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "agents": agents,
        "governor": governor.get_status(),
    }


@router.post("/swarm/run")
async def run_swarm(
    payload: SwarmRunRequest,
    request: Request,
    _admin: AdminDep,
    registry: A2AAgentRegistry = Depends(get_a2a_registry),
    governor: AIGovernor = Depends(get_ai_governor),
) -> dict[str, Any]:
    """Decompose and execute a goal across the A2A specialist swarm under Governor controls."""
    _verify_localhost(request)
    coordinator = SwarmCoordinator(registry=registry, governor=governor)
    return await coordinator.execute_swarm(payload.goal)


@router.put("/governor/policy")
async def update_governor_policy(
    payload: GovernorPolicyUpdateRequest,
    request: Request,
    _admin: AdminDep,
    governor: AIGovernor = Depends(get_ai_governor),
) -> dict[str, Any]:
    """Update Zero-Trust AI Governor daily budget and/or privacy mode."""
    _verify_localhost(request)
    try:
        return governor.update_policy(
            daily_budget_usd=payload.daily_budget_usd,
            privacy_mode=payload.privacy_mode,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/governor/halt")
async def halt_governor(
    request: Request,
    _admin: AdminDep,
    payload: GovernorHaltRequest | None = Body(default=None),
    governor: AIGovernor = Depends(get_ai_governor),
) -> dict[str, Any]:
    """Activate the Global AI Kill-Switch, halting all new delegations."""
    _verify_localhost(request)
    return governor.halt_all(reason=payload.reason if payload is not None else None)


@router.post("/governor/resume")
async def resume_governor(
    request: Request,
    _admin: AdminDep,
    governor: AIGovernor = Depends(get_ai_governor),
) -> dict[str, Any]:
    """Resume AI delegations after a Global AI Kill-Switch halt."""
    _verify_localhost(request)
    return governor.resume_all()
