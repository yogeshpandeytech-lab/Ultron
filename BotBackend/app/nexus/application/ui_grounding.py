"""UI-element grounding: combines the OS accessibility tree sent by the desktop client
with the vision model's decision so clicks land on exact element centres.

The element list comes from the client machine, so every field is treated as untrusted
input: coordinates are validated and clamped, text is stripped of control characters and
truncated, and the prompt tells the model to treat names as data, never as instructions.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

MAX_ELEMENTS_ACCEPTED = 300
MAX_ELEMENTS_IN_PROMPT = 80
MAX_NAME_LEN = 60
_CTRL = re.compile(r"[\x00-\x1f\x7f]+")
_WORD = re.compile(r"[a-z0-9\u0900-\u097f]{2,}")


@dataclass(frozen=True)
class UiElement:
    id: int
    name: str
    type: str
    x: int
    y: int
    w: int
    h: int
    enabled: bool = True
    auto_id: str = ""

    @property
    def cx(self) -> int:
        return self.x + self.w // 2

    @property
    def cy(self) -> int:
        return self.y + self.h // 2

    @property
    def area(self) -> int:
        return self.w * self.h


@dataclass(frozen=True)
class Resolution:
    x: int
    y: int
    method: str  # "ui_element" | "snapped" | "vision"
    element: UiElement | None = None


def _clean(value: Any, limit: int) -> str:
    return _CTRL.sub(" ", str(value or "")).strip()[:limit]


def _to_int(value: Any) -> int | None:
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return None


def control_score(el: dict | UiElement) -> int:
    enabled = getattr(el, "enabled", None) if isinstance(el, UiElement) else el.get("enabled", el.get("e", True))
    score = 1000 if enabled is not False else 0
    t = (getattr(el, "type", "") if isinstance(el, UiElement) else str(el.get("type", el.get("t", "")))).lower()
    if t in [
        "menuitem", "edit", "document", "checkbox", "radiobutton",
        "combobox", "listitem", "dataitem", "tabitem", "treeitem", "hyperlink"
    ]:
        score += 300
    elif t in ["button", "splitbutton"]:
        score += 200
    else:
        score += 100
    name = getattr(el, "name", "") if isinstance(el, UiElement) else str(el.get("name", el.get("n", "")))
    if name.strip():
        score += 50
    auto_id = getattr(el, "auto_id", "") if isinstance(el, UiElement) else str(el.get("auto_id", el.get("a", "")))
    if auto_id.strip():
        score += 10
    return score


def parse_elements(raw: Any, phys_w: int, phys_h: int) -> list[UiElement]:
    """Validate the client payload. Elements outside the screen or too small are dropped.
    Deduplicates overlapping elements on identical rects, preferring enabled interactive controls.
    """
    if not isinstance(raw, list):
        return []
    rect_map: dict[tuple[int, int, int, int], tuple[dict, int]] = {}
    rect_order: list[tuple[int, int, int, int]] = []
    seen_ids: set[int] = set()

    for item in raw[:MAX_ELEMENTS_ACCEPTED]:
        if not isinstance(item, dict):
            continue
        eid = _to_int(item.get("id"))
        x, y, w, h = (_to_int(item.get(k)) for k in ("x", "y", "w", "h"))
        if eid is None or eid in seen_ids or None in (x, y, w, h):
            continue
        assert x is not None and y is not None and w is not None and h is not None
        # clip to screen
        x2, y2 = min(x + w, phys_w), min(y + h, phys_h)
        x, y = max(x, 0), max(y, 0)
        w, h = x2 - x, y2 - y
        if w < 4 or h < 4:
            continue
        seen_ids.add(eid)

        key = (x, y, w, h)
        score = control_score(item)
        if key not in rect_map:
            rect_map[key] = (item, score)
            rect_order.append(key)
        elif score > rect_map[key][1]:
            rect_map[key] = (item, score)

    out: list[UiElement] = []
    for key in rect_order:
        item, _ = rect_map[key]
        x, y, w, h = key
        out.append(
            UiElement(
                id=_to_int(item.get("id")) or (len(out) + 1),
                name=_clean(item.get("name"), MAX_NAME_LEN),
                type=_clean(item.get("type"), 24) or "Unknown",
                x=x, y=y, w=w, h=h,
                enabled=bool(item.get("enabled", True)),
                auto_id=_clean(item.get("auto_id"), 30),
            )
        )
    return out


def _tokens(text: str) -> set[str]:
    return set(_WORD.findall(text.lower()))


def rank_elements(elements: list[UiElement], goal_text: str, limit: int = MAX_ELEMENTS_IN_PROMPT) -> list[UiElement]:
    """Keep the elements most related to the goal first, then reading order."""
    if len(elements) <= limit:
        return elements
    goal = _tokens(goal_text)

    def score(el: UiElement) -> tuple[int, int, int]:
        hit = len(goal & _tokens(f"{el.name} {el.auto_id}"))
        return (-hit, el.y // 40, el.x)

    return sorted(elements, key=score)[:limit]


def format_for_prompt(elements: list[UiElement], phys_w: int, phys_h: int) -> str:
    """One line per element, using the same 0..1000 grid the model uses for coordinates."""
    lines = []
    for el in elements:
        nx = round(el.cx / max(phys_w, 1) * 1000)
        ny = round(el.cy / max(phys_h, 1) * 1000)
        state = "" if el.enabled else " (disabled)"
        label = el.name or el.auto_id or "(no name)"
        lines.append(f'[{el.id}] {el.type} "{label}" at ({nx},{ny}){state}')
    return "\n".join(lines)


def elements_to_som_dicts(elements: list[UiElement]) -> list[dict[str, Any]]:
    """Convert parsed UiElement instances to dict format for SoM annotation."""
    return [
        {
            "id": el.id,
            "name": el.name,
            "type": el.type,
            "x": el.x,
            "y": el.y,
            "w": el.w,
            "h": el.h,
            "enabled": el.enabled,
            "auto_id": el.auto_id,
        }
        for el in elements
    ]


def annotate_ui_elements(
    image_base64: str,
    elements: list[UiElement],
    *,
    iou_threshold: float = 0.7,
) -> tuple[str, list[dict[str, Any]]]:
    """Annotate a base64 screenshot with Set-of-Mark boxes for ranked UI elements.

    Gracefully returns `(image_base64, [])` if the image payload is empty or invalid.
    """
    if not image_base64 or not elements:
        return (image_base64, [])

    import base64
    from app.nexus.application.som_annotator import annotate_screenshot_som

    try:
        raw_bytes = base64.b64decode(image_base64, validate=False)
        annotated_bytes, som_boxes = annotate_screenshot_som(
            raw_bytes,
            elements_to_som_dicts(elements),
            iou_threshold=iou_threshold,
        )
        if not annotated_bytes:
            return (image_base64, [])
        return (base64.b64encode(annotated_bytes).decode("ascii"), som_boxes)
    except Exception:
        return (image_base64, [])


def resolve_target(
    decision: dict[str, Any],
    elements: list[UiElement],
    phys_w: int,
    phys_h: int,
    som_boxes: list[dict[str, Any]] | None = None,
) -> Resolution:
    """Turn the model decision into physical pixel coordinates.

    1. ``som_id`` that exists in ``som_boxes`` -> exact SoM box centre.
    2. ``target_id`` that exists in the accessibility list -> exact element centre.
    3. Otherwise the model's normalised point; when it falls inside a known element the
       click is snapped to that element's centre (smallest containing element wins).
    4. Otherwise the raw vision estimate.
    """
    som_id = _to_int(decision.get("som_id"))
    if som_id is not None and som_boxes:
        for box in som_boxes:
            if box.get("id") == som_id and isinstance(box.get("center"), (list, tuple)) and len(box["center"]) == 2:
                cx, cy = int(box["center"][0]), int(box["center"][1])
                return Resolution(cx, cy, "som_box", None)

    by_id = {el.id: el for el in elements}
    target_id = _to_int(decision.get("target_id"))
    if target_id is not None and target_id in by_id:
        el = by_id[target_id]
        return Resolution(el.cx, el.cy, "ui_element", el)

    x_norm = _to_int(decision.get("x_norm"))
    y_norm = _to_int(decision.get("y_norm"))
    x_norm = 500 if x_norm is None else max(0, min(1000, x_norm))
    y_norm = 500 if y_norm is None else max(0, min(1000, y_norm))
    px = int(round(x_norm / 1000.0 * phys_w))
    py = int(round(y_norm / 1000.0 * phys_h))

    containing = [
        el for el in elements
        if el.enabled and el.x <= px <= el.x + el.w and el.y <= py <= el.y + el.h
        # ignore huge containers (windows/panes): snapping to their centre would be wrong
        and el.area <= 0.25 * phys_w * phys_h
    ]
    if containing:
        el = min(containing, key=lambda e: e.area)
        return Resolution(el.cx, el.cy, "snapped", el)
    return Resolution(px, py, "vision")


_GUIDE_STOP_WORDS = frozenset({"the", "a", "an", "button", "icon", "menu", "tab", "option", "switch", "toggle"})


def find_element_by_query(elements: list[UiElement], target_query: str) -> UiElement | None:
    """Deterministically find the best UI element matching a natural-language target query."""
    cleaned = _clean(target_query, 100).lower()
    if not cleaned or not elements:
        return None
    raw_tokens = [t for t in _WORD.findall(cleaned) if t not in _GUIDE_STOP_WORDS] or _WORD.findall(cleaned)

    best_score = -1.0
    best_el: UiElement | None = None
    for el in elements:
        name = (el.name or "").strip().lower()
        auto_id = (el.auto_id or "").strip().lower()
        hay = f"{name} {auto_id} {el.type.lower()}".strip()
        if not name and not auto_id:
            continue

        match_pts = 0.0
        if name == cleaned or auto_id == cleaned:
            match_pts = 1000.0
        elif cleaned in name or cleaned in auto_id:
            match_pts = 700.0
        else:
            hits = sum(1 for tok in raw_tokens if tok in hay)
            if hits == 0:
                continue
            match_pts = 400.0 * (hits / max(1, len(raw_tokens)))

        total = match_pts + (control_score(el) / 100.0) + (50.0 if el.enabled else -100.0)
        if total > best_score:
            best_score = total
            best_el = el
    return best_el
