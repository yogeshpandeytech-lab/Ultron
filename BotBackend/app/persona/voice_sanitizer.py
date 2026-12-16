from __future__ import annotations

import re

# Match URLs (http, https, www)
RE_URL = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)

# Match Markdown syntax symbols (*, _, #, `, ~, [, ], (, ), >, |, etc.)
RE_MARKDOWN = re.compile(r"[*_#`~\[\]\(\)>|]+", re.UNICODE)

# Match Unicode emoji ranges
RE_EMOJI = re.compile(
    r"[\U00010000-\U0010ffff\u2600-\u27bf\u2300-\u23ff\u2b50\u2b55\u200d\ufe0f]",
    re.UNICODE,
)


def prepare_tts_text(text: str, max_sentences: int = 2) -> str:
    """
    Sanitizes and shortens text for Text-to-Speech (TTS) synthesis:
    1. Maximum 2 short sentences.
    2. Zero emojis.
    3. Zero URLs.
    4. Cleans raw markdown artifacts.
    5. Zero extra LLM calls (deterministic regex & splitting).
    """
    if not text:
        return ""

    # 1. Strip URLs
    clean = RE_URL.sub("", text)

    # 2. Strip emojis
    clean = RE_EMOJI.sub("", clean)

    # 3. Strip markdown syntax
    clean = RE_MARKDOWN.sub(" ", clean)

    # 4. Collapse spaces
    clean = re.sub(r"\s+", " ", clean).strip()

    if not clean:
        return ""

    # 5. Split into sentences on sentence-ending punctuation (.!?)
    raw_sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", clean) if s.strip()]

    if not raw_sentences:
        return clean[:150]

    selected = raw_sentences[:max_sentences]
    result = " ".join(selected)

    return result

