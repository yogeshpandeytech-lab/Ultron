import { isTauri, tauriInvoke } from "../lib/tauri.ts";
import { ensureFrameUnderLimit } from "../lib/remoteViewing.ts";
import { finishScan, getPrivacySettings, runScanLight, runScanRaw, type AllowlistEntry, type UiElement, type UiScan } from "./uiScan.ts";

interface ScreenObservation {
  primaryBase64?: string | null;
  primaryPhysicalWidth: number;
  primaryPhysicalHeight: number;
  primaryScaleFactor: number;
  primaryLlmWidth: number;
  primaryLlmHeight: number;
}

/** A screenshot plus the accessibility tree of what is on screen (both physical-pixel based). */
export interface Frame {
  image_base64: string;
  physical_width: number;
  physical_height: number;
  scale_factor: number;
  llm_image_width: number;
  llm_image_height: number;
  ui_elements: UiElement[];
  foreground: string;
  process_name?: string;
  allowlist?: (string | AllowlistEntry)[];
  denylist?: string[];
  blocked?: "sensitive_window" | "foreground_indeterminate" | null;
  ui_scan_ms: number;
  ui_scan_error?: string;
}

export interface CommandResult {
  success: boolean;
  data?: unknown;
  error?: string;
  screenshot?: Frame;
}

const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));

const isDebugFrame = () =>
  Boolean(
    (typeof window !== "undefined" &&
      ((window as unknown as { __DEBUG__?: boolean }).__DEBUG__ ||
        window.localStorage?.getItem("DEBUG_FRAME") === "1")) ||
      import.meta.env?.VITE_DEBUG_FRAME === "true"
  );

/**
 * Target screen streaming frame capture.
 * CRITICAL PRIVACY & SHIELD INVARIANT:
 * Runs Shield light scan BEFORE invoking pixel capture (computer_observe).
 * If window is sensitive or blocked, or window title/process is empty/unknown,
 * returns immediately with blocked status and ZERO pixel capture.
 */
export async function captureStreamingTargetFrame(): Promise<{
  image_base64: string;
  foreground: string;
  process_name: string;
  class_name?: string;
  blocked: string | null;
}> {
  // 1. High-speed native Rust video stream capture (<12ms, 0 CPU, native shield check)
  if (isTauri()) {
    try {
      const res = await tauriInvoke<{
        data: string;
        foreground: string;
        process_name: string;
        class_name?: string;
        blocked?: string | null;
      }>("capture_streaming_frame");
      if (res) {
        return {
          image_base64: res.data ? ensureFrameUnderLimit(res.data) : "",
          foreground: res.foreground || "",
          process_name: res.process_name || "",
          class_name: res.class_name || "",
          blocked: res.blocked || null,
        };
      }
    } catch {
      // fallback if native command fails
    }
  }

  // 2. Fallback for non-desktop / browser simulation
  const light = await runScanLight();
  if (light.blocked || (!light.foreground && !light.process_name)) {
    return {
      image_base64: "",
      foreground: light.foreground || "",
      process_name: light.process_name || "",
      blocked: light.blocked || "sensitive_window",
    };
  }

  const obs = await tauriInvoke<ScreenObservation>("computer_observe");
  if (!obs?.primaryBase64) {
    throw new Error("Screen capture unavailable (desktop app required)");
  }

  const safeData = ensureFrameUnderLimit(obs.primaryBase64);

  return {
    image_base64: safeData,
    foreground: light.foreground,
    process_name: light.process_name || "",
    blocked: null,
  };
}

