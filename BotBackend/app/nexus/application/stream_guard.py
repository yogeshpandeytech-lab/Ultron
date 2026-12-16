"""StreamGuard and incremental line-by-line action parser.

Reverse-engineered from Freefall's ``brain/stream_guard.py`` and
``commands.py``:
- Deduplicates overlapping or repeated stream chunks (attempt + offset).
- Buffers and drains out-of-order chunks cleanly without drops.
- Parses streamed lines incrementally as soon as each newline arrives.
- Prevents double-execution on retried streams (fast-forwarding past already
  executed lines, and aborting if a retry diverges after a mutating action).
"""

from __future__ import annotations

import inspect
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

MUTATING_VERBS = frozenset({
    "click",
    "double",
    "drag",
    "type",
    "press",
    "hold",
    "scroll",
    "open",
    "copy",
    "shell",
    "el_press",
    "el_type",
    "el_focus",
})

_BULLET_PREFIX = re.compile(r"^\s*(?:[-*]|\d+[.)])\s+")
_CALL_SYNTAX = re.compile(r"^([a-zA-Z_][a-zA-Z0-9_]*)\((.*)\)$")


@dataclass(frozen=True)
class StreamChunk:
    attempt: int
    offset: int
    text: str


@dataclass
class StreamGuardStats:
    chunks_accepted: int = 0
    chunks_deduped: int = 0
    chunks_reordered: int = 0
    lines_executed: int = 0
    lines_fast_forwarded: int = 0
    diverged: bool = False
    diverged_reason: str = ""


def normalize_stream_line(raw: str) -> str:
    """Strip outer list markers, inline backticks, and extra whitespace."""
    line = (raw or "").strip()
    if not line or line.startswith("```"):
        return ""
    line = _BULLET_PREFIX.sub("", line).strip()
    if line.startswith("`") and line.endswith("`") and len(line) >= 2:
        line = line[1:-1].strip()
    return line


def parse_stream_command(line: str) -> dict[str, Any] | None:
    """Parse one normalized command line (either DSL verb or JSON object)."""
    norm = normalize_stream_line(line)
    if not norm:
        return None
    if norm.startswith("{") and norm.endswith("}"):
        try:
            obj = json.loads(norm)
            if isinstance(obj, dict) and (obj.get("action") or obj.get("done") is not None):
                return {"kind": "json", "payload": obj, "raw": norm}
        except Exception:
            pass

    call_match = _CALL_SYNTAX.match(norm)
    if call_match:
        verb = call_match.group(1).lower()
        args_str = call_match.group(2).replace(",", " ").strip()
    else:
        parts = norm.split(None, 1)
        verb = parts[0].lower()
        args_str = parts[1].strip() if len(parts) > 1 else ""

    return {
        "kind": "dsl",
        "verb": verb,
        "args": args_str,
        "mutating": verb in MUTATING_VERBS,
        "raw": norm,
    }


def is_line_mutating(line: str) -> bool:
    parsed = parse_stream_command(line)
    if not parsed:
        return False
    if parsed["kind"] == "json":
        act = str(parsed["payload"].get("action") or "").lower()
        if not act:
            return False
        return not (act.startswith("screen.") or act == "system.info" or act == "wait")
    return bool(parsed.get("mutating"))


class IncrementalLineParser:
    """Buffers streamed text deltas and yields complete trimmed command lines."""

    def __init__(self) -> None:
        self._buf: str = ""
        self._in_fence: bool = False
        self.lines: list[str] = []

    def feed(self, text: str) -> list[str]:
        if not text:
            return []
        self._buf += text
        emitted: list[str] = []
        while "\n" in self._buf:
            raw_line, self._buf = self._buf.split("\n", 1)
            stripped = raw_line.strip()
            if stripped.startswith("```"):
                self._in_fence = not self._in_fence
                continue
            norm = normalize_stream_line(stripped)
            if norm:
                self.lines.append(norm)
                emitted.append(norm)
        return emitted

    def flush(self) -> list[str]:
        tail = normalize_stream_line(self._buf)
        self._buf = ""
        if tail:
            self.lines.append(tail)
            return [tail]
        return []


