"""Set-of-Mark (SoM) Visual Tagging for Ultron GUI Grounding.

Inspired by microsoft/OmniParser (`remove_overlap_new` & `annotate`):
- Filters overlapping UIA/OCR bounding boxes by IoU, preferring smaller and
  more specific interactive controls.
- Draws crisp numbered `[0]`, `[1]`, `[2]` bounding boxes onto screenshots
  using Pillow (`PIL.ImageDraw`), returning annotated PNG bytes and structured
  `som_boxes` metadata for LLM grounding and UI overlay rendering.
"""
from __future__ import annotations

import io
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from app.nexus.application.ui_grounding import UiElement, control_score

# High-contrast color palette for Set-of-Mark bounding boxes
_SOM_PALETTE: tuple[tuple[int, int, int], ...] = (
    (255, 59, 48),    # Red
    (0, 122, 255),    # Blue
    (52, 199, 89),    # Green
    (255, 149, 0),    # Orange
    (175, 82, 222),   # Purple
    (0, 199, 190),    # Teal
    (255, 45, 85),    # Pink
    (88, 86, 214),    # Indigo
)

_INTERACTIVE_TYPES = frozenset({
    "button",
    "splitbutton",
    "menuitem",
    "edit",
    "document",
    "checkbox",
    "radiobutton",
    "combobox",
    "listitem",
    "dataitem",
    "tabitem",
    "treeitem",
    "hyperlink",
})


def _extract_bbox(item: dict[str, Any] | UiElement) -> tuple[int, int, int, int] | None:
    """Extract (x, y, w, h) from a dict or UiElement, returning None if invalid."""
    if isinstance(item, UiElement):
        x, y, w, h = item.x, item.y, item.w, item.h
    elif isinstance(item, dict):
        bbox = item.get("bbox")
        if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
            try:
                x, y, w, h = (int(round(float(v))) for v in bbox)
            except (TypeError, ValueError):
                return None
        else:
            try:
                x = int(round(float(item.get("x", 0))))
                y = int(round(float(item.get("y", 0))))
                w = int(round(float(item.get("w", item.get("width", 0)))))
                h = int(round(float(item.get("h", item.get("height", 0)))))
            except (TypeError, ValueError):
                return None
    else:
        return None

    if w <= 0 or h <= 0:
        return None
    return (x, y, w, h)


def _extract_label(item: dict[str, Any] | UiElement) -> str:
    if isinstance(item, UiElement):
        return item.name or item.auto_id or ""
    for key in ("label", "name", "text", "auto_id"):
        val = item.get(key)
        if val is not None and str(val).strip():
            return str(val).strip()
    return ""


def _extract_type(item: dict[str, Any] | UiElement) -> str:
    if isinstance(item, UiElement):
        return item.type or "Unknown"
    for key in ("control_type", "type", "t"):
        val = item.get(key)
        if val is not None and str(val).strip():
            return str(val).strip()
    return "Unknown"


def compute_iou(box_a: tuple[int, int, int, int], box_b: tuple[int, int, int, int]) -> float:
    """Compute Intersection over Union (IoU) for two (x, y, w, h) boxes."""
    ax, ay, aw, ah = box_a
    bx, by, bw, bh = box_b
    ax2, ay2 = ax + aw, ay + ah
    bx2, by2 = bx + bw, by + bh

    ix1 = max(ax, bx)
    iy1 = max(ay, by)
    ix2 = min(ax2, bx2)
    iy2 = min(ay2, by2)

    iw = max(0, ix2 - ix1)
    ih = max(0, iy2 - iy1)
    inter = iw * ih
    if inter <= 0:
        return 0.0

    union = (aw * ah) + (bw * bh) - inter
    if union <= 0:
        return 0.0
    return inter / union


def _priority_key(item: dict[str, Any] | UiElement, bbox: tuple[int, int, int, int]) -> tuple[int, int, int]:
    """Sort key: interactive/higher-specificity controls first, then smaller area."""
    _, _, w, h = bbox
    area = w * h
    ctype = _extract_type(item).lower()
    is_interactive = 0 if ctype in _INTERACTIVE_TYPES else 1
    score = control_score(item) if isinstance(item, (dict, UiElement)) else 0
    return (is_interactive, area, -score)


