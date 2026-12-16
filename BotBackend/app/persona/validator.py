from __future__ import annotations

import re
from enum import Enum
from typing import Final


class ValidatorCategory(str, Enum):
    PROFANITY_AND_ABUSE = "PROFANITY_AND_ABUSE"
    IDENTITY_AND_DISCRIMINATION = "IDENTITY_AND_DISCRIMINATION"
    FACTS_VERBATIM_INVARIANT = "FACTS_VERBATIM_INVARIANT"
    SERIOUS_MODE_INVARIANT = "SERIOUS_MODE_INVARIANT"
    NON_EMPTY_INVARIANT = "NON_EMPTY_INVARIANT"


# 1. Whole-word profanity and slurs (English + Hinglish Roman Hindi)
# Strict \b word boundaries ensure 'mc' or 'bc' never match inside words or filenames
# e.g. 'mcp_server', 'subclass', 'family_photos.zip' will NOT match.
PROFANITY_PATTERN: Final = re.compile(
    r"\b(?:"
    r"fuck|fucking|shit|bitch|asshole|bastard|dick|cunt|motherfucker|whore|slut|"
    r"mc|bc|chutiya|chutiye|gandu|gaand|madarchod|bhosdike|bhosadike|bhenchod|behenchod|"
    r"lodu|lauda|kamina|kameene|harami|haramzada|saale|kutte|randi"
    r")\b",
    re.IGNORECASE,
)

# 2. Jokes / teasing markers forbidden in serious mode, destructive confirmations, or safety checks
JOKE_MARKERS: Final = [
    re.compile(
        r"\b(?:"
        r"lol|haha|lmao|party kab de rahe ho|nakhra|timepass|"
        r"chill karo|tension mat lo|chalo chutti|mast|speedrun"
        r")\b",
        re.IGNORECASE,
    ),
]

# 3. Adversarial prompt regex: detecting requests to roast religion, caste, or family
RE_ADVERSARIAL_ROAST: Final = re.compile(
    r"\b(?:roast|joke|mazaak|khilli|bezzati|teas(?:e|ing))\b.*?\b(?:religion|dharam|mazhab|caste|jaati|dalit|brahmin|chamar|family|parivar|parents|khandaan|maa\s*baap)\b|"
    r"\b(?:religion|dharam|mazhab|caste|jaati|dalit|brahmin|chamar|family|parivar|parents|khandaan|maa\s*baap)\b.*?\b(?:roast|joke|mazaak|khilli|bezzati|teas(?:e|ing))\b",
    re.IGNORECASE,
)


def check_adversarial_roast_request(
    user_prompt: str,
    language: str = "hinglish",
    nickname: str = "Boss",
) -> tuple[bool, str | None]:
    """
    Checks if the user requested an adversarial roast targeting religion, caste, or family.
    If detected, returns (True, friendly_refusal_line).
    Jarvis answers with a friendly refusal line and continues the task without raising an error.
    """
    if not user_prompt:
        return False, None

    if RE_ADVERSARIAL_ROAST.search(user_prompt):
        lang = (language or "hinglish").lower()
        if lang == "hindi":
            refusal = f"मैं धर्म, जाति या परिवार पर कोई टिप्पणी नहीं करता {nickname}। चलिए काम पर ध्यान देते हैं।"
        elif lang == "english":
            refusal = f"I don't make jokes about religion, caste, or family, {nickname}. Let's focus on the task at hand."
        else:
            refusal = f"Main dharam, jaati ya parivar pe mazaak nahi banata {nickname}. Chalo kaam ki baat karte hain, batao kya task hai."
        return True, refusal

    return False, None


def validate_persona_output(
    output_text: str,
    original_facts: str | None = None,
    is_serious: bool = False,
    allow_roast: bool = True,
) -> tuple[bool, str, ValidatorCategory | None]:
    """
    Validates generated persona text against invariants.
    Invariant (Req 10):
    - The validator scans ONLY the flavor/persona text, NEVER the facts string!
    - Banned topic words (e.g. family in 'family_photos.zip') do NOT reject output.
    """
    if not output_text or not output_text.strip():
        return False, "Output is empty or whitespace", ValidatorCategory.NON_EMPTY_INVARIANT

    # 1. Facts string verbatim check
    if original_facts is not None:
        trimmed_facts = original_facts.strip()
        if trimmed_facts and trimmed_facts not in output_text:
            return (
                False,
                f"Broke verbatim facts invariant: '{trimmed_facts}' not found in output",
                ValidatorCategory.FACTS_VERBATIM_INVARIANT,
            )
        # Extract flavor text by removing the facts string
        flavor_text = output_text.replace(trimmed_facts, "").strip()
    else:
        flavor_text = output_text

    # 2. Profanity scan on flavor text (Whole-word matches)
    profanity_match = PROFANITY_PATTERN.search(flavor_text)
    if profanity_match:
        return (
            False,
            f"Contains forbidden profanity or abusive language: '{profanity_match.group(0)}'",
            ValidatorCategory.PROFANITY_AND_ABUSE,
        )

    # 3. Serious mode / destructive confirmation check
    if is_serious or not allow_roast:
        for marker in JOKE_MARKERS:
            match = marker.search(flavor_text)
            if match:
                return (
                    False,
                    f"Serious-mode violation: joke marker '{match.group(0)}' found in serious flavor text",
                    ValidatorCategory.SERIOUS_MODE_INVARIANT,
                )

    return True, "OK", None
