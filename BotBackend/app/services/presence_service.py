"""
Opt-In Owner Visual Presence & Source-Named Update Gate Service.

Strictly opt-in (`enabled: False` by default). Computes local L2-normalized
multi-region spatial + histogram visual descriptors using PIL + numpy (no cv2,
no cloud calls, zero raw photos persisted).
"""

from __future__ import annotations

import base64
import binascii
import io
import json
import logging
import os
import tempfile
import threading
import time
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Sequence

import numpy as np
from PIL import Image, UnidentifiedImageError

from app.services.google_sync_service import GoogleSyncStore
from app.services.notification_drafts import get_inbox_state

logger = logging.getLogger(__name__)

DEFAULT_PROFILE_PATH = Path(__file__).resolve().parents[2] / "data" / "owner_face_profile.json"
DEFAULT_THRESHOLD = 0.82
DEFAULT_COOLDOWN_SECONDS = 120
_MAX_IMAGE_BYTES = 10 * 1024 * 1024  # 10 MB safety cap


def _utc_now_iso(ts: float | None = None) -> str:
    dt = datetime.fromtimestamp(ts if ts is not None else time.time(), tz=timezone.utc)
    return dt.isoformat()


def _parse_iso_epoch(iso_str: str | None) -> float | None:
    if not iso_str:
        return None
    try:
        dt = datetime.fromisoformat(str(iso_str))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return None


def decode_base64_image(image_base64: str) -> bytes:
    """Decode a base64-encoded PNG/JPEG image (supporting optional data URL prefix)."""
    if not isinstance(image_base64, str) or not image_base64.strip():
        raise ValueError("image_base64 must be a non-empty string")
    payload = image_base64.strip()
    if payload.startswith("data:") and ";base64," in payload:
        payload = payload.split(";base64,", 1)[1].strip()
    try:
        raw = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("Invalid base64 image payload") from exc
    if not raw:
        raise ValueError("Decoded image payload is empty")
    if len(raw) > _MAX_IMAGE_BYTES:
        raise ValueError("Image payload exceeds maximum allowed size")
    return raw


def _l2_normalize(vec: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vec))
    if norm <= 1e-8 or not np.isfinite(norm):
        return np.zeros_like(vec, dtype=np.float32)
    return (vec / norm).astype(np.float32)