/** Captures the primary screen and (in parallel) reads its UI elements. */
export async function captureFrame(withUi = true): Promise<Frame> {
  const [obs, raw] = await Promise.all([
    tauriInvoke<ScreenObservation>("computer_observe"),
    withUi ? runScanRaw() : Promise.resolve({ output: null, ms: 0 }),
  ]);
  if (!obs?.primaryBase64) throw new Error("Screen capture unavailable (desktop app required)");
  const w = obs.primaryPhysicalWidth;
  const h = obs.primaryPhysicalHeight;

  let scan: UiScan;
  if (withUi) {
    scan = finishScan(raw, w, h);
    // If full scan failed, timed out, or foreground could not be determined, run light scan as fallback
    if (scan.error || (!scan.foreground && !scan.process_name)) {
      const light = await runScanLight();
      if (light.blocked) {
        return {
          image_base64: "",
          physical_width: w,
          physical_height: h,
          scale_factor: obs.primaryScaleFactor,
          llm_image_width: 0,
          llm_image_height: 0,
          ui_elements: [],
          foreground: light.foreground,
          process_name: light.process_name,
          blocked: light.blocked,
          ui_scan_ms: scan.ms,
          ui_scan_error: light.error || scan.error,
        };
      }
      scan.foreground = light.foreground;
      scan.process_name = light.process_name;
    }
  } else {
    // withUi is false (e.g. Chat Attach screenshot) -> ALWAYS verify foreground via light scan!
    const light = await runScanLight();
    if (light.blocked) {
      return {
        image_base64: "",
        physical_width: w,
        physical_height: h,
        scale_factor: obs.primaryScaleFactor,
        llm_image_width: 0,
        llm_image_height: 0,
        ui_elements: [],
        foreground: light.foreground,
        process_name: light.process_name,
        blocked: light.blocked,
        ui_scan_ms: 0,
        ui_scan_error: light.error,
      };
    }
    scan = {
      elements: [],
      foreground: light.foreground,
      process_name: light.process_name,
      ms: 0,
      blocked: null,
    };
  }

  const fgInfo = isDebugFrame() ? ` (fg: "${scan.foreground || "none"}")` : "";
  console.log(`[Frame] ${w}x${h} scale=${obs.primaryScaleFactor} | UI: ${scan.elements.length} elements in ${scan.ms}ms${fgInfo}`);

  const privacy = getPrivacySettings();
  if (scan.blocked) {
    console.warn(`[Frame] Capture blocked (${scan.blocked}): "${scan.foreground}" (${scan.process_name || ""}). Scrubbed.`);
    return {
      image_base64: "",
      physical_width: w,
      physical_height: h,
      scale_factor: obs.primaryScaleFactor,
      llm_image_width: 0,
      llm_image_height: 0,
      ui_elements: [],
      foreground: scan.foreground,
      process_name: scan.process_name,
      allowlist: privacy.allowlist,
      denylist: privacy.denylist,
      blocked: scan.blocked,
      ui_scan_ms: scan.ms,
      ui_scan_error: scan.error,
    };
  }

  return {
    image_base64: obs.primaryBase64,
    physical_width: w,
    physical_height: h,
    scale_factor: obs.primaryScaleFactor,
    llm_image_width: obs.primaryLlmWidth,
    llm_image_height: obs.primaryLlmHeight,
    ui_elements: scan.elements,
    foreground: scan.foreground,
    process_name: scan.process_name,
    allowlist: privacy.allowlist,
    denylist: privacy.denylist,
    blocked: null,
    ui_scan_ms: scan.ms,
    ui_scan_error: scan.error,
  };
}

// ---------------------------------------------------------------------------
// PowerShell helpers (all go through the Rust `safe_shell_exec` policy filter)
// ---------------------------------------------------------------------------

export const psq = (s: string) => `'${s.replace(/'/g, "''")}'`;

const str = (v: unknown): string => (typeof v === "string" ? v : "");
const pick = (p: Record<string, unknown>, ...keys: string[]): string => {
  for (const k of keys) if (str(p[k]).trim()) return str(p[k]).trim();
  return "";
};

/** Resolves a user path and refuses anything outside the user's profile folder. */
export function homePathPrelude(path: string): string {
  const rel = path.replace(/^%USERPROFILE%[\\/]?/i, "").replace(/^~[\\/]?/, "");
  return (
    `$h=$env:USERPROFILE;$p=[System.IO.Path]::GetFullPath([System.IO.Path]::Combine($h,${psq(rel)}));` +
    `if(-not $p.StartsWith($h,[System.StringComparison]::OrdinalIgnoreCase)){throw 'Path must be inside your user folder'}`
  );
}

const MAX_FILE_CHARS = 20000;

export function buildFileCommand(action: string, p: Record<string, unknown>): string {
  const path = pick(p, "path", "file", "filename", "file_path");
  if (!path) throw new Error(`Missing 'path' for ${action}`);
  const content = str(p.content ?? p.text ?? p.data);
  const pre = homePathPrelude(path);
  switch (action) {
    case "file.read":
      return `${pre};if(-not [System.IO.File]::Exists($p)){throw 'File not found'};$t=[System.IO.File]::ReadAllText($p);if($t.Length -gt ${MAX_FILE_CHARS}){$t.Substring(0,${MAX_FILE_CHARS})}else{$t}`;
    case "file.create":
    case "file.write": {
      if (content.length > MAX_FILE_CHARS) throw new Error(`Content too large (max ${MAX_FILE_CHARS} characters)`);
      const exists =
        action === "file.create"
          ? "if([System.IO.File]::Exists($p)){throw 'File already exists'}"
          : "if(-not [System.IO.File]::Exists($p)){throw 'File not found'}";
      return `${pre};${exists};[void][System.IO.Directory]::CreateDirectory([System.IO.Path]::GetDirectoryName($p));[System.IO.File]::WriteAllText($p,${psq(content)});'Saved '+$p`;
    }
    case "file.delete":
      return `${pre};if(-not [System.IO.File]::Exists($p)){throw 'File not found'};[System.IO.File]::Delete($p);'Removed '+$p`;
    default:
      throw new Error(`Unsupported file action: ${action}`);
  }
}

