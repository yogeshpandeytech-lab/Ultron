import { isTauri, openExternal, tauriInvoke } from "../lib/tauri.ts";
import { ensureFrameUnderLimit } from "../lib/remoteViewing.ts";
import { buildYouTubeTabScript, describeTabResult, parseTabResult, youTubeTarget } from "./youtubeTab.ts";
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

/**
 * User text as a PowerShell expression. Base64 keeps Hindi and quotes intact, and stops words such as
 * "del " or "shutdown" inside a note from tripping the shell command filter.
 */
export function psText(s: string): string {
  let bin = "";
  for (const b of new TextEncoder().encode(s)) bin += String.fromCharCode(b);
  return `([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('${btoa(bin)}')))`;
}

/** PowerShell writes the legacy code page by default, which garbles Hindi output. */
const UTF8_OUT = "[Console]::OutputEncoding=[Text.Encoding]::UTF8;";

async function runShell(command: string): Promise<string | null> {
  try {
    return await tauriInvoke<string>("safe_shell_exec", { command: UTF8_OUT + command });
  } catch (e) {
    // Keep the message; drop PowerShell's "At line:1 char:404 ..." trace.
    throw new Error(errText(e).replace(/^Execution failed:\s*/, "").split(/\r?\nAt line/)[0].trim());
  }
}

const str = (v: unknown): string => (typeof v === "string" ? v : "");
const pick = (p: Record<string, unknown>, ...keys: string[]): string => {
  for (const k of keys) if (str(p[k]).trim()) return str(p[k]).trim();
  return "";
};

/** Resolves a user path and refuses anything outside the user's profile folder. */
export function homePathPrelude(path: string): string {
  // Planners also write the home folder as C:\Users\%USERNAME%, %HOMEDRIVE%%HOMEPATH% or $env:USERPROFILE.
  // A model may also guess a user name (C:\Users\someone\Documents): files only ever go under this PC's own
  // home folder, so any C:\Users\<name>\ prefix is read as the home folder.
  const rel = path
    .replace(/^(?:%USERPROFILE%|%HOMEDRIVE%%HOMEPATH%|\$env:USERPROFILE|[a-z]:[\\/]users[\\/][^\\/]+)[\\/]?/i, "")
    .replace(/^~[\\/]?/, "");
  return (
    `$h=$env:USERPROFILE.TrimEnd('\\')+'\\';$p=[System.IO.Path]::GetFullPath([System.IO.Path]::Combine($h,${psText(rel)}));` +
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
      if (action === "file.write" && p.append === true) {
        return `${pre};$t='';if([System.IO.File]::Exists($p)){$t=[System.IO.File]::ReadAllText($p)};if($t -and -not $t.EndsWith([string][char]10)){$t+=[string][char]13+[char]10};[void][System.IO.Directory]::CreateDirectory([System.IO.Path]::GetDirectoryName($p));[System.IO.File]::WriteAllText($p,$t+${psText(content)});'Added to '+$p`;
      }
      const exists =
        action === "file.create"
          ? "if([System.IO.File]::Exists($p)){throw 'File already exists'}"
          : "if(-not [System.IO.File]::Exists($p)){throw 'File not found'}";
      return `${pre};${exists};[void][System.IO.Directory]::CreateDirectory([System.IO.Path]::GetDirectoryName($p));[System.IO.File]::WriteAllText($p,${psText(content)});'Saved '+$p`;
    }
    case "file.delete":
      // Recycle Bin, not a permanent delete: a wrong file can be put back.
      return `${pre};if(-not [System.IO.File]::Exists($p)){throw 'File not found'};Add-Type -AssemblyName Microsoft.VisualBasic;[Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile($p,'OnlyErrorDialogs','SendToRecycleBin');if([System.IO.File]::Exists($p)){throw 'File is still there'};'Moved to the Recycle Bin: '+$p`;
    default:
      throw new Error(`Unsupported file action: ${action}`);
  }
}

