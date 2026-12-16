import { useEffect, useRef } from "react";
import {
  clampAudioLevel,
  getNeuralCorePalette,
  type NeuralCoreState,
} from "../lib/neuralCore";

export {
  clampAudioLevel,
  getNeuralCorePalette,
  mapStatusToNeuralCoreState,
  NEURAL_CORE_PALETTES,
  type NeuralCorePalette,
  type NeuralCoreState,
} from "../lib/neuralCore";

export interface NeuralCoreCanvasProps {
  state: NeuralCoreState;
  audioLevel?: number;
  size?: number;
  className?: string;
}

interface Particle {
  angle: number;
  radiusRatio: number;
  speed: number;
  size: number;
  phase: number;
}

const PARTICLE_COUNT = 28;
const SPECTRUM_BARS = 36;

function createParticles(): Particle[] {
  const list: Particle[] = [];
  for (let i = 0; i < PARTICLE_COUNT; i += 1) {
    list.push({
      angle: (i / PARTICLE_COUNT) * Math.PI * 2,
      radiusRatio: 0.28 + ((i * 37) % 55) / 100,
      speed: (i % 2 === 0 ? 1 : -1) * (0.25 + ((i * 19) % 45) / 100),
      size: 1 + (i % 3) * 0.65,
      phase: i * 0.7,
    });
  }
  return list;
}

/**
 * 2050 ULTRON Neural Core HTML5 Canvas.
 * Renders concentric rotating orbital rings, a neural particle field, and an
 * audio-reactive radial spectrum at 60fps while respecting prefers-reduced-motion.
 */