export function buildCloseAppCommand(p: Record<string, unknown>): string {
  const raw = pick(p, "app", "name", "process", "application");
  const name = raw.replace(/\.exe$/i, "");
  if (!/^[\w .-]{1,60}$/.test(name)) throw new Error("Invalid application name");
  return `Stop-Process -Name ${psq(name)} -ErrorAction Stop;'Closed '+${psq(name)}`;
}

/** How long to let the UI settle after an action before taking the verification screenshot. */
function settleMs(action: string): number {
  if (action.startsWith("app.") || action === "browser.open_url" || action === "web.search") return 1600;
  if (action === "input.type_text") return 400;
  return 650;
}

const NEEDS_DESKTOP = "This action needs the desktop app (run it with `npm run tauri dev`)";

async function dispatch(action: string, parameters: Record<string, unknown>): Promise<unknown> {
  switch (action) {
    case "system.screenshot": {
      const f = await captureFrame(true);
      return { status: "success", action, width: f.physical_width, height: f.physical_height, ui_elements: f.ui_elements.length, foreground: f.foreground };
    }
    case "system.info":
      return { status: "success", action, output: await tauriInvoke<unknown>("system_info") };
    case "app.close": {
      const out = await tauriInvoke<string>("safe_shell_exec", { command: buildCloseAppCommand(parameters) });
      return { status: "success", action, output: out };
    }
    case "file.read":
    case "file.create":
    case "file.write":
    case "file.delete": {
      const out = await tauriInvoke<string>("safe_shell_exec", { command: buildFileCommand(action, parameters) });
      return { status: "success", action, output: out };
    }
    default:
      return tauriInvoke<unknown>("execute_desktop_action", { action, parameters });
  }
}

interface ActiveExecution {
  reject: (err: Error) => void;
  timer?: number;
}

let activeExecution: ActiveExecution | null = null;
let isExecutionAborted = false;
let lastSyntheticActionAt = 0;

/** Returns true if a synthetic mouse/keyboard action ran within graceMs (prevents false human-takeover triggers). */
export function isSyntheticInputWindow(nowMs = Date.now(), graceMs = 650): boolean {
  return nowMs - lastSyntheticActionAt <= graceMs;
}

/** Fast O(1) sampled fingerprint for delta-frame deduplication in 20 FPS streaming. */
export function computeFrameFingerprint(base64: string, foreground: string, processName: string): string {
  const len = base64.length;
  if (len === 0) return `empty|${foreground}|${processName}`;
  const step = Math.max(1, Math.floor(len / 16));
  let sample = "";
  for (let i = 0; i < len && sample.length < 16; i += step) {
    sample += base64[i];
  }
  return `${len}:${sample}|${foreground}|${processName}`;
}

export async function releaseInputs(): Promise<void> {
  if (isTauri()) {
    try {
      await tauriInvoke("release_inputs");
    } catch (e) {
      console.warn("[Executor] release_inputs failed:", e);
    }
  }
}

export async function abortExecution(reason = "Emergency stop triggered"): Promise<void> {
  isExecutionAborted = true;
  if (activeExecution) {
    if (activeExecution.timer) {
      window.clearTimeout(activeExecution.timer);
    }
    activeExecution.reject(new Error(reason));
    activeExecution = null;
  }
  await releaseInputs();
}

export function resetExecutionAbort(): void {
  isExecutionAborted = false;
}

/** Runs one backend command on this PC and, when asked, attaches a verification screenshot. */
export async function executeCommand(
  action: string,
  parameters: Record<string, unknown>,
  requiresScreenshot: boolean,
): Promise<CommandResult> {
  if (isExecutionAborted) {
    return { success: false, error: "Command dropped: Emergency stop is active" };
  }
  if (!isTauri()) return { success: false, error: NEEDS_DESKTOP };

  return new Promise<CommandResult>((resolve) => {
    let settled = false;
    const currentActive: ActiveExecution = {
      reject: (err) => {
        if (!settled) {
          settled = true;
          resolve({ success: false, error: err.message });
        }
      },
    };
    activeExecution = currentActive;

    (async () => {
      try {
        if (action.startsWith("mouse.") || action.startsWith("keyboard.")) {
          lastSyntheticActionAt = Date.now();
        }
        const data = await dispatch(action, parameters);
        if (settled) return;

        const result: CommandResult = { success: true, data };
        if (requiresScreenshot) {
          await new Promise<void>((r) => {
            const ms = settleMs(action);
            currentActive.timer = window.setTimeout(r, ms);
          });
          if (settled) return;
          try {
            result.screenshot = await captureFrame(true);
          } catch {
            /* the backend falls back to a separate screen request */
          }
        }
        if (!settled) {
          settled = true;
          activeExecution = null;
          resolve(result);
        }
      } catch (e) {
        if (!settled) {
          settled = true;
          activeExecution = null;
          resolve({ success: false, error: errText(e) });
        }
      }
    })();
  });
}