export function buildCloseAppCommand(p: Record<string, unknown>): string {
  const raw = pick(p, "app", "name", "process", "application");
  const name = raw.replace(/\.exe$/i, "");
  if (!/^[\w .-]{1,60}$/.test(name)) throw new Error("Invalid application name");
  // Store apps run under other process names (Calculator is CalculatorApp), so when no process has
  // the exact name, close windowed processes whose name contains it. A Store app's window belongs to
  // ApplicationFrameHost, so its own process often shows no window: then match on the name alone.
  const n = psq(name);
  const nameMatch = `$_.ProcessName -like ('*'+${n}+'*')`;
  return (
    `$p=@(Get-Process -Name ${n} -ErrorAction SilentlyContinue);` +
    `if(-not $p){$p=@(Get-Process|Where-Object{$_.MainWindowHandle -ne 0 -and ${nameMatch}})};` +
    `if(-not $p){$p=@(Get-Process|Where-Object{${nameMatch}})};` +
    `if(-not $p){throw ('No open app named '+${n})};` +
    `$p|Stop-Process -ErrorAction Stop;'Closed '+(($p|ForEach-Object ProcessName|Sort-Object -Unique) -join ', ')`
  );
}

/** Windows Core Audio: reads and sets the exact level and mute state (volume keys can only step and toggle). */
const AUDIO_TYPE = `Add-Type -TypeDefinition @'
using System;using System.Runtime.InteropServices;
[Guid("5CDF2C82-841E-4546-9722-0CF74078229A"),InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]interface IUltronVol{int a();int b();int c();int d();int SetLevel(float f,Guid g);int e();int GetLevel(out float f);int h();int i();int j();int k();int SetMute([MarshalAs(UnmanagedType.Bool)]bool m,Guid g);int GetMute(out bool m);}
[Guid("D666063F-1587-4E43-81F1-B948E807363F"),InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]interface IUltronDev{int Activate(ref Guid id,int c,int p,out IUltronVol v);}
[Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"),InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]interface IUltronEnum{int x();int GetDefault(int f,int r,out IUltronDev d);}
[ComImport,Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")]class UltronEnum{}
public static class UltronAudio{
static IUltronVol V(){IUltronDev d;((IUltronEnum)new UltronEnum()).GetDefault(0,1,out d);if(d==null)throw new Exception("No speaker found");Guid g=typeof(IUltronVol).GUID;IUltronVol v;d.Activate(ref g,23,0,out v);return v;}
public static int Level{get{float f;V().GetLevel(out f);return (int)Math.Round(f*100);}set{V().SetLevel(Math.Max(0,Math.Min(100,value))/100f,Guid.Empty);}}
public static bool Mute{get{bool m;V().GetMute(out m);return m;}set{V().SetMute(value,Guid.Empty);}}}
'@
`;
const VOLUME_STEP = 10;

export function buildVolumeCommand(p: Record<string, unknown>): string {
  const level = p.level === undefined || p.level === null || p.level === "" ? NaN : Number(p.level);
  const action = str(p.action).toLowerCase() || (Number.isFinite(level) ? "set" : "toggle_mute");
  const report = "'Volume is '+[UltronAudio]::Level+'%'+$(if([UltronAudio]::Mute){' (muted)'}else{''})";
  const steps: Record<string, string> = {
    up: `[UltronAudio]::Level+=${VOLUME_STEP};[UltronAudio]::Mute=$false;`,
    down: `[UltronAudio]::Level-=${VOLUME_STEP};`,
    mute: "[UltronAudio]::Mute=$true;",
    unmute: "[UltronAudio]::Mute=$false;",
    toggle_mute: "[UltronAudio]::Mute=-not [UltronAudio]::Mute;",
  };
  if (action === "set") {
    if (!Number.isFinite(level)) throw new Error("Volume level is missing");
    const pct = Math.max(0, Math.min(100, Math.round(level)));
    return `${AUDIO_TYPE}[UltronAudio]::Level=${pct};[UltronAudio]::Mute=$false;${report}`;
  }
  if (!steps[action]) throw new Error(`Unknown volume action: ${action}`);
  return `${AUDIO_TYPE}${steps[action]}${report}`;
}

