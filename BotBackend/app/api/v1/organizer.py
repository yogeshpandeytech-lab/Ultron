"""
Personal Tasks & Daily Recurrence Organizer API (ULT-109).
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field

from app.core.middleware.jwt_handler import require_role
from app.services.organizer_service import (
    OrganizerService,
    RecurrenceType,
    get_organizer_service,
)

router = APIRouter(prefix="/organizer", tags=["Organizer"])

OrganizerUserDep = Depends(require_role("user", "admin"))


class TaskCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(..., min_length=1, max_length=255)
    notes: str = Field(default="", max_length=4000)
    category: str = Field(default="general", max_length=64)
    due_date: str | None = Field(default=None, description="YYYY-MM-DD")
    due_time: str | None = Field(default=None, description="HH:MM")
    recurrence: RecurrenceType = Field(default="none")
    auto_run: bool = Field(default=False, description="ULTRON does the task by itself at its time")


class TaskUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=255)
    notes: str | None = Field(default=None, max_length=4000)
    category: str | None = Field(default=None, max_length=64)
    due_date: str | None = Field(default=None, description="YYYY-MM-DD")
    due_time: str | None = Field(default=None, description="HH:MM")
    recurrence: RecurrenceType | None = Field(default=None)
    auto_run: bool | None = Field(default=None)
    completed: bool | None = Field(default=None)
    completed_for_date: bool | None = Field(default=None)
    target_date: str | None = Field(default=None, description="YYYY-MM-DD for recurring completion")
    toggle_completion: bool = Field(default=False)


@router.get("/tasks")
async def list_tasks(
    date: str | None = Query(default=None, description="Optional YYYY-MM-DD projection date"),
    _user: dict[str, Any] = OrganizerUserDep,
    service: OrganizerService = Depends(get_organizer_service),
) -> dict[str, Any]:
    try:
        tasks = service.list_tasks(target_date=date)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    return {"tasks": tasks}


@router.post("/tasks", status_code=status.HTTP_201_CREATED)
async def create_task(
    payload: TaskCreateRequest,
    user: dict[str, Any] = OrganizerUserDep,
    service: OrganizerService = Depends(get_organizer_service),
) -> dict[str, Any]:
    try:
        task = service.create_task(
            title=payload.title,
            notes=payload.notes,
            category=payload.category,
            due_date=payload.due_date,
            due_time=payload.due_time,
            recurrence=payload.recurrence,
            user_id=user["user_id"],
            auto_run=payload.auto_run,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    return {"task": task}


@router.patch("/tasks/{task_id}")
async def update_task(
    task_id: str,
    payload: TaskUpdateRequest,
    date: str | None = Query(default=None, description="Optional YYYY-MM-DD for recurring completion"),
    user: dict[str, Any] = OrganizerUserDep,
    service: OrganizerService = Depends(get_organizer_service),
) -> dict[str, Any]:
    fields_set = payload.model_fields_set
    clear_due_date = "due_date" in fields_set and payload.due_date is None
    clear_due_time = "due_time" in fields_set and payload.due_time is None
    effective_target_date = payload.target_date if payload.target_date is not None else date
    effective_completed = (
        payload.completed if payload.completed is not None else payload.completed_for_date
    )

    try:
        task = service.update_task(
            task_id,
            title=payload.title,
            notes=payload.notes,
            category=payload.category,
            due_date=payload.due_date,
            clear_due_date=clear_due_date,
            due_time=payload.due_time,
            clear_due_time=clear_due_time,
            recurrence=payload.recurrence,
            completed=effective_completed,
            target_date=effective_target_date,
            toggle_completion=payload.toggle_completion,
        )
        if task is not None and payload.auto_run is not None:
            task = service.set_auto_run(task_id, payload.auto_run, user_id=user["user_id"])
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    return {"task": task}


@router.delete("/tasks/{task_id}")
async def delete_task(
    task_id: str,
    _user: dict[str, Any] = OrganizerUserDep,
    service: OrganizerService = Depends(get_organizer_service),
) -> dict[str, str]:
    deleted = service.delete_task(task_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    return {"status": "deleted", "id": task_id}
