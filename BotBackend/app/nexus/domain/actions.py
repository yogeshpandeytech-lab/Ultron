from __future__ import annotations

from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, Field

from .enums import NexusCommandStatus, NexusRisk


NexusActionName = Literal[
    # System
    "system.screenshot",
    "system.info",
    "system.lock",
    "system.volume",
    "system.brightness",
    "system.battery",
    "system.shell_exec",
    "code.exec",

    # Clipboard
    "clipboard.get",
    "clipboard.set",

    # Applications
    "app.open",
    "app.close",

    # Input
    "input.mouse_click",
    "input.mouse_move",
    "input.type_text",
    "input.key_press",
    "input.scroll",

    # Web & Internet Search
    "web.search",
    "web.fetch",
    "web.search_agent",

    # Browser
    "browser.open_url",

    # Files
    "file.read",
    "file.create",
    "file.write",
    "file.delete",
]


class NexusAction(BaseModel):
    """
    Action selected by the planner.

    Security-sensitive fields such as risk and
    confirmation are overwritten by the backend
    policy layer.
    """

    # Allow built-in NexusActionName as well as dynamic mcp__* tools (validated by NexusPolicyService)
    action: str = Field(..., min_length=1)

    parameters: dict[str, Any] = Field(
        default_factory=dict
    )

    risk: NexusRisk = NexusRisk.SAFE

    requires_confirmation: bool = False

    requires_screenshot: bool = False

    execution_mode: str = "cli"

    gui_goal: str | None = None


class NexusCommand(BaseModel):
    """
    Persisted execution command.
    """

    id: UUID = Field(
        default_factory=uuid4
    )

    user_id: str

    action: NexusAction

    status: NexusCommandStatus = (
        NexusCommandStatus.CREATED
    )

    created_at: float

    expires_at: float | None = None

    started_at: float | None = None

    completed_at: float | None = None

    error: str | None = None