const MODIFIER_ALIASES: Record<string, string> = {
  ctrl: "ctrl", control: "ctrl", alt: "alt", option: "alt", shift: "shift", win: "win", windows: "win", meta: "win", super: "win", cmd: "win",
};
const KEY_ALIASES: Record<string, string> = {
  return: "enter", esc: "escape", del: "delete", spacebar: "space", pgup: "pageup", pgdn: "pagedown", "page up": "pageup", "page down": "pagedown",
  arrowup: "up", arrowdown: "down", arrowleft: "left", arrowright: "right", plus: "=", minus: "-",
};
const NATIVE_KEY = /^(?:enter|tab|escape|backspace|space|delete|up|down|left|right|home|end|pageup|pagedown|f(?:[1-9]|1[0-2])|[a-z0-9])$/;

/** Accepts both {key:"t", modifiers:["ctrl"]} and {key:"Ctrl+T"}; rejects keys the desktop cannot press. */
export function parseKeyPress(p: Record<string, unknown>): { key: string; modifiers: string[] } {
  const raw = pick(p, "key").trim();
  const parts = raw.length > 1 ? raw.split("+").map((s) => s.trim().toLowerCase()) : [raw.toLowerCase()];
  // "Ctrl++" splits into empty parts at the end: the key itself is "+".
  if (parts.length > 1 && parts[parts.length - 1] === "") parts.splice(-2, 2, "=");
  const last = parts.pop() ?? "";
  const given = Array.isArray(p.modifiers) ? p.modifiers.map((m) => str(m).trim().toLowerCase()) : [];
  const modifiers: string[] = [];
  for (const name of [...given, ...parts]) {
    const mod = MODIFIER_ALIASES[name];
    if (!mod) throw new Error(`Unknown key: ${name || raw}`);
    if (!modifiers.includes(mod)) modifiers.push(mod);
  }
  let key = KEY_ALIASES[last] ?? last;
  if (key === "+") key = "=";
  if (!NATIVE_KEY.test(key) && key !== "=" && key !== "-") throw new Error(`Unknown key: ${raw}`);
  return { key, modifiers };
}

const BATTERY_COMMAND =
  // The charger state comes from Windows' power line status: Win32_Battery.BatteryStatus also
  // reports "full" or "unknown" while on battery, which was read as "plugged in".
  "$b=Get-CimInstance Win32_Battery|Select-Object -First 1;" +
  "Add-Type -AssemblyName System.Windows.Forms;$l=[System.Windows.Forms.SystemInformation]::PowerStatus.PowerLineStatus;" +
  "if($b){'Battery '+$b.EstimatedChargeRemaining+'%, '+$(if($l -eq 'Online'){'plugged in'}elseif($l -eq 'Offline'){'on battery'}else{'charger state unknown'})}else{'No battery found on this PC'}";

const DISK_COMMAND =
  "Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3'|ForEach-Object{$_.DeviceID+' '+[math]::Round($_.FreeSpace/1GB,1)+' GB free of '+[math]::Round($_.Size/1GB,1)+' GB'}";

interface SystemInfo {
  hostname: string;
  cpuName: string;
  cpuUsage: number;
  logicalCores: number;
  memoryUsedBytes: number;
  memoryTotalBytes: number;
  uptimeSeconds: number;
}

