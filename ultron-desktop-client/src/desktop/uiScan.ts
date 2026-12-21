import { isTauri, tauriInvoke } from "../lib/tauri.ts";
import { MAX_ELEMENTS, UIA_SCRIPT } from "./uiaScript.ts";

/** One interactive control, in PHYSICAL screen pixels (what the input commands use). */
export interface UiElement {
  id: number;
  name: string;
  type: string;
  x: number;
  y: number;
  w: number;
  h: number;
  enabled: boolean;
  auto_id: string;
  is_password?: boolean;
}

export interface UiScan {
  elements: UiElement[];
  foreground: string;
  process_name?: string;
  blocked?: "sensitive_window" | null;
  ms: number;
  error?: string;
}

interface ScanJson {
  sw?: number;
  sh?: number;
  fg?: string;
  proc?: string;
  ms?: number;
  els?: { n?: string; t?: string; x: number; y: number; w: number; h: number; e?: boolean; a?: string; pwd?: boolean }[];
}

export const SCAN_TIMEOUT_MS = 20000;

function controlScore(el: { t?: string; e?: boolean; n?: string; a?: string }): number {
  let score = el.e !== false ? 1000 : 0;
  const t = String(el.t ?? "").toLowerCase();
  if (
    [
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
    ].includes(t)
  ) {
    score += 300;
  } else if (["button", "splitbutton"].includes(t)) {
    score += 200;
  } else {
    score += 100;
  }
  if (String(el.n ?? "").trim().length > 0) score += 50;
  if (String(el.a ?? "").trim().length > 0) score += 10;
  return score;
}

export const SENSITIVE_WINDOW_PATTERNS = [
  // Password managers
  /\b(?:1password|bitwarden|keepass(?:xc)?|lastpass|dashlane|enpass|nordpass|keeper|passwords?)\b/i,
  // Banking / payments
  /\b(?:chase|paypal|wells\s+fargo|bank\s+of\s+america|hdfc|icici|sbi|citibank|stripe|barclays|hsbc|venmo)\b/i,
  // Authenticators
  /\b(?:authenticator|authy|yubikey|duo\s+mobile)\b/i,
  // Mail apps
  /\b(?:outlook|thunderbird|mailspring|protonmail)\b/i,
];

export interface AllowlistEntry {
  process: string;
  title_regex?: string;
}

export function getPrivacySettings(): { allowlist: (string | AllowlistEntry)[]; denylist: string[] } {
  try {
    if (typeof window === "undefined" || !window.localStorage) {
      return { allowlist: [], denylist: [] };
    }
    const a = window.localStorage.getItem("jarvis_privacy_allowlist");
    const d = window.localStorage.getItem("jarvis_privacy_denylist");
    return {
      allowlist: a ? JSON.parse(a) : [],
      denylist: d ? JSON.parse(d) : [],
    };
  } catch {
    return { allowlist: [], denylist: [] };
  }
}

export function savePrivacySettings(settings: { allowlist: (string | AllowlistEntry)[]; denylist: string[] }): void {
  try {
    if (typeof window !== "undefined" && window.localStorage) {
      window.localStorage.setItem("jarvis_privacy_allowlist", JSON.stringify(settings.allowlist));
      window.localStorage.setItem("jarvis_privacy_denylist", JSON.stringify(settings.denylist));
    }
  } catch {
    // Ignore storage errors
  }
}

export async function syncPrivacySettingsFromBackend(baseUrl: string, token: string): Promise<void> {
  try {
    const res = await fetch(`${baseUrl}/api/v1/owner/privacy-settings`, {
      headers: { Authorization: `Bearer ${token}` },
    });
    if (res.ok) {
      const data = (await res.json()) as { allowlist?: (string | AllowlistEntry)[]; denylist?: string[] };
      savePrivacySettings({
        allowlist: data.allowlist || [],
        denylist: data.denylist || [],
      });
      return;
    }
    // Fail-closed: clear allowlist if response is not ok (blocked apps stay blocked)
    savePrivacySettings({ allowlist: [], denylist: getPrivacySettings().denylist });
  } catch {
    // Fail-closed: clear allowlist if backend unreachable (blocked apps stay blocked)
    savePrivacySettings({ allowlist: [], denylist: getPrivacySettings().denylist });
  }
}

