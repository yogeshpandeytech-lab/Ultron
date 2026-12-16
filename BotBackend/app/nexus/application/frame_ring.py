"""Thread-safe rolling screen frame ring buffer & post-action effect verifier.

Reverse-engineered from Freefall's ``capture/ring.py``:
- Keeps a bounded rolling window of timestamped screen observations.
- Tracks foreground window, UIA element signature, and visual delta metadata.
- Verifies whether a dispatched GUI/background action produced a real
  screen or accessibility-tree transition (`verify_effect`).
"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any


@dataclass
class RingFrame:
    seq: int
    captured_at: float
    foreground: str = ""
    elements_sig: str = ""
    changed: bool = True
    mean_diff: float = 0.0
    image_b64: str | None = None


@dataclass
class FrameRingBuffer:
    """Bounded thread-safe ring of recent screen observations."""

    maxlen: int = 10
    _frames: deque[RingFrame] = field(init=False)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _seq: int = 0

    def __post_init__(self) -> None:
        self._frames = deque(maxlen=max(2, int(self.maxlen)))

    def push(
        self,
        *,
        image_b64: str | None = None,
        foreground: str = "",
        elements_sig: str = "",
        changed: bool = True,
        mean_diff: float = 0.0,
        captured_at: float | None = None,
    ) -> RingFrame:
        with self._lock:
            self._seq += 1
            frame = RingFrame(
                seq=self._seq,
                captured_at=time.monotonic() if captured_at is None else float(captured_at),
                foreground=(foreground or "").strip(),
                elements_sig=(elements_sig or "").strip(),
                changed=bool(changed),
                mean_diff=float(mean_diff),
                image_b64=image_b64,
            )
            self._frames.append(frame)
            return frame

    def newest(self) -> RingFrame | None:
        with self._lock:
            return self._frames[-1] if self._frames else None

    def latest(self, n: int = 1) -> list[RingFrame]:
        with self._lock:
            if n <= 0:
                return []
            return list(self._frames)[-n:]

    def changed_after(self, t: float) -> RingFrame | None:
        with self._lock:
            for frame in self._frames:
                if frame.changed and frame.captured_at > t:
                    return frame
        return None

    def verify_effect(self, action_started_at: float) -> dict[str, Any]:
        """Determine whether frames captured after `action_started_at` changed."""
        with self._lock:
            before: RingFrame | None = None
            after: list[RingFrame] = []
            for frame in self._frames:
                if frame.captured_at <= action_started_at:
                    before = frame
                else:
                    after.append(frame)

        if not after:
            return {
                "effect_observed": False,
                "frames_since": 0,
                "mean_diff": 0.0,
                "foreground": before.foreground if before else "",
                "foreground_changed": False,
            }

        newest = after[-1]
        fg_changed = bool(before and newest.foreground and newest.foreground != before.foreground)
        sig_changed = bool(before and newest.elements_sig and newest.elements_sig != before.elements_sig)
        visual_changed = any(f.changed for f in after)
        peak_diff = max(f.mean_diff for f in after)
        return {
            "effect_observed": bool(visual_changed or fg_changed or sig_changed),
            "frames_since": len(after),
            "mean_diff": peak_diff,
            "foreground": newest.foreground,
            "foreground_changed": fg_changed,
        }
