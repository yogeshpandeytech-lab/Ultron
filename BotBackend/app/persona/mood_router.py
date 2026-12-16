from __future__ import annotations

from typing import Final

from app.persona.models import PersonaMood

# Explicit mapping from the 7 Ekman labels produced by emotion_service to PersonaMood & roast caps
EMOTION_MOOD_MAP: Final[dict[str, tuple[PersonaMood, int | None]]] = {
    # emotion_label: (target_mood, max_allowed_roast_level)
    "anger": (PersonaMood.CALM, 0),         # de-escalate immediately, no teasing or roasting
    "disgust": (PersonaMood.CAUTIOUS, 1),   # cautious assistance, light banter only
    "fear": (PersonaMood.SUPPORTIVE, 0),    # supportive reassurance, zero roasting
    "joy": (PersonaMood.EXCITED, None),     # shared excitement, normal roast allowed
    "neutral": (PersonaMood.WITTY, None),   # default witty companion
    "sadness": (PersonaMood.SUPPORTIVE, 0), # empathetic support, zero roasting
    "surprise": (PersonaMood.WITTY, None),  # alert, playful reaction
}


def route_mood_from_emotion(
    emotion_label: str,
    base_roast_level: int = 1,
) -> tuple[PersonaMood, int]:
    """
    Given an emotion label from the emotion classification service,
    returns the modulated PersonaMood and adjusted roast level.
    """
    key = str(emotion_label or "neutral").strip().lower()
    mood, roast_cap = EMOTION_MOOD_MAP.get(key, (PersonaMood.WITTY, None))

    effective_roast = base_roast_level
    if roast_cap is not None:
        effective_roast = min(effective_roast, roast_cap)

    return mood, effective_roast