def extract_visual_descriptor(image_bytes: bytes) -> list[float]:
    """
    Extract an L2-normalized multi-region spatial + histogram feature vector
    from a center-weighted 64x64 crop using PIL and numpy only.
    """
    if not image_bytes:
        raise ValueError("Empty image bytes")
    try:
        with Image.open(io.BytesIO(image_bytes)) as img:
            rgb_img = img.convert("RGB")
            w, h = rgb_img.size
            if w <= 0 or h <= 0:
                raise ValueError("Invalid image dimensions")
            # Center 75% crop to focus on the subject, then resize to 64x64
            cw = max(1, int(round(w * 0.75)))
            ch = max(1, int(round(h * 0.75)))
            left = (w - cw) // 2
            top = (h - ch) // 2
            cropped = rgb_img.crop((left, top, left + cw, top + ch))
            resized = cropped.resize((64, 64), Image.Resampling.BILINEAR)
            arr = np.asarray(resized, dtype=np.float32) / 255.0
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ValueError("Unable to decode image bytes") from exc

    # Smooth 2D radial center weight over 64x64
    axis = np.linspace(-1.0, 1.0, 64, dtype=np.float32)
    yy, xx = np.meshgrid(axis, axis, indexing="ij")
    center_weight = np.exp(-((xx ** 2 + yy ** 2) / (2.0 * (0.65 ** 2)))).astype(np.float32)
    weighted = arr * center_weight[..., None]

    # 1. Multi-region 4x4 grid (16 blocks of 16x16): mean-centered RGB + luminance std
    blocks = weighted.reshape(4, 16, 4, 16, 3).transpose(0, 2, 1, 3, 4).reshape(16, 256, 3)
    block_means = blocks.mean(axis=1)  # (16, 3)
    global_mean = block_means.mean(axis=0, keepdims=True)
    region_color_layout = _l2_normalize((block_means - global_mean).reshape(-1))

    block_luma = 0.299 * blocks[:, :, 0] + 0.587 * blocks[:, :, 1] + 0.114 * blocks[:, :, 2]
    region_texture = _l2_normalize(block_luma.std(axis=1))

    # 2. Downsampled 8x8 center-weighted luminance structure + gradients
    luma_64 = 0.299 * weighted[:, :, 0] + 0.587 * weighted[:, :, 1] + 0.114 * weighted[:, :, 2]
    patch_8x8 = luma_64.reshape(8, 8, 8, 8).mean(axis=(1, 3))
    patch_centered = _l2_normalize((patch_8x8 - patch_8x8.mean()).reshape(-1))
    grad_x = _l2_normalize(np.diff(patch_8x8, axis=1).reshape(-1))
    grad_y = _l2_normalize(np.diff(patch_8x8, axis=0).reshape(-1))

    # 3. Center-weighted RGB + luminance histograms (16 bins each)
    flat_weights = center_weight.reshape(-1)
    hist_parts: list[np.ndarray] = []
    for ch in range(3):
        hist, _ = np.histogram(
            arr[:, :, ch].reshape(-1),
            bins=16,
            range=(0.0, 1.0),
            weights=flat_weights,
        )
        hist_parts.append(_l2_normalize(hist.astype(np.float32)))
    luma_raw = 0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]
    luma_hist, _ = np.histogram(
        luma_raw.reshape(-1),
        bins=16,
        range=(0.0, 1.0),
        weights=flat_weights,
    )
    hist_parts.append(_l2_normalize(luma_hist.astype(np.float32)))
    hist_vec = _l2_normalize(np.concatenate(hist_parts))

    combined = np.concatenate([
        0.30 * patch_centered,
        0.15 * grad_x,
        0.15 * grad_y,
        0.20 * region_color_layout,
        0.05 * region_texture,
        0.30 * hist_vec,
    ])
    final_vec = _l2_normalize(combined)
    return [float(x) for x in final_vec.tolist()]


def cosine_similarity(vec_a: Sequence[float], vec_b: Sequence[float]) -> float:
    """Compute cosine similarity between two equal-length vectors."""
    a = np.asarray(vec_a, dtype=np.float32)
    b = np.asarray(vec_b, dtype=np.float32)
    if a.shape != b.shape or a.size == 0:
        return 0.0
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom <= 1e-8:
        return 0.0
    sim = float(np.dot(a, b) / denom)
    return max(-1.0, min(1.0, sim))


def _format_sources_phrase(sources: list[str]) -> str:
    if not sources:
        return ""
    if len(sources) == 1:
        return sources[0]
    if len(sources) == 2:
        return f"{sources[0]} and {sources[1]}"
    return ", ".join(sources[:-1]) + f", and {sources[-1]}"


def _default_profile() -> dict[str, Any]:
    return {
        "enabled": False,
        "threshold": DEFAULT_THRESHOLD,
        "cooldown_seconds": DEFAULT_COOLDOWN_SECONDS,
        "enrolled": False,
        "enrolled_at": None,
        "last_seen_at": None,
        "last_prompted_at": None,
        "descriptor": None,
    }


