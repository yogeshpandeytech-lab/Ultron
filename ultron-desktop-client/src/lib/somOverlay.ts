export interface SomBox {
  id: number;
  label: string;
  control_type?: string;
  bbox: [number, number, number, number];
}

export interface SomImageSize {
  width: number;
  height: number;
}

export type SomCoordSpace = "auto" | "norm1000" | "norm1" | "pixels";

export interface SomScaledRect {
  leftPct: number;
  topPct: number;
  widthPct: number;
  heightPct: number;
}

function clampPct(value: number): number {
  if (!Number.isFinite(value)) return 0;
  return Math.max(0, Math.min(100, value));
}

/**
 * Scales a [x1, y1, x2, y2] SoM bounding box into CSS percentage coordinates (0..100).
 * Supports normalized 0..1000 (ULTRON default), normalized 0..1, and pixel coordinates.
 */
export function scaleSomBoxToPercent(
  bbox: [number, number, number, number],
  imageSize?: SomImageSize | null,
  coordSpace: SomCoordSpace = "auto",
): SomScaledRect {
  const [rawX1, rawY1, rawX2, rawY2] = bbox;
  const x1 = Math.min(rawX1, rawX2);
  const x2 = Math.max(rawX1, rawX2);
  const y1 = Math.min(rawY1, rawY2);
  const y2 = Math.max(rawY1, rawY2);

  let mode: Exclude<SomCoordSpace, "auto"> = coordSpace === "auto" ? "norm1000" : coordSpace;
  if (coordSpace === "auto") {
    if (x1 >= 0 && y1 >= 0 && x2 <= 1 && y2 <= 1 && (x2 > x1 || y2 > y1)) {
      mode = "norm1";
    } else if (
      imageSize &&
      imageSize.width > 0 &&
      imageSize.height > 0 &&
      (x2 > 1000 || y2 > 1000)
    ) {
      mode = "pixels";
    } else {
      mode = "norm1000";
    }
  }

  let leftRaw = 0;
  let topRaw = 0;
  let rightRaw = 0;
  let bottomRaw = 0;

  if (mode === "norm1") {
    leftRaw = x1 * 100;
    topRaw = y1 * 100;
    rightRaw = x2 * 100;
    bottomRaw = y2 * 100;
  } else if (mode === "pixels") {
    const w = imageSize && imageSize.width > 0 ? imageSize.width : 1920;
    const h = imageSize && imageSize.height > 0 ? imageSize.height : 1080;
    leftRaw = (x1 / w) * 100;
    topRaw = (y1 / h) * 100;
    rightRaw = (x2 / w) * 100;
    bottomRaw = (y2 / h) * 100;
  } else {
    leftRaw = x1 / 10;
    topRaw = y1 / 10;
    rightRaw = x2 / 10;
    bottomRaw = y2 / 10;
  }

  const leftPct = clampPct(leftRaw);
  const topPct = clampPct(topRaw);
  const rightPct = clampPct(rightRaw);
  const bottomPct = clampPct(bottomRaw);

  return {
    leftPct,
    topPct,
    widthPct: Math.max(0, rightPct - leftPct),
    heightPct: Math.max(0, bottomPct - topPct),
  };
}

/** Parses unknown WS payload `som_boxes` into a sanitized SomBox array. */
export function parseSomBoxes(raw: unknown): SomBox[] {
  if (!Array.isArray(raw)) return [];
  const out: SomBox[] = [];
  for (const item of raw) {
    if (!item || typeof item !== "object") continue;
    const rec = item as Record<string, unknown>;
    const id = typeof rec.id === "number" && Number.isFinite(rec.id) ? rec.id : Number(rec.id);
    if (!Number.isFinite(id)) continue;
    const bboxRaw = Array.isArray(rec.bbox_norm1000) && rec.bbox_norm1000.length >= 4
      ? rec.bbox_norm1000
      : rec.bbox;
    if (!Array.isArray(bboxRaw) || bboxRaw.length < 4) continue;
    const nums = bboxRaw.slice(0, 4).map((v) => Number(v));
    if (nums.some((n) => !Number.isFinite(n))) continue;
    const label = typeof rec.label === "string" ? rec.label : String(rec.label ?? "");
    const controlType =
      typeof rec.control_type === "string" && rec.control_type.trim()
        ? rec.control_type.trim()
        : undefined;
    out.push({
      id,
      label,
      control_type: controlType,
      bbox: [nums[0], nums[1], nums[2], nums[3]],
    });
  }
  return out;
}

/** Formats tooltip text for a SoM bounding box. */
export function formatSomTooltip(box: Pick<SomBox, "id" | "label" | "control_type">): string {
  const base = `[${box.id}] ${box.label || "Element"}`;
  return box.control_type ? `${base} • ${box.control_type}` : base;
}