export function NeuralCoreCanvas({
  state,
  audioLevel = 0,
  size = 136,
  className = "",
}: NeuralCoreCanvasProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const propsRef = useRef({ state, audioLevel, size });
  const particlesRef = useRef<Particle[]>(createParticles());

  useEffect(() => {
    propsRef.current = { state, audioLevel, size };
  }, [state, audioLevel, size]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const reducedMotion =
      typeof window !== "undefined" &&
      typeof window.matchMedia === "function" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    let raf = 0;
    let lastTime = performance.now();
    let elapsed = 0;

    const drawFrame = (t: number) => {
      const { state: st, audioLevel: lvl, size: dim } = propsRef.current;
      const palette = getNeuralCorePalette(st);
      const energy = clampAudioLevel(lvl);

      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const pxSize = Math.max(32, Math.round(dim * dpr));
      if (canvas.width !== pxSize || canvas.height !== pxSize) {
        canvas.width = pxSize;
        canvas.height = pxSize;
      }

      ctx.save();
      ctx.scale(dpr, dpr);
      ctx.clearRect(0, 0, dim, dim);

      const cx = dim / 2;
      const cy = dim / 2;
      const rMax = dim * 0.48;

      // Obsidian chamber backdrop
      const bgGrad = ctx.createRadialGradient(cx, cy, rMax * 0.08, cx, cy, rMax);
      bgGrad.addColorStop(0, "rgba(18, 34, 68, 0.92)");
      bgGrad.addColorStop(0.68, "rgba(7, 12, 24, 0.96)");
      bgGrad.addColorStop(1, "rgba(4, 7, 15, 0.98)");
      ctx.beginPath();
      ctx.arc(cx, cy, rMax, 0, Math.PI * 2);
      ctx.fillStyle = bgGrad;
      ctx.fill();

      // Subtle holographic grid halo
      const haloGrad = ctx.createRadialGradient(cx, cy, rMax * 0.12, cx, cy, rMax * 0.85);
      haloGrad.addColorStop(0, palette.glow);
      haloGrad.addColorStop(1, "rgba(0, 0, 0, 0)");
      ctx.beginPath();
      ctx.arc(cx, cy, rMax * 0.85, 0, Math.PI * 2);
      ctx.fillStyle = haloGrad;
      ctx.fill();

      const motionFactor = reducedMotion ? 0 : palette.ringSpeed;

      // Concentric rotating orbital rings
      const rings = [
        { radius: rMax * 0.9, width: 1.2, dash: [14, 7, 4, 7], dir: 1, color: palette.primary, alpha: 0.5 },
        { radius: rMax * 0.74, width: 1.7, dash: [22, 11, 8, 11], dir: -1, color: palette.secondary, alpha: 0.72 },
        { radius: rMax * 0.56, width: 1.1, dash: [8, 6], dir: 1, color: palette.accent, alpha: 0.6 },
      ];

      rings.forEach((ring, idx) => {
        ctx.save();
        ctx.translate(cx, cy);
        ctx.rotate(t * motionFactor * (0.45 + idx * 0.22) * ring.dir);
        ctx.beginPath();
        ctx.setLineDash(ring.dash);
        ctx.arc(0, 0, ring.radius, 0, Math.PI * 2);
        ctx.strokeStyle = ring.color;
        ctx.globalAlpha = ring.alpha;
        ctx.lineWidth = Math.max(1, (dim / 136) * ring.width);
        ctx.stroke();

        // Orbital node marker
        ctx.setLineDash([]);
        ctx.beginPath();
        ctx.arc(ring.radius, 0, Math.max(1.4, dim * 0.016), 0, Math.PI * 2);
        ctx.fillStyle = idx === 1 ? palette.accent : palette.primary;
        ctx.globalAlpha = 0.92;
        ctx.fill();
        ctx.restore();
      });

      // Audio-reactive radial spectrum
      const spectrumBaseR = rMax * 0.38;
      const barMaxLen = rMax * (0.14 + energy * 0.26);
      ctx.save();
      ctx.translate(cx, cy);
      for (let i = 0; i < SPECTRUM_BARS; i += 1) {
        const theta = (i / SPECTRUM_BARS) * Math.PI * 2 + (reducedMotion ? 0 : t * 0.25);
        const harmonic = reducedMotion
          ? 0.25 + energy * 0.75
          : 0.25 + 0.35 * Math.abs(Math.sin(t * 4.8 + i * 0.55)) + energy * 0.85;
        const len = Math.max(2, barMaxLen * Math.min(1.15, harmonic));
        const x1 = Math.cos(theta) * spectrumBaseR;
        const y1 = Math.sin(theta) * spectrumBaseR;
        const x2 = Math.cos(theta) * (spectrumBaseR + len);
        const y2 = Math.sin(theta) * (spectrumBaseR + len);

        ctx.beginPath();
        ctx.moveTo(x1, y1);
        ctx.lineTo(x2, y2);
        ctx.strokeStyle = i % 3 === 0 ? palette.accent : palette.primary;
        ctx.globalAlpha = 0.32 + energy * 0.55;
        ctx.lineWidth = Math.max(1, dim * 0.012);
        ctx.lineCap = "round";
        ctx.stroke();
      }
      ctx.restore();

      // Neural particle field
      particlesRef.current.forEach((p) => {
        const angle = p.angle + (reducedMotion ? 0 : t * p.speed * (0.6 + palette.ringSpeed * 0.4));
        const wobble = reducedMotion ? 0 : Math.sin(t * 2.2 + p.phase) * 0.04;
        const dist = rMax * Math.min(0.9, Math.max(0.24, p.radiusRatio + wobble + energy * 0.06));
        const px = cx + Math.cos(angle) * dist;
        const py = cy + Math.sin(angle) * dist;

        ctx.beginPath();
        ctx.arc(px, py, Math.max(0.8, (dim / 136) * p.size), 0, Math.PI * 2);
        ctx.fillStyle = p.phase % 2 > 1 ? palette.secondary : palette.primary;
        ctx.globalAlpha = 0.45 + energy * 0.4;
        ctx.fill();
      });

      // Central core pulse ring
      const coreR = rMax * (0.25 + energy * 0.06);
      ctx.beginPath();
      ctx.arc(cx, cy, coreR, 0, Math.PI * 2);
      ctx.fillStyle = palette.glow;
      ctx.globalAlpha = 0.4 + energy * 0.4;
      ctx.fill();
      ctx.lineWidth = Math.max(1.1, dim * 0.013);
      ctx.strokeStyle = palette.primary;
      ctx.globalAlpha = 0.85;
      ctx.stroke();

      ctx.restore();
    };

    const tick = (now: number) => {
      raf = window.requestAnimationFrame(tick);
      if (document.hidden) return;
      const st = propsRef.current.state;
      // Idle orb renders at crisp low-power ~4 FPS (250ms) so GPU/CPU stay cool; active states run at ~30 FPS.
      const minIntervalMs = st === "idle" ? 250 : 33;
      const dtMs = now - lastTime;
      if (dtMs < minIntervalMs) return;
      const dt = Math.min(0.25, Math.max(0, dtMs / 1000));
      lastTime = now;
      elapsed += dt;
      drawFrame(elapsed);
    };

    drawFrame(0);
    if (!reducedMotion) {
      raf = window.requestAnimationFrame(tick);
    }

    return () => {
      if (raf) window.cancelAnimationFrame(raf);
    };
  }, []);

  return (
    <canvas
      ref={canvasRef}
      className={`neural-core-canvas ${className}`.trim()}
      style={{ width: size, height: size, display: "block" }}
      aria-hidden="true"
    />
  );
}
