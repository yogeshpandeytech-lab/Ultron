import { useEffect, useId, useRef, useState, type CSSProperties } from "react";
import { NeuralCoreCanvas } from "./NeuralCoreCanvas";
import { getNeuralCorePalette, mapStatusToNeuralCoreState } from "../lib/neuralCore";

export type UltronAvatarState =
  | "idle"
  | "listening"
  | "thinking"
  | "processing"
  | "working"
  | "speaking"
  | "interrupted"
  | "viewed"
  | "rec";

export interface UltronAvatarProps {
  status: string;
  recording?: boolean;
  level?: number;
  size?: "sm" | "lg";
  interactive?: boolean;
  shielded?: boolean;
  fallback?: boolean;
}

const VALID_STATES = new Set<string>([
  "idle",
  "listening",
  "thinking",
  "processing",
  "working",
  "speaking",
  "interrupted",
  "viewed",
  "rec",
]);

function normalizeAvatarState(status: string, recording: boolean): UltronAvatarState {
  if (recording) return "rec";
  const normalized = (status || "idle").toLowerCase();
  return (VALID_STATES.has(normalized) ? normalized : "idle") as UltronAvatarState;
}

/**
 * 2050 ULTRON Neural Core HUD Avatar.
 * Features concentric spinning telemetry rings, audio-level reactive core pulse,
 * state-driven color harmonics, interactive 3D tilt, and reduced-motion support.
 */
