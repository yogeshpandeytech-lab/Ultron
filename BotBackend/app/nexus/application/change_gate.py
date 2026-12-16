"""ScreenChangeGate & Busy-Screen ROI Suppression.

Reverse-engineered from Freefall's ``capture/gate.py`` and ``BENCHMARKS.md``
ROI / motion suppression strategy:
- Downscales frames to a 96x60 grayscale thumbnail (~0.18ms on CPU).
- Checks UIA element signature hash + foreground window changes.
- Computes grid-cell localized motion diffs so small recurring animations
  (video previews, ad banners, loading spinners) without UIA tree changes
  do not trigger redundant Vision LLM calls, while forcing periodic
  heartbeats.
"""

from __future__ import annotations

import base64
import hashlib
import io
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

THUMB_SIZE = (96, 60)
GRID_COLS = 4
GRID_ROWS = 3


def compute_elements_signature(elements: Sequence[Any] | None) -> str:
    """Build a compact deterministic signature for visible UIA controls."""
    if not elements:
        return ""
    h = hashlib.blake2b(digest_size=12)
    for el in elements[:60]:
        if isinstance(el, dict):
            row = f"{el.get('id')}|{el.get('type')}|{el.get('name')}|{el.get('x')},{el.get('y')},{el.get('w')},{el.get('h')};"
        else:
            row = (
                f"{getattr(el, 'id', '')}|{getattr(el, 'type', '')}|"
                f"{getattr(el, 'name', '')}|{getattr(el, 'x', 0)},{getattr(el, 'y', 0)},"
                f"{getattr(el, 'w', 0)},{getattr(el, 'h', 0)};"
            )
        h.update(row.encode("utf-8", errors="ignore"))
    return h.hexdigest()


def _decode_image_bytes(image_data: str | bytes) -> bytes:
    if isinstance(image_data, (bytes, bytearray)):
        return bytes(image_data)
    text = (image_data or "").strip()
    if not text:
        return b""
    if "," in text and text.startswith("data:"):
        text = text.split(",", 1)[1]
    try:
        return base64.b64decode(text, validate=False)
    except Exception:
        return text.encode("utf-8", errors="ignore")


def _to_grayscale_thumb(raw_bytes: bytes):
    try:
        from PIL import Image

        with Image.open(io.BytesIO(raw_bytes)) as img:
            return img.convert("L").resize(THUMB_SIZE, Image.Resampling.BILINEAR)
    except Exception:
        return None


@dataclass(frozen=True)
class GateDecision:
    send: bool
    reason: str
    mean_diff: float = 0.0
    changed_cells: int = 0
    total_cells: int = GRID_COLS * GRID_ROWS
    busy_suppressed: bool = False
    ui_changed: bool = False


@dataclass
class GateStats:
    evaluated: int = 0
    forwarded: int = 0
    skipped_unchanged: int = 0
    skipped_busy_roi: int = 0
    heartbeats: int = 0


