"""Early pause-triggered Speech-to-Text engine (reverse-engineered from Freefall audio/early.py).

Starts local STT during a short 250ms natural speech pause BEFORE the microphone
recording ends, using an adaptive dBFS room-noise floor. If the operator stays quiet
until release/VAD-hangover, the transcript is already warm/ready. If the operator
keeps speaking, the stale early transcript is safely discarded.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
import math
import struct
import time

SILENCE_DBFS = -45.0
WINDOW_MS = 30


def rms_dbfs(pcm_s16le: bytes) -> float:
    """Compute RMS loudness in dBFS for 16-bit little-endian mono PCM audio."""
    n = len(pcm_s16le) // 2
    if n <= 0:
        return -96.0
    samples = struct.unpack(f"<{n}h", pcm_s16le[: n * 2])
    mean_sq = sum(s * s for s in samples) / n
    if mean_sq <= 0:
        return -96.0
    rms = math.sqrt(mean_sq) / 32768.0
    return max(-96.0, 20.0 * math.log10(rms))


@dataclass
class EarlyStats:
    started: int = 0
    used: int = 0
    discarded: int = 0
    wait_ms: float = 0.0


@dataclass
class EarlyTranscriber:
    """Watches incoming 16-bit PCM chunks and triggers STT on a 250ms trailing pause."""

    transcribe_fn: Callable[[bytes], Awaitable[str]]
    rate: int = 16000
    pause_ms: int = 250
    margin_db: float = 12.0
    min_db: float = -45.0
    after_margin_db: float = 6.0
    after_min_db: float = SILENCE_DBFS + 3.0
    noise_db: float = -60.0
    stats: EarlyStats = field(default_factory=EarlyStats)
    _heard: bool = False
    _silent_samples: int = 0
    _snap_len: int | None = None
    _valid: bool = False
    _task: asyncio.Task[str] | None = None
    _rest: bytes = b""

    @property
    def _window_bytes(self) -> int:
        return max(2, int(self.rate * WINDOW_MS / 1000) * 2)

    def _classify_window(self, window: bytes) -> str:
        db = rms_dbfs(window)
        if db > max(self.min_db, self.noise_db + self.margin_db):
            return "voice"
        sound = db > max(self.after_min_db, self.noise_db + self.after_margin_db)
        # Before first voice the noise floor adapts freely; after speech, only quiet updates it.
        if not self._heard or not sound:
            self.noise_db = 0.95 * self.noise_db + 0.05 * db
        return "sound" if sound else "quiet"

    def feed(self, chunk: bytes, full_audio: bytes | bytearray | Callable[[], bytes]) -> None:
        """Process one newly arrived PCM chunk alongside the full recording buffer."""
        buf = self._rest + chunk
        wb = self._window_bytes
        offset = 0
        pause_samples = int(self.rate * self.pause_ms / 1000)

        while len(buf) - offset >= wb:
            win = buf[offset : offset + wb]
            offset += wb
            level = self._classify_window(win)
            if level == "voice":
                self._heard = True
                self._silent_samples = 0
                if self._task is not None:
                    self._discard_early()
            else:
                if level == "sound" and self._task is not None:
                    # Spoken trailing sound invalidates the earlier pause snapshot
                    self._discard_early()
                if self._heard:
                    self._silent_samples += wb // 2
                    if self._task is None and self._silent_samples >= pause_samples:
                        snapshot = full_audio() if callable(full_audio) else bytes(full_audio)
                        if snapshot:
                            self._snap_len = len(snapshot)
                            self._valid = True
                            self.stats.started += 1
                            self._task = asyncio.create_task(self.transcribe_fn(snapshot))

        self._rest = buf[offset:]

    def _discard_early(self) -> None:
        if self._task is not None:
            if not self._task.done():
                self._task.cancel()
            self._task = None
            self._valid = False
            self._snap_len = None
            self.stats.discarded += 1

    async def take(self) -> str | None:
        """Collect the early transcript if still valid when recording finishes, else None."""
        if not self._valid or self._task is None:
            self._discard_early()
            return None
        t0 = time.perf_counter()
        try:
            text = await self._task
            self.stats.wait_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            cleaned = (text or "").strip()
            if cleaned:
                self.stats.used += 1
                return cleaned
            return None
        except (asyncio.CancelledError, Exception):
            self.stats.discarded += 1
            return None