function normalizeProcName(procName: string): string {
  let p = (procName || "").trim().toLowerCase();
  if (p.endsWith(".exe")) {
    p = p.slice(0, -4);
  }
  return p;
}

export function isSensitiveWindow(
  foregroundTitle: string,
  processName: string,
  allowlist?: (string | AllowlistEntry)[],
  denylist?: string[],
): boolean {
  const fg = foregroundTitle || "";
  const proc = processName || "";
  const combined = `${proc} ${fg}`.toLowerCase();

  const activeDeny = denylist ?? getPrivacySettings().denylist;
  for (const denied of activeDeny) {
    if (denied && combined.includes(denied.toLowerCase())) {
      return true;
    }
  }

  const activeAllow = allowlist ?? getPrivacySettings().allowlist;
  const normProc = normalizeProcName(proc);
  for (const entry of activeAllow) {
    let targetProc = "";
    let titleRegex: string | undefined;

    if (typeof entry === "string") {
      targetProc = entry;
    } else if (entry && typeof entry === "object") {
      targetProc = entry.process || "";
      titleRegex = entry.title_regex;
    }

    if (targetProc && normalizeProcName(targetProc) === normProc) {
      if (titleRegex) {
        try {
          const re = new RegExp(titleRegex, "i");
          if (re.test(fg)) {
            return false;
          }
        } catch {
          // Bad regex -> skip
        }
      } else {
        return false;
      }
    }
  }

  return SENSITIVE_WINDOW_PATTERNS.some((pat) => pat.test(fg) || pat.test(proc));
}

export const LIGHT_UIA_SCRIPT = [
  "$ErrorActionPreference='SilentlyContinue'",
  "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8",
  "Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes",
  "$AE=[System.Windows.Automation.AutomationElement]",
  "$TS=[System.Windows.Automation.TreeScope]",
  "$root=$AE::RootElement",
  "$fg='';$fgProc='';$fgWin=$null",
  "try{$p=$AE::FocusedElement;$w=[System.Windows.Automation.TreeWalker]::ControlViewWalker;while($p -ne $null){$par=$w.GetParent($p);if($par -eq $null -or $par.Equals($root)){break};$p=$par};if($p -ne $null -and -not $p.Equals($root)){$fgWin=$p;$fg=$p.Current.Name}}catch{}",
  "$wins=$root.FindAll($TS::Children,[System.Windows.Automation.Condition]::TrueCondition)",
  "if($fgWin -eq $null){foreach($w0 in $wins){$cl=$w0.Current.ClassName;$nm0=$w0.Current.Name;if($cl -ne 'Shell_TrayWnd' -and $nm0 -ne 'Taskbar' -and $cl -ne 'Progman' -and $cl -ne 'WorkerW' -and -not $w0.Current.IsOffscreen){$fgWin=$w0;$fg=$nm0;break}}}",
  "if($fgWin -ne $null){$fgPid=$fgWin.Current.ProcessId;try{$fgProc=(Get-Process -Id $fgPid -ErrorAction SilentlyContinue).ProcessName}catch{}}",
  "@{fg=[string]$fg;proc=[string]$fgProc}|ConvertTo-Json -Compress",
].join(";");

export interface LightScan {
  foreground: string;
  process_name: string;
  blocked: "sensitive_window" | "foreground_indeterminate" | null;
  error?: string;
}

let lastScanTime = 0;
let lastScanResult: LightScan = { foreground: "", process_name: "", blocked: null };
let isScanning = false;

