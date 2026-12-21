import { useState } from "react";
import type { LiveView as Live } from "../hooks/NexusProvider";
import { BRAND } from "../lib/brand";
import {
  formatSomTooltip,
  scaleSomBoxToPercent,
  type SomBox,
  type SomImageSize,
} from "../lib/somOverlay";

export type { SomBox };

/** The screenshot ULTRON is acting on, with the chosen click target and toggleable SoM overlays. */
export function LiveViewPanel({
  live,
  grounding,
  elements,
  somBoxes,
}: {
  live: Live;
  grounding: string;
  elements: number;
  somBoxes?: SomBox[];
}) {
  const [showSom, setShowSom] = useState(true);
  const [hoveredId, setHoveredId] = useState<number | null>(null);
  const [imageSize, setImageSize] = useState<SomImageSize | null>(null);

  const boxes = somBoxes ?? live.somBoxes ?? [];
  const label =
    grounding === "ui_element"
      ? "Exact UI element"
      : grounding === "snapped"
        ? "Snapped to element"
        : grounding === "vision"
          ? "Vision estimate"
          : "";

  return (
    <div className="live">
      <div className="live-frame">
        <img
          src={`data:image/jpeg;base64,${live.image}`}
          alt={`What ${BRAND.appName} sees`}
          onLoad={(e) => {
            const img = e.currentTarget;
            if (img.naturalWidth > 0 && img.naturalHeight > 0) {
              setImageSize({ width: img.naturalWidth, height: img.naturalHeight });
            }
          }}
        />
        {showSom &&
          boxes.map((box) => {
            const rect = scaleSomBoxToPercent(box.bbox, imageSize);
            const isHovered = hoveredId === box.id;
            const tooltip = formatSomTooltip(box);
            return (
              <div
                key={`${box.id}-${box.bbox.join(",")}`}
                className={`som-box${isHovered ? " hovered" : ""}`}
                style={{
                  left: `${rect.leftPct}%`,
                  top: `${rect.topPct}%`,
                  width: `${rect.widthPct}%`,
                  height: `${rect.heightPct}%`,
                }}
                title={tooltip}
                tabIndex={0}
                aria-label={tooltip}
                onMouseEnter={() => setHoveredId(box.id)}
                onMouseLeave={() => setHoveredId((cur) => (cur === box.id ? null : cur))}
                onFocus={() => setHoveredId(box.id)}
                onBlur={() => setHoveredId((cur) => (cur === box.id ? null : cur))}
              >
                <span className="som-tag">[{box.id}]</span>
                {isHovered && (
                  <>
                    <div className="som-tooltip" role="tooltip">
                      <strong>[{box.id}] {box.label || "Element"}</strong>
                      {box.control_type && <span className="som-type">{box.control_type}</span>}
                    </div>
                    <div className="som-coords" title="Bounding box coordinates (x, y, w, h)">
                      [{Math.round(box.bbox[0])}, {Math.round(box.bbox[1])}, {Math.round(box.bbox[2] - box.bbox[0])}, {Math.round(box.bbox[3] - box.bbox[1])}]
                    </div>
                  </>
                )}
              </div>
            );
          })}
        {live.x !== null && live.y !== null && (
          <span className="target" style={{ left: `${live.x / 10}%`, top: `${live.y / 10}%` }} />
        )}
      </div>
      <div className="row between small muted" style={{ marginTop: "6px", flexWrap: "wrap", gap: "8px" }}>
        <span>{elements > 0 ? `${elements} UI elements read` : "Vision only (no UI tree)"}</span>
        <div className="row" style={{ gap: "8px" }}>
          {boxes.length > 0 && (
            <button title="Show or hide numbered boxes around the buttons and fields ULTRON found on the screen"
              type="button"
              className={`ghost som-toggle-btn${showSom ? " active" : ""}`}
              onClick={() => setShowSom((v) => !v)}
              aria-pressed={showSom}
            >
              {showSom ? `Hide SoM [${boxes.length}]` : `Show SoM [${boxes.length}]`}
            </button>
          )}
          {label && <span className={`badge badge-${grounding}`}>{label}</span>}
        </div>
      </div>
    </div>
  );
}