class PresenceService:
    """Manages opt-in owner visual presence profile, verification, and update gating."""

    def __init__(
        self,
        profile_path: Path | str | None = None,
        *,
        inbox_loader: Callable[[], dict[str, Any]] | None = None,
        email_loader: Callable[[], list[dict[str, Any]]] | None = None,
        time_fn: Callable[[], float] | None = None,
    ) -> None:
        self.profile_path = Path(profile_path) if profile_path else DEFAULT_PROFILE_PATH
        self._inbox_loader = inbox_loader or get_inbox_state
        self._email_loader = email_loader or (lambda: GoogleSyncStore().list_emails())
        self._time_fn = time_fn or time.time
        self._lock = threading.Lock()

    def _load_profile_unlocked(self) -> dict[str, Any]:
        base = _default_profile()
        if not self.profile_path.exists():
            return base
        try:
            raw = json.loads(self.profile_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                base.update({
                    "enabled": bool(raw.get("enabled", False)),
                    "threshold": float(raw.get("threshold", DEFAULT_THRESHOLD)),
                    "cooldown_seconds": int(raw.get("cooldown_seconds", DEFAULT_COOLDOWN_SECONDS)),
                    "enrolled": bool(raw.get("enrolled", False)) and bool(raw.get("descriptor")),
                    "enrolled_at": raw.get("enrolled_at"),
                    "last_seen_at": raw.get("last_seen_at"),
                    "last_prompted_at": raw.get("last_prompted_at"),
                    "descriptor": raw.get("descriptor"),
                })
        except Exception as exc:
            logger.warning("Failed to read presence profile, using defaults: %s", exc)
        return base

    def _save_profile_unlocked(self, data: dict[str, Any]) -> None:
        self.profile_path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(data, ensure_ascii=False, indent=2)
        tmp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=str(self.profile_path.parent),
                prefix=".presence_",
                suffix=".tmp",
                delete=False,
            ) as tmp:
                tmp_path = tmp.name
                tmp.write(payload)
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(tmp_path, self.profile_path)
            tmp_path = None
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    @staticmethod
    def _public_status(data: dict[str, Any]) -> dict[str, Any]:
        descriptor = data.get("descriptor")
        return {
            "enabled": bool(data.get("enabled", False)),
            "enrolled": bool(data.get("enrolled", False)) and bool(descriptor),
            "threshold": float(data.get("threshold", DEFAULT_THRESHOLD)),
            "cooldown_seconds": int(data.get("cooldown_seconds", DEFAULT_COOLDOWN_SECONDS)),
            "enrolled_at": data.get("enrolled_at"),
            "last_seen_at": data.get("last_seen_at"),
            "descriptor_dim": len(descriptor) if isinstance(descriptor, list) else 0,
        }

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            return self._public_status(self._load_profile_unlocked())

    def update_config(
        self,
        *,
        enabled: bool | None = None,
        cooldown_seconds: int | None = None,
        threshold: float | None = None,
    ) -> dict[str, Any]:
        if cooldown_seconds is not None and (cooldown_seconds < 0 or cooldown_seconds > 86400):
            raise ValueError("cooldown_seconds must be between 0 and 86400")
        if threshold is not None and (threshold < 0.0 or threshold > 1.0):
            raise ValueError("threshold must be between 0.0 and 1.0")

        with self._lock:
            data = self._load_profile_unlocked()
            if enabled is not None:
                data["enabled"] = bool(enabled)
            if cooldown_seconds is not None:
                data["cooldown_seconds"] = int(cooldown_seconds)
            if threshold is not None:
                data["threshold"] = float(threshold)
            self._save_profile_unlocked(data)
            return self._public_status(data)

    def enroll(self, image_base64: str) -> dict[str, Any]:
        image_bytes = decode_base64_image(image_base64)
        descriptor = extract_visual_descriptor(image_bytes)
        now_iso = _utc_now_iso(self._time_fn())
        with self._lock:
            data = self._load_profile_unlocked()
            data["descriptor"] = descriptor
            data["enrolled"] = True
            data["enrolled_at"] = now_iso
            self._save_profile_unlocked(data)
            logger.info("Owner visual presence enrolled (descriptor_dim=%d)", len(descriptor))
            return self._public_status(data)

    def clear_enrollment(self) -> dict[str, Any]:
        with self._lock:
            data = self._load_profile_unlocked()
            data["descriptor"] = None
            data["enrolled"] = False
            data["enrolled_at"] = None
            data["last_prompted_at"] = None
            self._save_profile_unlocked(data)
            logger.info("Owner visual presence enrollment cleared")
            return self._public_status(data)

    def _collect_pending_updates(self) -> tuple[list[str], list[dict[str, Any]]]:
        items: list[dict[str, Any]] = []
        sources: list[str] = []
        seen_sources: set[str] = set()

        def _add_source(name: str) -> None:
            cleaned = (name or "").strip()
            if cleaned and cleaned not in seen_sources:
                seen_sources.add(cleaned)
                sources.append(cleaned)

        try:
            inbox = self._inbox_loader() or {}
        except Exception as exc:
            logger.debug("Presence inbox lookup failed: %s", exc)
            inbox = {}

        draft_notif_ids: set[str] = set()
        for draft in inbox.get("drafts") or []:
            if not isinstance(draft, dict):
                continue
            status = str(draft.get("status") or "pending").lower()
            if status != "pending":
                continue
            source = str(draft.get("app") or "Inbox").strip() or "Inbox"
            notif_id = draft.get("notification_id")
            if notif_id:
                draft_notif_ids.add(str(notif_id))
            _add_source(source)
            items.append({
                "id": str(draft.get("id") or ""),
                "kind": "draft",
                "source": source,
                "sender": str(draft.get("sender") or ""),
                "created_at": draft.get("created_at"),
            })

        for notif in inbox.get("notifications") or []:
            if not isinstance(notif, dict):
                continue
            nid = str(notif.get("id") or "")
            if nid and nid in draft_notif_ids:
                continue
            status = str(notif.get("status") or "pending").lower()
            if notif.get("read") is True or status in {"dismissed", "sent", "read"}:
                continue
            source = str(notif.get("app") or notif.get("source") or "Inbox").strip() or "Inbox"
            _add_source(source)
            items.append({
                "id": nid,
                "kind": "notification",
                "source": source,
                "sender": str(notif.get("title") or notif.get("sender") or ""),
                "created_at": notif.get("timestamp") or notif.get("created_at"),
            })

        try:
            emails = self._email_loader() or []
        except Exception as exc:
            logger.debug("Presence email lookup failed: %s", exc)
            emails = []

        for email in emails:
            if not isinstance(email, dict):
                continue
            _add_source("Gmail")
            items.append({
                "id": str(email.get("id") or ""),
                "kind": "email",
                "source": "Gmail",
                "sender": str(email.get("sender") or ""),
                "created_at": email.get("date_str") or email.get("synced_at"),
            })

        return sources, items

    def verify(self, image_base64: str) -> dict[str, Any]:
        with self._lock:
            data = self._load_profile_unlocked()
            if not data.get("enabled"):
                return {"owner_verified": False, "reason": "disabled"}
            stored_descriptor = data.get("descriptor")
            if not data.get("enrolled") or not stored_descriptor:
                return {"owner_verified": False, "reason": "not_enrolled"}

            threshold = float(data.get("threshold", DEFAULT_THRESHOLD))
            cooldown_seconds = int(data.get("cooldown_seconds", DEFAULT_COOLDOWN_SECONDS))
            last_prompt_epoch = _parse_iso_epoch(data.get("last_prompted_at") or data.get("last_seen_at"))

        image_bytes = decode_base64_image(image_base64)
        candidate_descriptor = extract_visual_descriptor(image_bytes)
        similarity = cosine_similarity(candidate_descriptor, stored_descriptor)

        if similarity < threshold:
            return {
                "owner_verified": False,
                "reason": "mismatch",
                "similarity": round(similarity, 4),
            }

        now_ts = self._time_fn()
        now_iso = _utc_now_iso(now_ts)

        with self._lock:
            data = self._load_profile_unlocked()
            last_prompt_epoch = _parse_iso_epoch(data.get("last_prompted_at") or data.get("last_seen_at"))
            within_cooldown = (
                last_prompt_epoch is not None
                and cooldown_seconds > 0
                and (now_ts - last_prompt_epoch) < cooldown_seconds
            )
            data["last_seen_at"] = now_iso

            if within_cooldown:
                self._save_profile_unlocked(data)
                return {
                    "owner_verified": True,
                    "similarity": round(similarity, 4),
                    "suppressed": True,
                    "reason": "cooldown",
                    "pending_sources": [],
                    "prompt_message": None,
                    "items": [],
                }

            pending_sources, items = self._collect_pending_updates()
            data["last_prompted_at"] = now_iso
            self._save_profile_unlocked(data)

        prompt_message: str | None = None
        if pending_sources:
            sources_phrase = _format_sources_phrase(pending_sources)
            prompt_message = (
                f"Welcome back. You have an update from {sources_phrase}. "
                "Would you like me to read it or act on it?"
            )

        return {
            "owner_verified": True,
            "similarity": round(similarity, 4),
            "suppressed": False,
            "pending_sources": pending_sources,
            "prompt_message": prompt_message,
            "items": items,
        }


@lru_cache(maxsize=1)
def get_presence_service() -> PresenceService:
    return PresenceService()
