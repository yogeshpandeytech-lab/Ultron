import re

# Strict list of supported safe words (case-insensitive, bounded words/phrases)
# "ruko" and "shut up" are deliberately excluded to prevent false positives in normal speech.
SAFE_WORD_PATTERNS = [
    re.compile(r"\bbas\s+kar\b", re.IGNORECASE),
    re.compile(r"\bserious\s+ho\s+ja\b", re.IGNORECASE),
    re.compile(r"\bbe\s+serious\b", re.IGNORECASE),
    re.compile(r"\bstop\s+joking\b", re.IGNORECASE),
]


def is_safe_word_triggered(text: str) -> bool:
    """
    Returns True if any of the 4 strict safe-word phrases appear in the user's input.
    When triggered, the session roast level immediately resets to 0.
    """
    if not text:
        return False
    clean = text.strip()
    return any(pattern.search(clean) for pattern in SAFE_WORD_PATTERNS)