async function readSystemInfo(): Promise<string> {
  const [info, disks, battery] = await Promise.all([
    tauriInvoke<SystemInfo>("system_info"),
    runShell(DISK_COMMAND).catch(() => ""),
    runShell(BATTERY_COMMAND).catch(() => ""),
  ]);
  const gb = (n: number) => (n / 1024 ** 3).toFixed(1);
  const lines: string[] = [];
  if (info) {
    lines.push(
      `CPU: ${info.cpuName}, ${info.logicalCores} cores, ${info.cpuUsage.toFixed(0)}% in use`,
      `RAM: ${gb(info.memoryTotalBytes - info.memoryUsedBytes)} GB free of ${gb(info.memoryTotalBytes)} GB`,
      `Uptime: ${(info.uptimeSeconds / 3600).toFixed(1)} hours`,
    );
  }
  if (disks) lines.push(`Disks: ${disks.split(/\r?\n/).join("; ")}`);
  if (battery) lines.push(battery);
  return lines.join("\n");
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
      return { status: "success", action, output: await readSystemInfo() };
    case "system.battery":
      return { status: "success", action, output: await runShell(BATTERY_COMMAND) };
    case "system.volume":
      return { status: "success", action, output: await runShell(buildVolumeCommand(parameters)) };
    case "input.key_press": {
      const { key, modifiers } = parseKeyPress(parameters);
      if (key !== "=" && key !== "-") {
        return tauriInvoke<unknown>("execute_desktop_action", { action, parameters: { key, modifiers } });
      }
      // The native key table has no "=" or "-", so the zoom shortcuts go through SendKeys.
      if (modifiers.includes("win")) throw new Error(`Unknown key: Win+${key}`);
      const prefix = modifiers.map((m) => ({ ctrl: "^", alt: "%", shift: "+" })[m]).join("");
      await runShell(`(New-Object -ComObject WScript.Shell).SendKeys('${prefix}${key}')`);
      return { status: "success", action, output: `Pressed ${[...modifiers, key].join("+")}` };
    }
    case "clipboard.get": {
      const text = await runShell("Get-Clipboard -Raw");
      return { status: "success", action, output: text || "The clipboard has no text." };
    }
    case "clipboard.set": {
      const text = str(parameters.text ?? parameters.content);
      if (!text) throw new Error("Missing 'text' for clipboard.set");
      await runShell(`Set-Clipboard -Value ${psText(text)}`);
      return { status: "success", action, output: "Copied to clipboard" };
    }
    case "browser.open_url": {
      // The opener plugin gets the URL whole; `cmd /C start` would cut it at the first "&".
      const url = pick(parameters, "url");
      if (!/^https?:\/\//i.test(url)) throw new Error("Only HTTP/HTTPS URLs are allowed");
      const yt = youTubeTarget(url);
      if (!yt) {
        await openExternal(url);
        return { status: "success", action, output: `Opened ${url}` };
      }
      const play = yt.isSearch && (parameters.play === true || parameters.play === "true");
      const tab = async (alreadyOpened: boolean) => {
        try {
          return parseTabResult(await runShell(buildYouTubeTabScript(psText(yt.url), { home: yt.home, play, alreadyOpened })));
        } catch {
          return "NONE" as const; // UI Automation unavailable: behave as before
        }
      };
      let result = await tab(false);
      if (result === "NONE" || result === "NOFOCUS") {
        await openExternal(url);
        result = play ? await tab(true) : "NONE";
      }
      return { status: "success", action, output: describeTabResult(result, url) };
    }
    case "app.open":
    case "app.launch": {
      // Desktop app first; when it is not installed, its website (the backend adds web_url for apps
      // that have one, such as WhatsApp or Teams).
      try {
        return await tauriInvoke<unknown>("execute_desktop_action", { action, parameters });
      } catch (e) {
        const web = pick(parameters, "web_url");
        if (!/^https:\/\//i.test(web)) throw e;
        await openExternal(web);
        return { status: "success", action, output: `The ${pick(parameters, "app", "app_name")} app is not installed, so its website was opened: ${web}` };
      }
    }
    case "app.close": {
      const out = await runShell(buildCloseAppCommand(parameters));
      return { status: "success", action, output: out };
    }
    case "file.read":
    case "file.create":
    case "file.write":
    case "file.delete": {
      const out = await runShell(buildFileCommand(action, parameters));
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