def remove_overlapping_boxes(
    boxes: list[dict[str, Any] | UiElement],
    iou_threshold: float = 0.7,
) -> list[dict[str, Any] | UiElement]:
    """Filter overlapping UIA/OCR bounding boxes by IoU.

    Prefers smaller and more specific interactive controls when boxes overlap
    at or above `iou_threshold`.
    """
    candidates: list[tuple[int, dict[str, Any] | UiElement, tuple[int, int, int, int]]] = []
    for idx, item in enumerate(boxes):
        bbox = _extract_bbox(item)
        if bbox is not None:
            candidates.append((idx, item, bbox))

    # Sort so smaller / more specific interactive controls are evaluated first
    candidates.sort(key=lambda entry: _priority_key(entry[1], entry[2]))

    kept: list[tuple[int, dict[str, Any] | UiElement, tuple[int, int, int, int]]] = []
    for idx, item, bbox in candidates:
        if any(compute_iou(bbox, k_bbox) >= iou_threshold for _, _, k_bbox in kept):
            continue
        kept.append((idx, item, bbox))

    # Restore reading order (top-to-bottom, left-to-right) for clean [0], [1], [2] numbering
    kept.sort(key=lambda entry: (entry[2][1] // 20, entry[2][0], entry[0]))
    return [entry[1] for entry in kept]


def annotate_screenshot_som(
    image_bytes: bytes,
    elements: list[dict[str, Any] | UiElement],
    *,
    iou_threshold: float = 0.7,
) -> tuple[bytes, list[dict[str, Any]]]:
    """Draw non-overlapping `[0]`, `[1]`, `[2]` SoM boxes onto a screenshot.

    Returns `(annotated_png_bytes, som_boxes)` where each `som_box` has:
    `{ id: int, label: str, control_type: str, bbox: [x, y, w, h], center: [cx, cy] }`.
    """
    if not image_bytes:
        return (b"", [])

    img = Image.open(io.BytesIO(image_bytes)).convert("RGBA")
    img_w, img_h = img.size

    filtered = remove_overlapping_boxes(elements, iou_threshold=iou_threshold)
    if not filtered:
        out_buf = io.BytesIO()
        img.convert("RGB").save(out_buf, format="PNG")
        return (out_buf.getvalue(), [])

    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    font = ImageFont.load_default()

    som_boxes: list[dict[str, Any]] = []
    for som_id, item in enumerate(filtered):
        raw_bbox = _extract_bbox(item)
        if raw_bbox is None:
            continue
        rx, ry, rw, rh = raw_bbox

        # Clamp bounding box to image dimensions
        x1 = max(0, min(rx, img_w - 1))
        y1 = max(0, min(ry, img_h - 1))
        x2 = max(x1 + 1, min(rx + rw, img_w))
        y2 = max(y1 + 1, min(ry + rh, img_h))
        w = x2 - x1
        h = y2 - y1
        if w < 2 or h < 2:
            continue

        color = _SOM_PALETTE[som_id % len(_SOM_PALETTE)]
        # Draw crisp bounding box with subtle translucent fill
        draw.rectangle(
            [x1, y1, x2 - 1, y2 - 1],
            outline=(*color, 240),
            fill=(*color, 24),
            width=2,
        )

        tag_text = f"[{som_id}]"
        text_bbox = draw.textbbox((0, 0), tag_text, font=font)
        tw = max(12, text_bbox[2] - text_bbox[0])
        th = max(10, text_bbox[3] - text_bbox[1])
        pad_x, pad_y = 4, 2
        pill_w = tw + pad_x * 2
        pill_h = th + pad_y * 2

        # Place label pill just above the box if space permits, else inside top-left
        pill_x1 = max(0, min(x1, img_w - pill_w))
        pill_y1 = y1 - pill_h if y1 >= pill_h else y1
        pill_x2 = min(img_w, pill_x1 + pill_w)
        pill_y2 = min(img_h, pill_y1 + pill_h)

        draw.rectangle([pill_x1, pill_y1, pill_x2, pill_y2], fill=(*color, 235))
        draw.text((pill_x1 + pad_x, pill_y1 + pad_y), tag_text, fill=(255, 255, 255, 255), font=font)

        cx = x1 + w // 2
        cy = y1 + h // 2
        bbox_norm1000 = [
            round(x1 * 1000 / max(1, img_w)),
            round(y1 * 1000 / max(1, img_h)),
            round(x2 * 1000 / max(1, img_w)),
            round(y2 * 1000 / max(1, img_h)),
        ]
        som_boxes.append({
            "id": som_id,
            "label": _extract_label(item),
            "control_type": _extract_type(item),
            "bbox": [x1, y1, w, h],
            "bbox_norm1000": bbox_norm1000,
            "center": [cx, cy],
        })

    combined = Image.alpha_composite(img, overlay).convert("RGB")
    out_buf = io.BytesIO()
    combined.save(out_buf, format="PNG")
    return (out_buf.getvalue(), som_boxes)