export function UltronAvatar({
  status,
  recording = false,
  level = 0,
  size = "lg",
  interactive = false,
  shielded = false,
  fallback = false,
}: UltronAvatarProps) {
  const uid = useId().replace(/:/g, "");
  const wrapRef = useRef<HTMLDivElement>(null);
  const rigRef = useRef<HTMLDivElement>(null);
  const coreRef = useRef<SVGGElement>(null);
  const pulseRingRef = useRef<SVGCircleElement>(null);
  const barsRef = useRef<(HTMLSpanElement | null)[]>([]);

  const [pointer, setPointer] = useState({ dx: 0, dy: 0 });
  const pointerRef = useRef({ dx: 0, dy: 0 });
  const stateRef = useRef({ status, recording, level });

  useEffect(() => {
    stateRef.current = { status, recording, level };
  }, [status, recording, level]);

  useEffect(() => {
    pointerRef.current = pointer;
  }, [pointer]);

  useEffect(() => {
    if (!interactive) return;
    const reduced =
      typeof window !== "undefined" &&
      typeof window.matchMedia === "function" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reduced) return;

    const onMove = (e: PointerEvent) => {
      const el = wrapRef.current;
      if (!el) return;
      const r = el.getBoundingClientRect();
      const cx = r.left + r.width / 2;
      const cy = r.top + r.height / 2;
      const dx = Math.max(-1, Math.min(1, (e.clientX - cx) / 260));
      const dy = Math.max(-1, Math.min(1, (e.clientY - cy) / 260));
      setPointer({ dx, dy });
    };
    const onLeave = () => setPointer({ dx: 0, dy: 0 });
    window.addEventListener("pointermove", onMove, { passive: true });
    window.addEventListener("pointerleave", onLeave);
    return () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerleave", onLeave);
    };
  }, [interactive]);

  useEffect(() => {
    let raf = 0;
    let lastDrawAt = 0;
    const reducedMotion =
      typeof window !== "undefined" &&
      typeof window.matchMedia === "function" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    const tick = (now: number) => {
      raf = window.requestAnimationFrame(tick);
      if (document.hidden) return;
      const { status: st, recording: rec, level: lvl } = stateRef.current;
      const active = normalizeAvatarState(st, rec);
      if (active === "idle" && now - lastDrawAt < 250) return;
      if (active !== "idle" && now - lastDrawAt < 33) return;
      lastDrawAt = now;
      const t = now / 1000;
      const clampedLevel = Math.max(0, Math.min(1, Number.isFinite(lvl) ? lvl : 0));
      const { dx, dy } = pointerRef.current;

      const motionScale = reducedMotion ? 0 : 1;
      let rx = -dy * 8 * motionScale;
      let ry = dx * 10 * motionScale;
      let coreScale = 1 + Math.sin(t * 1.8) * 0.03 * motionScale;
      let pulseScale = 1 + clampedLevel * 0.24;
      let pulseOpacity = 0.28 + clampedLevel * 0.55;

      if (active === "listening" || active === "rec") {
        coreScale += 0.04 + clampedLevel * 0.14;
        pulseScale = 1.04 + clampedLevel * 0.28;
        pulseOpacity = 0.45 + clampedLevel * 0.5;
      } else if (active === "thinking" || active === "processing" || active === "working") {
        rx += Math.sin(t * 1.4) * 3.5 * motionScale;
        ry += Math.cos(t * 1.1) * 4.5 * motionScale;
        coreScale += (0.04 + Math.sin(t * 3.6) * 0.04) * motionScale;
        pulseScale = 1.02 + Math.sin(t * 3.2) * 0.08 * motionScale;
        pulseOpacity = 0.55;
      } else if (active === "speaking") {
        const cadence =
          0.45 +
          0.3 * Math.sin(t * 11.2) +
          0.2 * Math.sin(t * 17.3 + 0.7) +
          clampedLevel * 0.5;
        const speechEnergy = Math.max(0.1, Math.min(1, cadence));
        coreScale += speechEnergy * 0.12;
        pulseScale = 1.04 + speechEnergy * 0.22;
        pulseOpacity = 0.4 + speechEnergy * 0.5;
      } else if (active === "interrupted") {
        coreScale = 0.96;
        pulseOpacity = 0.65;
      } else if (active === "viewed") {
        coreScale += Math.sin(t * 4.0) * 0.04 * motionScale;
        pulseOpacity = 0.7;
      }

      if (rigRef.current) {
        rigRef.current.style.transform = `perspective(560px) rotateX(${rx.toFixed(2)}deg) rotateY(${ry.toFixed(2)}deg)`;
      }
      if (coreRef.current) {
        coreRef.current.style.transform = `scale(${coreScale.toFixed(3)})`;
      }
      if (pulseRingRef.current) {
        pulseRingRef.current.style.transform = `scale(${pulseScale.toFixed(3)})`;
        pulseRingRef.current.style.opacity = pulseOpacity.toFixed(2);
      }

      if (active === "speaking" || active === "rec") {
        const barWeights = [0.65, 0.92, 1.0, 0.88, 0.62];
        barsRef.current.forEach((bar, i) => {
          if (!bar) return;
          const wave = reducedMotion
            ? 0.55 + clampedLevel * 0.45
            : 0.35 +
              0.42 * Math.abs(Math.sin(t * (7.5 + i * 1.9) + i * 0.8)) +
              clampedLevel * 0.65;
          const h = Math.max(3, Math.min(13, Math.round(wave * barWeights[i] * 12)));
          bar.style.height = `${h}px`;
        });
      }
    };

    raf = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(raf);
  }, []);

  const activeState = normalizeAvatarState(status, recording);
  const coreState = mapStatusToNeuralCoreState(status, { recording, shielded, fallback });
  const palette = getNeuralCorePalette(coreState);
  const canvasSize = size === "sm" ? 56 : 136;
  const bgId = `ultron-chamber-${uid}`;
  const coreGradId = `ultron-core-${uid}`;

  const paletteVars = {
    "--ultron-core-primary": palette.primary,
    "--ultron-core-secondary": palette.secondary,
    "--ultron-core-accent": palette.accent,
  } as CSSProperties;

  return (
    <div
      ref={wrapRef}
      className={`ultron-avatar ultron-${size} ultron-state-${activeState} ultron-core-${coreState}`}
      style={paletteVars}
      role="img"
      aria-label={`ULTRON Neural Core (${coreState})`}
    >
      <div className="ultron-rim" aria-hidden="true" />
      <div className="ultron-frame">
        <NeuralCoreCanvas
          state={coreState}
          audioLevel={level}
          size={canvasSize}
          className="ultron-neural-canvas"
        />
        <div ref={rigRef} className="ultron-rig">
          <svg
            className="ultron-hud-svg"
            viewBox="0 0 120 120"
            fill="none"
            aria-hidden="true"
          >
            <defs>
              <radialGradient id={bgId} cx="50%" cy="45%" r="55%">
                <stop offset="0%" stopColor="#132244" />
                <stop offset="68%" stopColor="#080e1d" />
                <stop offset="100%" stopColor="#04070f" />
              </radialGradient>
              <radialGradient id={coreGradId} cx="42%" cy="38%" r="60%">
                <stop offset="0%" stopColor="#d7fcff" />
                <stop offset="42%" stopColor="var(--ultron-core-primary, #4cc9f0)" />
                <stop offset="100%" stopColor="var(--ultron-core-secondary, #7b6cff)" />
              </radialGradient>
            </defs>

            <circle cx="60" cy="60" r="58" fill={`url(#${bgId})`} fillOpacity="0.18" />

            {/* Ambient reactive pulse halo */}
            <circle
              ref={pulseRingRef}
              cx="60"
              cy="60"
              r="30"
              className="ultron-pulse-ring"
              stroke="var(--ultron-core-primary, #4cc9f0)"
              strokeWidth="1.5"
              style={{ transformOrigin: "60px 60px" }}
            />

            {/* Outer telemetry degree ring */}
            <g className="ultron-ring ultron-ring-outer" style={{ transformOrigin: "60px 60px" }}>
              <circle
                cx="60"
                cy="60"
                r="52"
                stroke="var(--ultron-core-primary, #4cc9f0)"
                strokeWidth="1.2"
                strokeOpacity="0.45"
                strokeDasharray="16 6 4 6 24 8"
              />
              <circle cx="60" cy="8" r="1.8" fill="var(--ultron-core-accent, #ff5d73)" />
              <circle cx="60" cy="112" r="1.8" fill="var(--ultron-core-primary, #4cc9f0)" />
              <circle cx="8" cy="60" r="1.5" fill="var(--ultron-core-primary, #4cc9f0)" opacity="0.7" />
              <circle cx="112" cy="60" r="1.5" fill="var(--ultron-core-primary, #4cc9f0)" opacity="0.7" />
            </g>

            {/* Mid counter-rotating tactical arc */}
            <g className="ultron-ring ultron-ring-mid" style={{ transformOrigin: "60px 60px" }}>
              <circle
                cx="60"
                cy="60"
                r="42"
                stroke="var(--ultron-core-secondary, #7b6cff)"
                strokeWidth="1.8"
                strokeOpacity="0.7"
                strokeDasharray="28 12 10 12"
                strokeLinecap="round"
              />
              <path
                d="M60 18 L63 23 L57 23 Z"
                fill="var(--ultron-core-accent, #ff5d73)"
                opacity="0.9"
              />
            </g>

            {/* Inner hexagonal synaptic lattice */}
            <g className="ultron-ring ultron-ring-inner" style={{ transformOrigin: "60px 60px" }}>
              <polygon
                points="60,26 89,43 89,77 60,94 31,77 31,43"
                stroke="var(--ultron-core-primary, #4cc9f0)"
                strokeOpacity="0.45"
                strokeWidth="1.2"
              />
              <circle cx="60" cy="26" r="1.8" fill="var(--ultron-core-primary, #4cc9f0)" />
              <circle cx="89" cy="43" r="1.8" fill="var(--ultron-core-secondary, #7b6cff)" />
              <circle cx="89" cy="77" r="1.8" fill="var(--ultron-core-primary, #4cc9f0)" />
              <circle cx="60" cy="94" r="1.8" fill="var(--ultron-core-accent, #ff5d73)" />
              <circle cx="31" cy="77" r="1.8" fill="var(--ultron-core-primary, #4cc9f0)" />
              <circle cx="31" cy="43" r="1.8" fill="var(--ultron-core-secondary, #7b6cff)" />
            </g>

            {/* Central ULTRON Neural Core */}
            <g
              ref={coreRef}
              className="ultron-core-group"
              style={{ transformOrigin: "60px 60px" }}
            >
              <circle
                cx="60"
                cy="60"
                r="20"
                fill={`url(#${coreGradId})`}
                fillOpacity="0.22"
                stroke="var(--ultron-core-primary, #4cc9f0)"
                strokeWidth="1.6"
              />
              {/* Precision ULTRON U-visor crest */}
              <path
                d="M49 50 L53.5 50 L53.5 62.5 L60 68 L66.5 62.5 L66.5 50 L71 50 L71 64.5 L60 74 L49 64.5 Z"
                fill="#0b1328"
                stroke="var(--ultron-core-primary, #4cc9f0)"
                strokeWidth="1.6"
                strokeLinejoin="round"
              />
              <polygon
                points="60,52 64.5,58.5 60,65 55.5,58.5"
                fill="var(--ultron-core-accent, #ff5d73)"
              />
              <circle cx="60" cy="58.5" r="2.2" fill="#e6fbff" />
            </g>
          </svg>
        </div>

        {(activeState === "speaking" || activeState === "rec") && (
          <div className="ultron-voice-bars" aria-hidden="true">
            {[0, 1, 2, 3, 4].map((idx) => (
              <span
                key={idx}
                ref={(el) => {
                  barsRef.current[idx] = el;
                }}
              />
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
