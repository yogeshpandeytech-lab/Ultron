"""See and stop work handed to Claude Code (claude.delegate)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.api.deps import AdminDep
from app.nexus.application.claude_runner import get_claude_runner

router = APIRouter(prefix="/claude", tags=["Claude Hand-off"])


@router.get("/status")
async def claude_status(_admin: AdminDep) -> dict[str, Any]:
    runner = get_claude_runner()
    return {
        "cli_installed": runner.find_cli() is not None,
        "allowed_folders": [str(p) for p in runner._allowed],
        "max_turns": runner._max_turns,
    }


@router.get("/runs")
async def list_claude_runs(_admin: AdminDep) -> list[dict[str, Any]]:
    return get_claude_runner().list_runs()


@router.post("/runs/{run_id}/cancel")
async def cancel_claude_run(run_id: str, _admin: AdminDep) -> dict[str, Any]:
    if not get_claude_runner().cancel(run_id):
        raise HTTPException(status_code=404, detail="No running Claude task with that id.")
    return {"cancelled": True, "id": run_id}
