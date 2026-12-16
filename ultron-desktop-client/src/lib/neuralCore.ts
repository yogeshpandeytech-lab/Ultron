export type NeuralCoreState =
  | "idle"
  | "listening"
  | "thinking"
  | "executing"
  | "shielded"
  | "fallback";

export interface NeuralCorePalette {
  primary: string;
  secondary: string;
  accent: string;
  glow: string;
  label: string;
  ringSpeed: number;
}

export const NEURAL_CORE_PALETTES: Record<NeuralCoreState, NeuralCorePalette> = {
  idle: {
    primary: "#4cc9f0",
    secondary: "#7b6cff",
    accent: "#ff5d73",
    glow: "rgba(76, 201, 240, 0.35)",
    label: "STANDBY",
    ringSpeed: 0.45,
  },
  listening: {
    primary: "#38f2ff",
    secondary: "#3ddc97",
    accent: "#4cc9f0",
    glow: "rgba(56, 242, 255, 0.52)",
    label: "LISTENING",
    ringSpeed: 0.9,
  },
  thinking: {
    primary: "#9b8cff",
    secondary: "#4cc9f0",
    accent: "#ff7eb6",
    glow: "rgba(155, 140, 255, 0.55)",
    label: "REASONING",
    ringSpeed: 1.55,
  },
  executing: {
    primary: "#ff5d73",
    secondary: "#4cc9f0",
    accent: "#ffb84d",
    glow: "rgba(255, 93, 115, 0.52)",
    label: "EXECUTING",
    ringSpeed: 1.85,
  },
  shielded: {
    primary: "#3ddc97",
    secondary: "#1f9d76",
    accent: "#ffb84d",
    glow: "rgba(61, 220, 151, 0.48)",
    label: "SHIELDED",
    ringSpeed: 0.35,
  },
  fallback: {
    primary: "#ffb84d",
    secondary: "#ff5d73",
    accent: "#ffe08a",
    glow: "rgba(255, 184, 77, 0.55)",
    label: "FALLBACK",
    ringSpeed: 1.2,
  },
};

export function clampAudioLevel(level: unknown): number {
  if (typeof level !== "number" || !Number.isFinite(level)) return 0;
  return Math.max(0, Math.min(1, level));
}

export function getNeuralCorePalette(state: NeuralCoreState): NeuralCorePalette {
  return NEURAL_CORE_PALETTES[state] ?? NEURAL_CORE_PALETTES.idle;
}

export function mapStatusToNeuralCoreState(
  status: string,
  opts?: { recording?: boolean; shielded?: boolean; fallback?: boolean },
): NeuralCoreState {
  if (opts?.shielded) return "shielded";
  if (opts?.fallback) return "fallback";
  if (opts?.recording) return "listening";

  const norm = (status || "idle").trim().toLowerCase();
  if (norm === "listening" || norm === "rec") return "listening";
  if (norm === "thinking" || norm === "processing") return "thinking";
  if (norm === "executing" || norm === "working" || norm === "running" || norm === "speaking") {
    return "executing";
  }
  if (norm === "shielded" || norm === "viewed") return "shielded";
  if (norm === "fallback" || norm === "interrupted") return "fallback";
  return "idle";
}