async function runScanLightInternal(): Promise<LightScan> {
  const now = Date.now();
  try {
    const win = await tauriInvoke<{ title: string; process: string }>("get_active_window");
    if (win && (win.title || win.process)) {
      const fg = (win.title || "").slice(0, 120);
      const proc = (win.process || "").slice(0, 60);
      if (isSensitiveWindow(fg, proc)) {
        const res: LightScan = { foreground: fg, process_name: proc, blocked: "sensitive_window" };
        lastScanTime = now;
        lastScanResult = res;
        return res;
      }
      const res: LightScan = { foreground: fg, process_name: proc, blocked: null };
      lastScanTime = now;
      lastScanResult = res;
      return res;
    }
  } catch {
    // fallback if get_active_window is unavailable
  }

  const TIMEOUT = Symbol("timeout");
  try {
    const run = tauriInvoke<string>("safe_shell_exec", { command: LIGHT_UIA_SCRIPT });
    const timeout = new Promise<typeof TIMEOUT>((resolve) => window.setTimeout(() => resolve(TIMEOUT), 2500));
    const output = await Promise.race([run, timeout]);
    if (output === TIMEOUT || !output) {
      const res: LightScan = { foreground: "", process_name: "", blocked: "foreground_indeterminate", error: "Light scan timed out" };
      lastScanResult = res;
      lastScanTime = now;
      return res;
    }
    const start = output.indexOf("{");
    const end = output.lastIndexOf("}");
    if (start < 0 || end <= start) {
      const res: LightScan = { foreground: "", process_name: "", blocked: "foreground_indeterminate", error: "No JSON output" };
      lastScanResult = res;
      lastScanTime = now;
      return res;
    }
    const raw = JSON.parse(output.slice(start, end + 1)) as { fg?: string; proc?: string };
    const fg = String(raw.fg ?? "").slice(0, 120);
    const proc = String(raw.proc ?? "").slice(0, 60);
    if (!fg && !proc) {
      const res: LightScan = { foreground: "", process_name: "", blocked: "foreground_indeterminate", error: "Foreground undetermined" };
      lastScanResult = res;
      lastScanTime = now;
      return res;
    }
    if (isSensitiveWindow(fg, proc)) {
      const res: LightScan = { foreground: fg, process_name: proc, blocked: "sensitive_window" };
      lastScanTime = now;
      lastScanResult = res;
      return res;
    }
    const res: LightScan = { foreground: fg, process_name: proc, blocked: null };
    lastScanTime = now;
    lastScanResult = res;
    return res;
  } catch (e) {
    const res: LightScan = { foreground: "", process_name: "", blocked: "foreground_indeterminate", error: String(e) };
    lastScanResult = res;
    lastScanTime = now;
    return res;
  }
}

export async function runScanLight(force = false): Promise<LightScan> {
  if (isTauri()) {
    // In Tauri, get_active_window is native Win32 (<0.05ms) with zero process overhead
    return runScanLightInternal();
  }
  const now = Date.now();
  // If we already have a cached result with identified foreground:
  if (!force && (lastScanResult.foreground || lastScanResult.process_name)) {
    // If cache is older than 400ms, refresh asynchronously in background without blocking frame stream
    if (!isScanning && (now - lastScanTime) >= 400) {
      isScanning = true;
      void runScanLightInternal().finally(() => { isScanning = false; });
    }
    return lastScanResult;
  }

  // Initial scan or forced scan
  if (!isScanning) {
    isScanning = true;
    return runScanLightInternal().finally(() => { isScanning = false; });
  }
  return lastScanResult;
}

