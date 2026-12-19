"""Clean-up helpers for raw LLM text: hidden-reasoning removal and tolerant JSON extraction."""

from __future__ import annotations

import json
import re
from typing import Any

_THINK_BLOCK_RE = re.compile(r"<think(?:ing)?>.*?</think(?:ing)?>", re.DOTALL | re.IGNORECASE)
_THINK_TAIL_RE = re.compile(r"^.*?</think(?:ing)?>", re.DOTALL | re.IGNORECASE)
# Some free models print their scratchpad as plain text instead of an answer.
_REASONING_LEAK_RE = re.compile(
    r"^\W*(?:here(?:'|’)?s\s+(?:a|my)\s+thinking\s+process|(?:my\s+)?thinking\s+process\s*:|"
    r"(?:1\.\s*)?\W*analyze\s+(?:the\s+)?user(?:'s)?\s+(?:input|request|query)\b|<think(?:ing)?>)",
    re.IGNORECASE,
)


def strip_reasoning(text: str | None) -> str:
    """Remove <think> blocks, including one whose opening tag was cut off."""
    out = _THINK_BLOCK_RE.sub("", text or "")
    if "</think" in out.lower():
        out = _THINK_TAIL_RE.sub("", out, count=1)
    return out.strip()


def is_reasoning_leak(text: str | None) -> bool:
    """True when the reply is the model's scratchpad, not an answer."""
    return bool(_REASONING_LEAK_RE.match((text or "").strip()))


def extract_json_object(text: str | None, *, required_key: str | None = None) -> dict[str, Any] | None:
    """Return the JSON object in `text`, ignoring prose and markdown fences around it.

    Models often restate the schema before the real reply, so the last match wins.
    """
    clean = strip_reasoning(text)
    decoder = json.JSONDecoder()
    found: dict[str, Any] | None = None
    pos = clean.find("{")
    while pos != -1:
        try:
            value, end = decoder.raw_decode(clean, pos)
        except json.JSONDecodeError:
            pos = clean.find("{", pos + 1)
            continue
        if isinstance(value, dict) and (required_key is None or required_key in value):
            found = value
        pos = clean.find("{", end)
    return found
