"""
Context-scoped fallback notification helper for local-first AI providers (LLM, STT, TTS).
Allows any provider to report when a local model fails and falls back to a cloud/paid model.
"""

from __future__ import annotations

import contextvars
import logging
from typing import Awaitable, Callable

logger = logging.getLogger(__name__)

FallbackCallback = Callable[[dict], Awaitable[None]]
_fallback_cb: contextvars.ContextVar[FallbackCallback | None] = contextvars.ContextVar(
    "nexus_fallback_callback", default=None
)


def set_fallback_callback(cb: FallbackCallback | None) -> contextvars.Token:
    """Bind an async callback to receive fallback events in the current task context."""
    return _fallback_cb.set(cb)


def reset_fallback_callback(token: contextvars.Token) -> None:
    """Restore the previous fallback callback."""
    _fallback_cb.reset(token)


def _clean_fallback_reason(reason: str) -> str:
    raw = str(reason or "unavailable").strip().splitlines()[0]
    low = raw.lower()
    if "413" in low or "request too large" in low or "tokens per minute" in low:
        return "prompt exceeded model token limit"
    if "all connection attempts failed" in low or "connection refused" in low:
        return "local server offline"
    if "timed out" in low or "timeout" in low:
        return "request timed out"
    if "{" in raw:
        raw = raw.split("{", 1)[0].strip().rstrip(":")
    return (raw or "provider unavailable")[:140]


async def emit_fallback_notice(
    *,
    kind: str,
    local_model: str,
    reason: str,
    fallback_model: str,
    is_paid: bool = True,
) -> None:
    """Emit a transparent user-facing notice when falling back from a local model."""
    short_reason = _clean_fallback_reason(reason)
    tier = "paid" if is_paid else "cloud"
    is_local = any(p in str(local_model).lower() for p in ("ollama", "whisper", "kokoro", "local"))
    origin = "Local" if is_local else "Primary"
    message = (
        f"{origin} {kind.upper()} model '{local_model}' unavailable ({short_reason}). "
        f"Switched to {tier} '{fallback_model}'."
    )
    payload = {
        "type": "nexus.model.fallback",
        "kind": kind,
        "local_model": local_model,
        "reason": short_reason,
        "fallback_model": fallback_model,
        "is_paid": is_paid,
        "message": message,
    }
    cb = _fallback_cb.get()
    if cb is not None:
        try:
            await cb(payload)
        except Exception as exc:
            logger.debug("Fallback callback failed: %s", exc)