/** Extracts the JSON object from PowerShell output (ignores any stderr noise around it). */
export function parseScanOutput(output: string, physW: number, physH: number): UiScan {
  const start = output.indexOf("{");
  const end = output.lastIndexOf("}");
  if (start < 0 || end <= start) throw new Error("UI scan returned no data");
  const raw = JSON.parse(output.slice(start, end + 1)) as ScanJson;

  const fg = String(raw.fg ?? "").slice(0, 120);
  const proc = String(raw.proc ?? "").slice(0, 60);

  if (isSensitiveWindow(fg, proc)) {
    return {
      elements: [],
      foreground: fg,
      process_name: proc,
      blocked: "sensitive_window",
      ms: Number(raw.ms ?? 0),
    };
  }

  const scale = raw.sw && raw.sw > 0 ? physW / raw.sw : 1; // PowerShell is DPI-unaware => rescale

  const rectMap = new Map<
    string,
    { el: NonNullable<ScanJson["els"]>[number]; x1: number; y1: number; w: number; h: number; score: number }
  >();
  const rectOrder: string[] = [];

  for (const el of raw.els ?? []) {
    const x = Math.round(el.x * scale);
    const y = Math.round(el.y * scale);
    const w = Math.round(el.w * scale);
    const h = Math.round(el.h * scale);
    // clip to the primary screen; drop what is not visible there
    const x1 = Math.max(0, x);
    const y1 = Math.max(0, y);
    const x2 = Math.min(physW, x + w);
    const y2 = Math.min(physH, y + h);
    const cw = x2 - x1;
    const ch = y2 - y1;
    if (cw < 4 || ch < 4) continue;

    const key = `${x1},${y1},${cw},${ch}`;
    const score = controlScore(el);
    const existing = rectMap.get(key);
    if (!existing) {
      rectMap.set(key, { el, x1, y1, w: cw, h: ch, score });
      rectOrder.push(key);
    } else if (score > existing.score) {
      rectMap.set(key, { el, x1, y1, w: cw, h: ch, score });
    }
  }

  let selectedKeys = rectOrder;
  if (selectedKeys.length > MAX_ELEMENTS) {
    const sorted = [...rectOrder].sort((a, b) => {
      const scoreA = rectMap.get(a)?.score ?? 0;
      const scoreB = rectMap.get(b)?.score ?? 0;
      return scoreB - scoreA;
    });
    const kept = new Set(sorted.slice(0, MAX_ELEMENTS));
    selectedKeys = rectOrder.filter((k) => kept.has(k));
  }

  const elements: UiElement[] = [];
  for (const key of selectedKeys) {
    const item = rectMap.get(key);
    if (!item) continue;
    const { el, x1, y1, w, h } = item;
    const isPwd = Boolean(el.pwd || el.n === "[REDACTED_PASSWORD]");
    elements.push({
      id: elements.length + 1,
      name: isPwd ? "[REDACTED_PASSWORD]" : String(el.n ?? "").slice(0, 60),
      type: String(el.t ?? "Unknown").slice(0, 24),
      x: x1,
      y: y1,
      w,
      h,
      enabled: el.e !== false,
      auto_id: String(el.a ?? "").slice(0, 30),
      is_password: isPwd || undefined,
    });
  }

  return {
    elements,
    foreground: fg,
    process_name: proc,
    ms: Number(raw.ms ?? 0),
  };
}

export interface RawScan {
  output: string | null;
  ms: number;
  error?: string;
}

/** Runs the PowerShell scan. Never throws; on timeout/error `output` is null. */
export async function runScanRaw(): Promise<RawScan> {
  const started = performance.now();
  const TIMEOUT = Symbol("timeout");
  try {
    const run = tauriInvoke<string>("safe_shell_exec", { command: UIA_SCRIPT });
    const timeout = new Promise<typeof TIMEOUT>((resolve) => window.setTimeout(() => resolve(TIMEOUT), SCAN_TIMEOUT_MS));
    const output = await Promise.race([run, timeout]);
    const ms = Math.round(performance.now() - started);
    if (output === TIMEOUT) return { output: null, ms, error: "UI scan timed out" };
    if (output === null) return { output: null, ms, error: "Desktop app required for UI scan" };
    return { output, ms };
  } catch (e) {
    return { output: null, ms: Math.round(performance.now() - started), error: e instanceof Error ? e.message : String(e) };
  }
}

const isDebugFrame = () =>
  Boolean(
    (typeof window !== "undefined" &&
      ((window as unknown as { __DEBUG__?: boolean }).__DEBUG__ ||
        window.localStorage?.getItem("DEBUG_FRAME") === "1")) ||
      import.meta.env?.VITE_DEBUG_FRAME === "true"
  );

/** Turns a raw scan into physical-pixel elements. Never throws. */
export function finishScan(raw: RawScan, physW: number, physH: number): UiScan {
  if (raw.output === null) return { elements: [], foreground: "", ms: raw.ms, error: raw.error };
  try {
    const scan = parseScanOutput(raw.output, physW, physH);
    const fgInfo = isDebugFrame() ? ` (foreground: "${scan.foreground || "none"}")` : "";
    console.log(`[UI Scan] ${scan.elements.length} elements in ${raw.ms}ms${fgInfo}`);
    return { ...scan, ms: raw.ms };
  } catch (e) {
    return { elements: [], foreground: "", ms: raw.ms, error: e instanceof Error ? e.message : String(e) };
  }
}

export async function scanUi(physW: number, physH: number): Promise<UiScan> {
  return finishScan(await runScanRaw(), physW, physH);
}
