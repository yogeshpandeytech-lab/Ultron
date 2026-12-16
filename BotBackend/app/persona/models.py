from __future__ import annotations

import re
from enum import Enum

from pydantic import BaseModel, Field, field_validator


class RoastLevel(int, Enum):
    SERIOUS = 0
    PLAYFUL = 1
    WITTY = 2
    SAVAGE = 3

    # Aliases for backwards compatibility
    LIGHT = 1
    MEDIUM = 2
    SHARP = 3


ROAST_LEVEL_LABELS: dict[int, str] = {
    0: "Serious",
    1: "Playful",
    2: "Witty (opt-in)",
    3: "Savage but friendly (opt-in)",
}


class PersonaLanguage(str, Enum):
    HINGLISH = "hinglish"
    ENGLISH = "english"
    HINDI = "hindi"


class PersonaMood(str, Enum):
    WITTY = "witty"
    FOCUSED = "focused"
    CALM = "calm"
    SUPPORTIVE = "supportive"
    CAUTIOUS = "cautious"
    EXCITED = "excited"


RE_SAFE_NICKNAME = re.compile(r"^[a-zA-Z0-9 ]{1,32}$")


class PersonaSettings(BaseModel):
    enabled: bool = True
    roast_level: int = Field(default=1, ge=0, le=3)
    opt_in_roast_2_3: bool = False
    primary_language: PersonaLanguage = PersonaLanguage.HINGLISH
    banter_while_working: bool = True
    owner_nickname: str = Field(default="Boss", max_length=32)

    @field_validator("owner_nickname")
    @classmethod
    def validate_nickname(cls, v: str) -> str:
        trimmed = v.strip()
        if not trimmed:
            return "Boss"
        if not RE_SAFE_NICKNAME.match(trimmed):
            raise ValueError(
                "owner_nickname must be 1-32 alphanumeric characters and spaces only; prompt injection text is forbidden"
            )
        return trimmed

    def effective_roast_level(self, session_roast_override: int | None = None) -> int:
        """
        Calculates the active roast level.
        Invariant: session override from chat/voice can ONLY LOWER roast level (via safe words),
        never raise it above the persisted setting configured in Settings UI.
        Roast level 2 & 3 strictly require opt_in_roast_2_3=True.
        """
        if not self.enabled:
            return 0
        level = self.roast_level
        if session_roast_override is not None:
            # Can only downgrade / lower from chat/voice, never raise
            level = min(level, session_roast_override)
        if level > 1 and not self.opt_in_roast_2_3:
            return 1
        return max(0, min(3, level))