@dataclass
class ScreenChangeGate:
    """Drops redundant unchanged or busy-banner frames before Vision LLM calls."""

    threshold: float = 1.5
    heartbeat_s: float = 3.0
    cell_diff_threshold: float = 4.0
    max_busy_cell_fraction: float = 0.25
    stats: GateStats = field(default_factory=GateStats)
    _last_thumb: Any = None
    _last_raw_hash: str = ""
    _last_sent_at: float = 0.0
    _last_foreground: str = ""
    _last_elements_sig: str = ""
    _prev_active_cells: frozenset[tuple[int, int]] = field(default_factory=frozenset)

    def reset(self) -> None:
        self._last_thumb = None
        self._last_raw_hash = ""
        self._last_sent_at = 0.0
        self._last_foreground = ""
        self._last_elements_sig = ""
        self._prev_active_cells = frozenset()

    def evaluate(
        self,
        image_data: str | bytes | None,
        *,
        foreground: str = "",
        elements_sig: str = "",
        now: float | None = None,
    ) -> GateDecision:
        """Decide whether this screen observation deserves a Vision LLM inference."""
        t = time.monotonic() if now is None else float(now)
        self.stats.evaluated += 1

        raw = _decode_image_bytes(image_data or b"")
        raw_hash = hashlib.blake2b(raw, digest_size=12).hexdigest() if raw else ""
        fg = (foreground or "").strip()
        sig = (elements_sig or "").strip()

        ui_changed = bool(
            (fg and fg != self._last_foreground)
            or (sig and sig != self._last_elements_sig)
        )

        thumb = _to_grayscale_thumb(raw) if raw else None

        # First frame or foreground/UIA tree changed
        if self._last_sent_at == 0.0 or ui_changed:
            return self._accept(
                reason="initial_or_ui_change" if self._last_sent_at > 0 else "initial",
                thumb=thumb,
                raw_hash=raw_hash,
                fg=fg,
                sig=sig,
                t=t,
                mean_diff=255.0 if self._last_sent_at == 0 else 12.0,
                changed_cells=GRID_COLS * GRID_ROWS,
                ui_changed=ui_changed,
            )

        # Fallback byte-hash gate when PIL couldn't decode (e.g., synthetic dummy base64 in tests)
        if thumb is None or self._last_thumb is None:
            if raw_hash and raw_hash == self._last_raw_hash:
                if self.heartbeat_s > 0 and (t - self._last_sent_at) >= self.heartbeat_s:
                    self.stats.heartbeats += 1
                    return self._accept("heartbeat", thumb, raw_hash, fg, sig, t)
                self.stats.skipped_unchanged += 1
                return GateDecision(send=False, reason="unchanged_bytes")
            return self._accept("pixel_or_byte_change", thumb, raw_hash, fg, sig, t, mean_diff=10.0)

        from PIL import ImageChops, ImageStat

        diff = ImageChops.difference(thumb, self._last_thumb)
        mean_diff = float(ImageStat.Stat(diff).mean[0])

        # Completely static frame
        if mean_diff < self.threshold:
            if self.heartbeat_s > 0 and (t - self._last_sent_at) >= self.heartbeat_s:
                self.stats.heartbeats += 1
                return self._accept("heartbeat", thumb, raw_hash, fg, sig, t, mean_diff=mean_diff)
            self.stats.skipped_unchanged += 1
            return GateDecision(send=False, reason="unchanged", mean_diff=mean_diff)

        # Localized busy-screen ROI analysis over 4x3 cells
        cell_w = THUMB_SIZE[0] // GRID_COLS
        cell_h = THUMB_SIZE[1] // GRID_ROWS
        active_cells: set[tuple[int, int]] = set()
        for gy in range(GRID_ROWS):
            for gx in range(GRID_COLS):
                crop = diff.crop((gx * cell_w, gy * cell_h, (gx + 1) * cell_w, (gy + 1) * cell_h))
                c_mean = float(ImageStat.Stat(crop).mean[0])
                if c_mean >= self.cell_diff_threshold:
                    active_cells.add((gx, gy))

        total_cells = GRID_COLS * GRID_ROWS
        max_busy_cells = max(1, int(total_cells * self.max_busy_cell_fraction))
        same_busy_zone = (
            bool(active_cells)
            and len(active_cells) <= max_busy_cells
            and bool(self._prev_active_cells)
            and active_cells.issubset(self._prev_active_cells | {(c[0], c[1]) for c in self._prev_active_cells})
        )

        self._prev_active_cells = frozenset(active_cells)

        if same_busy_zone:
            if self.heartbeat_s > 0 and (t - self._last_sent_at) >= self.heartbeat_s:
                self.stats.heartbeats += 1
                return self._accept(
                    "busy_heartbeat",
                    thumb,
                    raw_hash,
                    fg,
                    sig,
                    t,
                    mean_diff=mean_diff,
                    changed_cells=len(active_cells),
                )
            self.stats.skipped_busy_roi += 1
            return GateDecision(
                send=False,
                reason="busy_roi_suppressed",
                mean_diff=mean_diff,
                changed_cells=len(active_cells),
                total_cells=total_cells,
                busy_suppressed=True,
                ui_changed=False,
            )

        return self._accept(
            "visual_change",
            thumb,
            raw_hash,
            fg,
            sig,
            t,
            mean_diff=mean_diff,
            changed_cells=len(active_cells),
        )

    def _accept(
        self,
        reason: str,
        thumb: Any,
        raw_hash: str,
        fg: str,
        sig: str,
        t: float,
        *,
        mean_diff: float = 0.0,
        changed_cells: int = 0,
        ui_changed: bool = False,
    ) -> GateDecision:
        self.stats.forwarded += 1
        self._last_thumb = thumb
        self._last_raw_hash = raw_hash
        self._last_sent_at = t
        if fg:
            self._last_foreground = fg
        if sig:
            self._last_elements_sig = sig
        if ui_changed:
            self._prev_active_cells = frozenset()
        return GateDecision(
            send=True,
            reason=reason,
            mean_diff=mean_diff,
            changed_cells=changed_cells,
            total_cells=GRID_COLS * GRID_ROWS,
            busy_suppressed=False,
            ui_changed=ui_changed,
        )
