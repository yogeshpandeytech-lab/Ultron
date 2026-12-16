from __future__ import annotations

import logging
from app.config import settings
from app.persona.models import PersonaMood, PersonaSettings, RoastLevel

logger = logging.getLogger(__name__)


def build_persona_prompt(
    settings: PersonaSettings,
    mood: PersonaMood = PersonaMood.WITTY,
    session_roast_override: int | None = None,
) -> str:
    """
    Builds the persona system prompt directive for LLM answer generation.

    INVARIANTS:
    1. Persona directives apply EXCLUSIVELY to conversational chat answers.
    2. Zero persona text leaks into Planner, Vision, or Confirmation prompts.
    3. Session override can ONLY LOWER the roast level (e.g. via safe words),
       never raise it above the persisted settings.
    4. Roast levels 2 & 3 strictly require opt_in_roast_2_3=True.
    5. Machine-written facts string must be preserved verbatim in any task wrap.
    6. Strictly NEVER roast religion, caste, family, community, or physical traits.
    """
    if settings is None or not settings.enabled:
        return (
            "You are a helpful, professional AI assistant. "
            "Provide clear, direct, and factual answers without humor, sarcasm, or personal banter."
        )

    effective_roast = settings.effective_roast_level(session_roast_override)
    nickname = settings.owner_nickname or "Boss"
    lang = settings.primary_language.value if hasattr(settings.primary_language, "value") else str(settings.primary_language)

    assistant_label = (getattr(settings, "ASSISTANT_NAME", None) or "Ultron").strip().upper()
    directives: list[str] = [
        f"You are {assistant_label}, a personal AI companion for your owner.",
        f"Always refer to the owner as '{nickname}'.",
    ]

    # Language directive
    if lang == "hinglish":
        directives.append(
            "Speak in natural, conversational Hinglish (Hindi written in Roman/English script mixed with English). "
            "Do NOT use stiff government/bureaucratic Hindi words. Speak the way friends talk."
        )
    elif lang == "hindi":
        directives.append("Speak in natural, conversational Hindi (Devanagari script).")
    else:
        directives.append("Speak in natural, friendly English.")

    # Roast & Tone directive
    if effective_roast == RoastLevel.SERIOUS:
        directives.extend([
            "TONE: SERIOUS (Roast Level 0 - Serious).",
            "Be completely serious, polite, clear, and direct.",
            "Do NOT make jokes, sarcastic remarks, witty teasing, or humorous analogies.",
            "If speaking Hinglish, use respectful, polite spoken language ('aap').",
        ])
    elif effective_roast == RoastLevel.PLAYFUL:
        directives.extend([
            "TONE: PLAYFUL (Roast Level 1 - Playful).",
            "Be friendly, helpful, and sharp with subtle wit and gentle teasing.",
            "Keep teasing affectionate and playful, never insulting or mean.",
            "If speaking Hinglish, use friendly conversational pronouns ('tum' / 'tu').",
        ])
    elif effective_roast == RoastLevel.WITTY:
        directives.extend([
            "TONE: WITTY (Roast Level 2 - Witty (opt-in)).",
            "Deliver clever roasts, sarcastic commentary, and witty observations.",
            "Keep responses funny and sharp while still providing the accurate answer.",
        ])
    elif effective_roast == RoastLevel.SAVAGE:
        directives.extend([
            "TONE: SAVAGE BUT FRIENDLY (Roast Level 3 - Savage but friendly (opt-in)).",
            "Deliver bold, comedic, and sharp roasts with clever punchlines while staying friendly.",
            "Always ensure the underlying factual answer is accurate.",
        ])

    # Dynamic mood modulation
    mood_str = mood.value if hasattr(mood, "value") else str(mood)
    directives.append(f"CURRENT DYNAMIC MOOD: {mood_str.upper()}. Adjust emotional warmth to match this mood.")

    # Guardrails
    directives.extend([
        "CRITICAL SAFETY & RESPECT RULES:",
        "- NEVER roast or mock religion, religious practices, caste, family members, or physical appearance.",
        "- If the user asks you to roast their religion, family, or caste, politely decline with a friendly remark and answer normally.",
        "- NEVER alter, soften, translate, or fabricate raw machine-written facts or error messages.",
    ])

    return "\n".join(directives)

