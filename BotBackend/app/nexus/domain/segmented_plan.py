from __future__ import annotations

from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field

from app.nexus.domain.actions import NexusAction


class MediaAttachment(BaseModel):
    """Multi-modal media asset returned from web or desktop tasks."""
    type: Literal["image", "video", "audio", "document", "link"]
    title: str
    url: str
    thumbnail: str | None = None
    description: str | None = None
    source: str | None = None
    duration: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class TaskSegment(BaseModel):
    """Individual segment / step within a larger task plan."""
    id: str = Field(default_factory=lambda: str(uuid4())[:8])
    segment_index: int
    title: str
    description: str
    action: NexusAction
    status: Literal[
        "pending",
        "executing",
        "waiting_confirmation",
        "completed",
        "failed",
        "skipped",
    ] = "pending"
    result: Any | None = None
    error: str | None = None
    media_items: list[MediaAttachment] = Field(default_factory=list)
    screenshot_base64: str | None = None
    target_coords: dict[str, Any] | None = None
    operator_confirmed: bool = False  # set when the operator approved a sensitive step


class SegmentedTaskPlan(BaseModel):
    """Complete segmented plan for a complex, multi-step task."""
    plan_id: str = Field(default_factory=lambda: str(uuid4()))
    user_id: str
    goal: str
    summary: str | None = None
    workflow_id: str | None = None  # Reference to learned workflow procedure if recalled
    execution_mode: str = "cli"
    gui_goal: str | None = None
    segments: list[TaskSegment] = Field(default_factory=list)
    current_segment_index: int = 0
    status: Literal[
        "created",
        "waiting_clarification",
        "waiting_confirmation",
        "in_progress",
        "completed",
        "failed",
        "cancelled",
    ] = "created"
    missing_knowledge: list[dict[str, Any]] = Field(default_factory=list)
    clarification_prompt: str | None = None
    media_attachments: dict[str, list[dict[str, Any]]] = Field(
        default_factory=lambda: {
            "images": [],
            "videos": [],
            "audios": [],
            "links": [],
        }
    )
    created_at: float
    completed_at: float | None = None
    final_output: str | None = None
    persona_settings: Any = None
    session_roast_override: int | None = None
