from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field


class NexusCommandRequested(BaseModel):

    type: Literal[
        "nexus.command.requested"
    ] = "nexus.command.requested"

    command_id: UUID

    user_id: str

    action: str

    parameters: dict[str, Any] = Field(
        default_factory=dict
    )

    requires_confirmation: bool

    requires_screenshot: bool


class NexusCommandResult(BaseModel):

    type: Literal[
        "nexus.command.result"
    ] = "nexus.command.result"

    command_id: UUID

    success: bool

    data: Any | None = None

    error: str | None = None

    screenshot_before: str | None = None

    screenshot_after: str | None = None


class NexusCommandProgress(BaseModel):

    type: Literal[
        "nexus.command.progress"
    ] = "nexus.command.progress"

    command_id: UUID

    stage: str

    message: str | None = None