@dataclass
class StreamGuard:
    """Ordered, idempotent line-by-line executor across retried LLM streams."""

    on_line: Callable[[str], Awaitable[bool] | bool]
    is_mutating: Callable[[str], bool] = is_line_mutating
    attempt: int = 1
    cursor: int = 0
    _pending: dict[int, str] = field(default_factory=dict)
    _parser: IncrementalLineParser = field(default_factory=IncrementalLineParser)
    _executed_lines: list[str] = field(default_factory=list)
    _mutated: bool = False
    _retry_line_idx: int = 0
    _replaying: bool = False
    stopped: bool = False
    stats: StreamGuardStats = field(default_factory=StreamGuardStats)

    def _begin_retry(self, new_attempt: int) -> None:
        self.attempt = new_attempt
        self.cursor = 0
        self._pending.clear()
        self._parser = IncrementalLineParser()
        self._retry_line_idx = 0
        self._replaying = len(self._executed_lines) > 0

    async def accept(self, chunk: StreamChunk) -> list[str]:
        """Accept one stream chunk and return lines executed during this call."""
        if self.stopped:
            return []
        if chunk.attempt < self.attempt:
            self.stats.chunks_deduped += 1
            return []
        if chunk.attempt > self.attempt:
            self._begin_retry(chunk.attempt)

        text = chunk.text or ""
        offset = max(0, int(chunk.offset))
        if not text:
            return []

        if offset + len(text) <= self.cursor:
            self.stats.chunks_deduped += 1
            return []

        if offset < self.cursor:
            trim = self.cursor - offset
            text = text[trim:]
            offset = self.cursor
            self.stats.chunks_deduped += 1

        if offset > self.cursor:
            prev = self._pending.get(offset, "")
            if len(text) > len(prev):
                self._pending[offset] = text
            self.stats.chunks_reordered += 1
            return []

        self.stats.chunks_accepted += 1
        executed_now = await self._consume_and_drain(text)
        return executed_now

    async def flush(self) -> list[str]:
        """Flush trailing unterminated line at stream end."""
        if self.stopped:
            return []
        trailing = self._parser.flush()
        executed: list[str] = []
        for line in trailing:
            if await self._process_line(line):
                executed.append(line)
        return executed

    async def _consume_and_drain(self, first_text: str) -> list[str]:
        executed: list[str] = []
        text = first_text
        while text and not self.stopped:
            self.cursor += len(text)
            for line in self._parser.feed(text):
                if await self._process_line(line):
                    executed.append(line)
                if self.stopped:
                    break
            next_text = self._pending.pop(self.cursor, "")
            # Also handle partial overlap queued slightly behind cursor after advancement
            if not next_text and self._pending:
                ready_offsets = sorted(k for k in self._pending if k <= self.cursor)
                for k in ready_offsets:
                    cand = self._pending.pop(k)
                    if k + len(cand) > self.cursor:
                        next_text = cand[self.cursor - k :]
                        break
            text = next_text
        return executed

    async def _process_line(self, line: str) -> bool:
        if self._replaying and self._retry_line_idx < len(self._executed_lines):
            expected = self._executed_lines[self._retry_line_idx]
            if line == expected:
                self._retry_line_idx += 1
                self.stats.lines_fast_forwarded += 1
                if self._retry_line_idx >= len(self._executed_lines):
                    self._replaying = False
                return False
            if self._mutated:
                self.stopped = True
                self.stats.diverged = True
                self.stats.diverged_reason = (
                    f"Retry attempt {self.attempt} diverged at line {self._retry_line_idx + 1}: "
                    f"expected {expected!r}, got {line!r}"
                )
                return False
            self._replaying = False

        res = self.on_line(line)
        if inspect.isawaitable(res):
            ok = bool(await res)
        else:
            ok = bool(res)
        self._executed_lines.append(line)
        self.stats.lines_executed += 1
        if ok and self.is_mutating(line):
            self._mutated = True
        if not ok:
            self.stopped = True
        return ok
