import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { CONFIG } from "../config";
import { api, getFreshAccessToken } from "../api/client";
import { isTauri, tauriInvoke, tauriListen } from "../lib/tauri";
import { session } from "../lib/session";
import { createUUID } from "../lib/id.ts";
import { parseDecision } from "../lib/voiceApproval.ts";
import { REVIEW_OPEN_EVENT, REVIEW_REFRESH_EVENT, remindReview } from "../api/review";
import { parseReviewAnswer, shouldRemindReview } from "../lib/reviewReminder";
import {
  abortExecution,
  captureFrame,
  captureStreamingTargetFrame,
  computeFrameFingerprint,
  executeCommand,
  isSyntheticInputWindow,
  resetExecutionAbort,
} from "../desktop/executor";
import { useToast } from "../components/Toast";
import { deleteDeviceSecret, getDeviceSecret, getLocalDeviceId } from "../lib/deviceStorage.ts";
import { parseSomBoxes, type SomBox } from "../lib/somOverlay";
import { normalizeAmbientBriefing, type AmbientBriefing } from "../api/ambient";
import type { EngineWarmupSnapshot } from "../api/adminConfig";
import { getVoicePreferences, saveVoicePreferences } from "../lib/voicePreferences";
import { createTask, todayDateString, updateTask } from "../api/organizer";
import { fetchInbox } from "../api/inbox";
import { syncPrivacyLists } from "../api/privacy";
import {
  reduceViewerState,
  handleRemoteTaskIntake,
  shouldReconnectOnClose,
  buildNexusWsParams,
  onOpenMessages,
  routeConfirmation,
  calculateTargetFps,
  shouldSuppressBusyStreamFrame,
  INITIAL_VIEWER_STATE,
  type ViewerState,
} from "../lib/remoteViewing.ts";

export type VoiceStatus = "idle" | "listening" | "processing" | "thinking" | "speaking" | "interrupted";
export type LinkState = "connecting" | "open" | "closed";
export type TaskStatus = "idle" | "running" | "waiting" | "done" | "failed" | "cancelled" | "stopped";

export interface LogLine {
  id: string;
  at: Date;
  kind: "info" | "voice" | "task" | "command" | "error";
  text: string;
}

export interface MissingParam {
  name: string;
  description: string;
}

export interface Clarification {
  planId: string;
  question: string;
  actions: { id: string; label: string }[];
  params: MissingParam[];
}

export interface Confirmation {
  planId: string;
  segmentId: string;
  action: string;
  parameters: Record<string, unknown>;
  risk: string;
  message: string;
}

export interface PlanStep {
  title: string;
  status: string;
}

export interface MediaItem {
  type?: string;
  title?: string;
  url?: string;
  image?: string;
  thumbnail?: string;
  source?: string;
  description?: string;
}

export interface StrategyStepMeta {
  strategy_used: string;
  step_index: number | null;
  reasoning: string;
  model_used: string;
  vision_mode?: "local" | "cloud";
}

export interface TaskState {
  taskRunSeq: number;
  status: TaskStatus;
  goal: string;
  mode: "cmd" | "gui" | "";
  step: string;
  thought: string;
  progress: number | null;
  grounding: string;
  elementsSeen: number;
  summary: string;
  steps: PlanStep[];
  media: MediaItem[];
  banter?: string;
  strategyMeta?: StrategyStepMeta | null;
  /** What ULTRON did and thought inside the task, newest last (shown in the Command Center). */
  thinking: ThinkingEntry[];
}

export interface ThinkingEntry {
  at: number; // ms since epoch
  step: number | null;
  action: string;
  model: string;
  text: string;
  status: string;
}

const MAX_THINKING = 40;

/** Adds a thought unless it repeats the last one (the backend sends each step on two channels). */
function withThought(list: ThinkingEntry[] | undefined, entry: Omit<ThinkingEntry, "at">): ThinkingEntry[] {
  const prev = list ?? [];
  const text = entry.text.trim();
  if (!text) return prev;
  const last = prev[prev.length - 1];
  if (last && last.text === text && last.step === entry.step) return prev;
  return [...prev, { ...entry, text, at: Date.now() }].slice(-MAX_THINKING);
}

export interface LiveView {
  image: string;
  x: number | null; // 0..1000
  y: number | null;
  somBoxes?: SomBox[];
}

export type { ViewerState };

export interface VoiceTurn {
  id: string;
  user: string;
  bot: string;
  masking_note?: string;
}

export interface Workflow {
  id: string;
  intent_trigger: string;
  description?: string;
  steps?: unknown[];
}

export interface PipelineStageNode {
  task_id: string;
  task_type: string;
  node: string;
  label: string;
  subtitle: string;
  route: string;
  status: string;
  node_pct: number;
  overall_pct: number;
  latency_ms: number | null;
  timestamp: string;
  seq: number;
}

export interface PipelineStreamEvent {
  id: string;
  task_id: string;
  task_type: string;
  node: string;
  label: string;
  subtitle: string;
  status: string;
  node_pct: number;
  overall_pct: number;
  latency_ms: number | null;
  timestamp: string;
}

export interface PipelineMetrics {
  totalOps: number;
  avgLatencyMs: number;
  errorCount: number;
  latencyHistory: number[];
}

interface NexusApi {
  link: LinkState;
  linkError: string;
  voice: VoiceStatus;
  recording: boolean;
  level: number;
  transcript: string;
  turns: VoiceTurn[];
  task: TaskState;
  live: LiveView | null;
  clarification: Clarification | null;
  confirmation: Confirmation | null;
  workflows: Workflow[];
  log: LogLine[];
  activeLinks: number;
  desktopReady: boolean;
  viewerState: ViewerState;
  silentMode: boolean;
  setSilentMode: (val: boolean) => void;
  handsFreeMode: boolean;
  setHandsFreeMode: (val: boolean) => void;
  wakeWordEnabled: boolean;
  setWakeWordEnabled: (val: boolean) => void;
  wakeWordListening: boolean;
  backgroundMode: boolean;
  setBackgroundMode: (val: boolean) => void;
  interruptSpeech: () => void;
  dispatchTextCommand: (cmd: string) => boolean;
  stopRemoteViewing: () => void;
  reconnect: () => void;
  startRecording: (opts?: { autoStopOnSilence?: boolean }) => Promise<void>;
  stopOnSilence: () => void;
  stopRecording: () => void;
  runTask: (query: string) => boolean;
  answerClarification: (answers: Record<string, string>) => void;
  /** True when the text was taken as the answer to ULTRON's open question about a task. */
  answerOpenQuestion: (text: string) => boolean;
  decide: (approved: boolean) => void;
  /** ULTRON's open "save these people as contacts?" question (backend contact_learner), or null. */
  contactQuestion: ContactQuestion | null;
  /** Save / Skip buttons for contactQuestion. A spoken or typed yes/no answers it on the backend too. */
  answerContactQuestion: (save: boolean) => void;
  refreshWorkflows: () => void;
  abortTask: () => Promise<void>;
  dismissTask: () => void;
  clearLog: () => void;
  fallbackNotice: string | null;
  dismissFallback: () => void;
  ambientBriefing: AmbientBriefing | null;
  setAmbientBriefing: (briefing: AmbientBriefing | null) => void;
  dismissAmbientBriefing: () => void;
  engineWarmup: EngineWarmupSnapshot | null;
  setEngineWarmup: (snapshot: EngineWarmupSnapshot | null) => void;
  activePipelineTaskId: string | null;
  activePipelineTaskType: string;
  pipelineNodes: PipelineStageNode[];
  pipelineEvents: PipelineStreamEvent[];
  pipelineMetrics: PipelineMetrics;
}

const Ctx = createContext<NexusApi | null>(null);

export function useNexus(): NexusApi {
  const v = useContext(Ctx);
  if (!v) throw new Error("useNexus must be used inside <NexusProvider>");
  return v;
}

type Msg = Record<string, unknown> & { type?: string };

const IDLE_TASK: TaskState = {
  taskRunSeq: 0, status: "idle", goal: "", mode: "", step: "", thought: "", progress: null,
  grounding: "", elementsSeen: 0, summary: "", steps: [], media: [], strategyMeta: null, thinking: [],
};

const MIME_CANDIDATES = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/mp4"];
const pickMime = () =>
  MIME_CANDIDATES.find((m) => typeof MediaRecorder !== "undefined" && MediaRecorder.isTypeSupported(m)) ?? "";

const WAKE_PHRASE_RE =
  /\b(?:hey|hi|ok|okay|hello|yo|wake\s*up|sun|suno)\s+(?:u?l?tr[oa]n|electron|altron|alltron|ultran|otron|ultra)\b|\b(?:ultron|electron|altron)\s+wake\s*up\b|\bhey\s+ultra\b/i;

function playWakeChime(): void {
  try {
    const AudioCtx = window.AudioContext || (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!AudioCtx) return;
    const ctx = new AudioCtx();
    const now = ctx.currentTime;
    [523.25, 783.99].forEach((freq, i) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(freq, now + i * 0.08);
      gain.gain.setValueAtTime(0.08, now + i * 0.08);
      gain.gain.exponentialRampToValueAtTime(0.001, now + i * 0.08 + 0.14);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(now + i * 0.08);
      osc.stop(now + i * 0.08 + 0.16);
    });
    window.setTimeout(() => void ctx.close().catch(() => {}), 350);
  } catch {
    /* ignore audio context restrictions */
  }
}

function audioType(bytes: Uint8Array): string {
  const head = String.fromCharCode(...bytes.slice(0, 4));
  if (head === "RIFF") return "audio/wav";
  if (head === "OggS") return "audio/ogg";
  if (head.startsWith("ID3") || (bytes[0] === 0xff && (bytes[1] & 0xe0) === 0xe0)) return "audio/mpeg";
  return "audio/wav";
}

const str = (v: unknown, fallback = ""): string => (typeof v === "string" ? v : fallback);
const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);

/** The mic level is checked every 60 ms. Ignore the first 400 ms after it opens (click, echo). */
const MIC_SETTLE_MS = 400;
/** 4 loud ticks in a row (about a quarter second) before it counts as the owner speaking. */
const SPEECH_MIN_TICKS = 4;
/** "Hey Ultron" takes about a second to say: shorter sounds are not sent to be transcribed. */
const WAKE_MIN_BURST_MS = 700;

export interface ContactQuestion {
  question: string;
  people: { name: string; email?: string | null; phone?: string | null }[];
  askedAt: number;
}

export function NexusProvider({ children }: { children: ReactNode }) {
  const toast = useToast();
  const [link, setLink] = useState<LinkState>("connecting");
  const [linkError, setLinkError] = useState("");
  const [voice, setVoice] = useState<VoiceStatus>("idle");
  const [recording, setRecording] = useState(false);
  const recordingRef = useRef(false);
  recordingRef.current = recording;
  const nextSoundIsUpdateRef = useRef(false);
  const [level, setLevel] = useState(0);
  const [transcript, setTranscript] = useState("");
  const [turns, setTurns] = useState<VoiceTurn[]>([]);
  const [task, setTask] = useState<TaskState>(IDLE_TASK);
  const [live, setLive] = useState<LiveView | null>(null);
  const [clarification, setClarification] = useState<Clarification | null>(null);
  const [contactQuestion, setContactQuestion] = useState<ContactQuestion | null>(null);
  /** The mic opens once after the contact question has been spoken (see the effect near hands-free). */
  const listenForContactRef = useRef<{ heardSpeech: boolean } | null>(null);
  // ULTRON said "N cheezein review ke liye hain, dikhaun?": open the mic once after it, and a typed yes/no answers it.
  const listenForReviewRef = useRef<{ heardSpeech: boolean; askedAt: number } | null>(null);
  const reviewAskedAtRef = useRef(0);
  // An approval ULTRON asked aloud (backend services/approval_voice.py): open the mic for "haan approve karo".
  const listenForApprovalRef = useRef<{ heardSpeech: boolean; askedAt: number } | null>(null);
  const [confirmation, setConfirmation] = useState<Confirmation | null>(null);
  const confirmationRef = useRef<Confirmation | null>(null);
  confirmationRef.current = confirmation;
  const clarificationRef = useRef<typeof clarification>(null);
  clarificationRef.current = clarification;
  const [workflows, setWorkflows] = useState<Workflow[]>([]);
  const [log, setLog] = useState<LogLine[]>([]);
  const [silentMode, setSilentMode] = useState<boolean>(false);
  const [handsFreeMode, setHandsFreeMode] = useState<boolean>(false);
  const [wakeWordEnabled, setWakeWordEnabledState] = useState<boolean>(() => getVoicePreferences().wakeWordEnabled);
  const [wakeWordListening, setWakeWordListening] = useState<boolean>(false);
  const [backgroundMode, setBackgroundModeState] = useState<boolean>(() => {
    try {
      return typeof window !== "undefined" && window.localStorage?.getItem("ultron_background_mode") === "1";
    } catch {
      return false;
    }
  });
  const setBackgroundMode = useCallback((val: boolean) => {
    setBackgroundModeState(val);
    try {
      window.localStorage?.setItem("ultron_background_mode", val ? "1" : "0");
    } catch {
      /* ignore storage failure */
    }
  }, []);
  const [fallbackNotice, setFallbackNotice] = useState<string | null>(null);
  const [ambientBriefing, setAmbientBriefing] = useState<AmbientBriefing | null>(null);
  const [engineWarmup, setEngineWarmup] = useState<EngineWarmupSnapshot | null>(null);
  const [activePipelineTaskId, setActivePipelineTaskId] = useState<string | null>(null);
  const [activePipelineTaskType, setActivePipelineTaskType] = useState<string>("Standby");
  const [pipelineNodes, setPipelineNodes] = useState<PipelineStageNode[]>([]);
  const [pipelineEvents, setPipelineEvents] = useState<PipelineStreamEvent[]>([]);
  const [pipelineMetrics, setPipelineMetrics] = useState<PipelineMetrics>({
    totalOps: 0,
    avgLatencyMs: 0,
    errorCount: 0,
    latencyHistory: [18, 22, 19, 25, 21, 17, 20, 16],
  });
  const activePipelineTaskIdRef = useRef<string | null>(null);
  const pipelineSeqRef = useRef<number>(0);
  const [viewerState, setViewerState] = useState<ViewerState>(INITIAL_VIEWER_STATE);
  const viewerStateRef = useRef<ViewerState>(INITIAL_VIEWER_STATE);
  const targetStreamTimer = useRef<number | null>(null);
  const isSendingFrameRef = useRef<boolean>(false);
  const lastFrameFingerprintRef = useRef<string>("");
  const lastFrameByteLenRef = useRef<number>(0);
  const lastFrameSentAtRef = useRef<number>(0);
  const pcmProcessorRef = useRef<ScriptProcessorNode | null>(null);
  const lastFallbackToastRef = useRef<{ text: string; at: number }>({ text: "", at: 0 });
  const activeOrganizerTaskIdRef = useRef<string | null>(null);
  const handledCommandIdsRef = useRef<Set<string>>(new Set());

  const wsRef = useRef<WebSocket | null>(null);
  const attempts = useRef(0);
  const reconnectTimer = useRef<number | null>(null);
  const disposed = useRef(false);
  const handleMessageRef = useRef<(msg: Msg) => void>(() => {});
  const playAudioRef = useRef<(buf: ArrayBuffer) => void>(() => {});
  const stopStreamingLoopRef = useRef<() => void>(() => {});
  const sendJsonRef = useRef<(payload: Record<string, unknown>) => boolean>(() => false);

  const stopStreamingLoop = useCallback(() => {
    if (targetStreamTimer.current) {
      window.clearInterval(targetStreamTimer.current);
      targetStreamTimer.current = null;
    }
    isSendingFrameRef.current = false;
    lastFrameFingerprintRef.current = "";
    lastFrameByteLenRef.current = 0;
    lastFrameSentAtRef.current = 0;
  }, []);

  const sendJson = useCallback((payload: Record<string, unknown>): boolean => {
    const ws = wsRef.current;
    if (!ws || ws.readyState !== WebSocket.OPEN) return false;
    ws.send(JSON.stringify(payload));
    return true;
  }, []);

  const startStreamingLoop = useCallback(() => {
    if (targetStreamTimer.current) return;
    // Target screen streaming loop: ultra-low-latency 20 FPS (50ms interval)
    const targetFps = calculateTargetFps(20, 30);
    const intervalMs = Math.round(1000 / targetFps);
    targetStreamTimer.current = window.setInterval(async () => {
      // 1. Tick skipped if previous frame is still in-flight
      if (isSendingFrameRef.current) return;
      if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) return;
      isSendingFrameRef.current = true;
      try {
        // 2. Shield check performed BEFORE touching pixels
        const frame = await captureStreamingTargetFrame();
        if (frame.blocked) {
          lastFrameFingerprintRef.current = `blocked:${frame.blocked}:${frame.foreground}`;
          lastFrameSentAtRef.current = Date.now();
          sendJson({
            type: "nexus.screen.frame",
            data: "",
            foreground: frame.foreground || "",
            process_name: frame.process_name || "",
            class_name: frame.class_name || "",
            blocked: frame.blocked,
          });
        } else if (frame.image_base64) {
          const fp = computeFrameFingerprint(frame.image_base64, frame.foreground || "", frame.process_name || "");
          const now = Date.now();
          const byteLen = frame.image_base64.length;
          if (
            shouldSuppressBusyStreamFrame({
              prevFingerprint: lastFrameFingerprintRef.current,
              nextFingerprint: fp,
              prevByteLength: lastFrameByteLenRef.current,
              nextByteLength: byteLen,
              elapsedMs: now - lastFrameSentAtRef.current,
              heartbeatMs: 1500,
            })
          ) {
            return;
          }
          lastFrameFingerprintRef.current = fp;
          lastFrameByteLenRef.current = byteLen;
          lastFrameSentAtRef.current = now;
          sendJson({
            type: "nexus.screen.frame",
            data: frame.image_base64,
            foreground: frame.foreground || "",
            process_name: frame.process_name || "",
            class_name: frame.class_name || "",
            blocked: null,
          });
        }
      } catch {
        // Desktop capture unsupported in browser mode; loop stays idle
      } finally {
        isSendingFrameRef.current = false;
      }
    }, intervalMs);
  }, [sendJson]);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const levelTimer = useRef<number | null>(null);
  const uploadChain = useRef<Promise<void>>(Promise.resolve());
  const commandChain = useRef<Promise<void>>(Promise.resolve());
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const audioQueueRef = useRef<string[]>([]);
  const audioStreamingRef = useRef(false);
  const autoStopRef = useRef(false);
  const connectRef = useRef<() => Promise<void>>(async () => {});
  const pendingUser = useRef("");

  const addLog = useCallback((kind: LogLine["kind"], text: string) => {
    setLog((prev) => [...prev.slice(-199), { id: createUUID(), at: new Date(), kind, text }]);
  }, []);

  // Mirror status to the floating widget window.
  useEffect(() => {
    if (!isTauri()) return;
    let label = task.status === "running" ? "working" : voice;
    if (viewerState.active && !viewerState.blocked) {
      label = "viewed";
    }
    void import("@tauri-apps/api/event").then(({ emit }) => emit("nexus-status", { status: label }));
  }, [voice, task.status, viewerState.active, viewerState.blocked]);

  // A reply arrives one sentence at a time; they are played in order.
  const playNext = useCallback(() => {
    const url = audioQueueRef.current.shift();
    if (!url) {
      // More sentences may still be on their way: stay "speaking" so the microphone does not open.
      if (!audioStreamingRef.current) setVoice("idle");
      return;
    }
    const audio = new Audio(url);
    audioRef.current = audio;
    const done = () => {
      URL.revokeObjectURL(url);
      if (audioRef.current !== audio) return;
      audioRef.current = null;
      playNext();
    };
    audio.onended = done;
    audio.onerror = done;
    setVoice("speaking");
    void audio.play().catch(done);
  }, []);

  const stopPlayback = useCallback(() => {
    audioQueueRef.current.forEach((url) => URL.revokeObjectURL(url));
    audioQueueRef.current = [];
    audioStreamingRef.current = false;
    audioRef.current?.pause();
    audioRef.current = null;
  }, []);

  const interruptSpeech = useCallback(() => {
    stopPlayback();
    setVoice("idle");
    sendJson({ type: "nexus.voice.interrupt" });
    addLog("voice", "Speech interrupted (barge-in)");
  }, [addLog, sendJson, stopPlayback]);

  const playAudio = useCallback((buffer: ArrayBuffer) => {
    const isUpdate = nextSoundIsUpdateRef.current;
    nextSoundIsUpdateRef.current = false;
    // A "still working on it" line never talks over the user or over another sound.
    if (isUpdate && (silentMode || recordingRef.current || audioRef.current)) return;
    if (silentMode) {
      setVoice("idle");
      return;
    }
    audioQueueRef.current.push(URL.createObjectURL(new Blob([buffer], { type: audioType(new Uint8Array(buffer)) })));
    if (!audioRef.current) playNext();
  }, [playNext, silentMode]);

  // ---- desktop bridge: commands and screen requests from the backend ----
  const handleCommand = useCallback(
    async (msg: Msg) => {
      const commandId = str(msg.command_id);
      if (commandId) {
        if (handledCommandIdsRef.current.has(commandId)) {
          return;
        }
        handledCommandIdsRef.current.add(commandId);
        if (handledCommandIdsRef.current.size > 200) {
          const oldest = handledCommandIdsRef.current.values().next().value;
          if (oldest) handledCommandIdsRef.current.delete(oldest);
        }
      }
      const action = str(msg.action);
      const parameters = (msg.parameters ?? {}) as Record<string, unknown>;
      addLog("command", `Running ${action}`);
      sendJson({ type: "nexus.command.progress", command_id: commandId, stage: "running", message: action });
      const res = await executeCommand(action, parameters, Boolean(msg.requires_screenshot));
      sendJson({
        type: "nexus.command.result",
        command_id: commandId,
        success: res.success,
        data: res.data,
        error: res.error,
        screenshot: res.screenshot,
      });
      if (res.success) {
        const n = res.screenshot?.ui_elements.length;
        addLog("command", `${action} done${n !== undefined ? ` (${n} UI elements read)` : ""}`);
      } else {
        addLog("error", `${action} failed: ${res.error}`);
        toast.push("error", `${action} failed: ${res.error}`);
      }
    },
    [addLog, sendJson, toast],
  );

  // A task hides this window to see the screen. A question or a failure nobody can see is no use: bring it back.
  const hiddenByTaskRef = useRef(false);
  const showAgain = useCallback(() => {
    if (!hiddenByTaskRef.current) return;
    hiddenByTaskRef.current = false;
    if (isTauri()) void tauriInvoke("restore_nexus").catch(() => {});
  }, []);

  const handleScreenRequest = useCallback(
    async (msg: Msg) => {
      try {
        if (isTauri()) {
          const minimized = await tauriInvoke<boolean>("is_nexus_minimized").catch(() => false);
          if (!minimized) {
            await tauriInvoke("minimize_nexus").catch(() => {});
            hiddenByTaskRef.current = true;
            await new Promise((r) => setTimeout(r, 350));
          }
        }
        const frame = await captureFrame(true);
        sendJson({
          type: "nexus.screen.frame",
          request_id: str(msg.request_id),
          task_id: msg.task_id,
          ...frame,
        });
        addLog(
          "command",
          `Screen sent: ${frame.ui_elements.length} UI elements${frame.ui_scan_error ? ` (scan: ${frame.ui_scan_error})` : ""}`,
        );
      } catch (e) {
        addLog("error", `Screen capture failed: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
    [addLog, sendJson],
  );

  const handleMessage = useCallback(
    (msg: Msg) => {
      switch (msg.type) {
        case "nexus.connected":
          addLog("info", "Connected to ULTRON core");
          sendJson({ type: "nexus.task.workflows" });
          break;
        case "nexus.engines.warmup": {
          const w = (msg.warmup ?? null) as EngineWarmupSnapshot | null;
          if (w && Array.isArray(w.engines)) {
            setEngineWarmup(w);
          }
          break;
        }
        case "nexus.pipeline.stage": {
          const taskId = str(msg.task_id, "LIVE-TASK");
          const taskType = str(msg.task_type, "Pipeline");
          const node = str(msg.node, "stage");
          const label = str(msg.label, node);
          const subtitle = str(msg.subtitle, "");
          const route = str(msg.route, "");
          const status = str(msg.status, "running");
          const nodePct = typeof msg.node_pct === "number" ? msg.node_pct : 0;
          const overallPct = typeof msg.overall_pct === "number" ? msg.overall_pct : 0;
          const latencyMs = typeof msg.latency_ms === "number" ? msg.latency_ms : null;
          const timestamp = str(msg.timestamp, new Date().toTimeString().slice(0, 8));

          const isNewTask = activePipelineTaskIdRef.current !== taskId;
          if (isNewTask) {
            activePipelineTaskIdRef.current = taskId;
            pipelineSeqRef.current = 0;
            setActivePipelineTaskId(taskId);
          }
          setActivePipelineTaskType(taskType);

          setPipelineNodes((prev) => {
            const base = isNewTask ? [] : prev;
            const existingIdx = base.findIndex((n) => n.node === node);
            if (existingIdx >= 0) {
              const next = [...base];
              next[existingIdx] = {
                ...next[existingIdx],
                task_id: taskId,
                task_type: taskType,
                label,
                subtitle,
                route,
                status,
                node_pct: nodePct,
                overall_pct: overallPct,
                latency_ms: latencyMs ?? next[existingIdx].latency_ms,
                timestamp,
              };
              return next;
            }
            pipelineSeqRef.current += 1;
            return [
              ...base,
              {
                task_id: taskId,
                task_type: taskType,
                node,
                label,
                subtitle,
                route,
                status,
                node_pct: nodePct,
                overall_pct: overallPct,
                latency_ms: latencyMs,
                timestamp,
                seq: pipelineSeqRef.current,
              },
            ];
          });

          setPipelineEvents((prev) => [
            {
              id: `${taskId}-${node}-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
              task_id: taskId,
              task_type: taskType,
              node,
              label,
              subtitle,
              status,
              node_pct: nodePct,
              overall_pct: overallPct,
              latency_ms: latencyMs,
              timestamp,
            },
            ...prev.slice(0, 49),
          ]);

          setPipelineMetrics((prev) => {
            const totalOps = prev.totalOps + 1;
            const errorCount = prev.errorCount + (status === "error" ? 1 : 0);
            const nextHist =
              latencyMs !== null && latencyMs >= 0
                ? [...prev.latencyHistory.slice(-15), Math.min(2500, Math.max(2, latencyMs))]
                : prev.latencyHistory;
            const avgLatencyMs =
              nextHist.length > 0
                ? Math.round(nextHist.reduce((a, b) => a + b, 0) / nextHist.length)
                : prev.avgLatencyMs;
            return { totalOps, avgLatencyMs, errorCount, latencyHistory: nextHist };
          });
          break;
        }
        case "nexus.voice.interrupted":
          stopPlayback();
          setVoice("idle");
          addLog("voice", "Voice playback interrupted");
          break;
        case "nexus.voice.audio_stream":
          stopPlayback();
          audioStreamingRef.current = true;
          break;
        case "nexus.voice.progress":
          nextSoundIsUpdateRef.current = true;
          addLog("voice", `ULTRON: ${str(msg.text)}`);
          break;
        case "nexus.voice.status": {
          const s = str(msg.status) as VoiceStatus;
          if (s === "idle") {
            audioStreamingRef.current = false; // the server has sent every sentence
            if (audioRef.current || audioQueueRef.current.length) break;
          }
          if (["idle", "listening", "processing", "thinking", "speaking", "interrupted"].includes(s)) setVoice(s);
          break;
        }
        case "nexus.voice.transcript":
          pendingUser.current = str(msg.text);
          setTranscript(pendingUser.current);
          addLog("voice", `You: ${pendingUser.current}`);
          break;
        case "nexus.voice.response": {
          const bot = str(msg.text);
          const masking_note = msg.masking_note ? String(msg.masking_note) : undefined;
          setTurns((prev) => [...prev.slice(-19), { id: createUUID(), user: pendingUser.current, bot, masking_note }]);
          addLog("voice", `ULTRON: ${bot}`);
          break;
        }
        case "nexus.model.fallback": {
          const notice = str(msg.message, "Local model failed; switched to fallback model.");
          setFallbackNotice(notice);
          const nowMs = Date.now();
          if (notice !== lastFallbackToastRef.current.text || nowMs - lastFallbackToastRef.current.at > 60_000) {
            lastFallbackToastRef.current = { text: notice, at: nowMs };
            addLog("info", notice);
            toast.push("info", notice, { to: "/settings?tab=models" });
          }
          break;
        }
        case "nexus.ambient.briefing": {
          const briefing = normalizeAmbientBriefing(msg);
          if (briefing) {
            setAmbientBriefing(briefing);
            addLog("info", `Ambient briefing: ${briefing.title}`);
            toast.push("info", briefing.title);
          }
          break;
        }
        case "nexus.task.scheduled": {
          // "5 minute baad ..." was saved as an auto-run task; nothing runs now.
          const text = str(msg.summary, "Task scheduled");
          addLog("task", text);
          toast.push("info", text, { to: msg.task_id ? `/tasks#task-${str(msg.task_id)}` : "/tasks" });
          break;
        }
        case "nexus.contact.suggest": {
          // ULTRON asks aloud whether to save people from the conversation; the mic opens after it speaks.
          const question = str(msg.question);
          const people = Array.isArray(msg.people) ? (msg.people as ContactQuestion["people"]) : [];
          if (question && people.length) {
            setContactQuestion({ question, people, askedAt: Date.now() });
            addLog("info", question);
            if (msg.listen !== false) listenForContactRef.current = { heardSpeech: false };
          }
          break;
        }
        case "nexus.contact.answered": {
          setContactQuestion(null);
          listenForContactRef.current = null;
          const text = str(msg.text);
          if (text) {
            addLog("info", text);
            toast.push(msg.saved ? "ok" : "info", text, msg.saved ? { to: "/contacts" } : undefined);
          }
          break;
        }
        case "organizer.reminder": {
          // A Tasks & Routines entry that is not a PC job ("evening walk"): ULTRON says it and shows it.
          const text = str(msg.text);
          if (text) {
            toast.push("info", text, { to: msg.task_id ? `/tasks#task-${str(msg.task_id)}` : "/tasks" });
            addLog("info", text);
          }
          break;
        }
        case "organizer.runs.report": {
          // Tasks ULTRON ran by itself while the owner was away (backend scheduled_task_runner).
          const text = str(msg.text);
          if (text) {
            addLog("task", text);
            toast.push("info", text.split("\n").slice(0, 3).join(" | "), { to: "/tasks" });
          }
          window.dispatchEvent(new CustomEvent(REVIEW_REFRESH_EVENT)); // they also wait behind the bell
          break;
        }
        case "review.ask": {
          // Spoken by the backend too (api/v1/review.py /remind); the answer comes by voice or typing.
          const text = str(msg.text);
          reviewAskedAtRef.current = Date.now();
          if (msg.listen === true) listenForReviewRef.current = { heardSpeech: false, askedAt: Date.now() };
          if (text) toast.push("info", text);
          break;
        }
        case "review.show": {
          window.dispatchEvent(new CustomEvent(REVIEW_OPEN_EVENT));
          break;
        }
        case "nexus.contact.reminder": {
          const notification = (msg.notification ?? {}) as {
            contact_name: string;
            relationship: string;
            date_type: string;
            event_date: string;
            days_until: number;
            display_type: string;
            message: string;
          };
          if (notification?.message) {
            addLog("info", `Contact reminder: ${notification.message}`);
            toast.push("info", notification.message, {
              to: `/contacts?search=${encodeURIComponent(notification.contact_name || "")}`,
            });
          }
          break;
        }
        case "nexus.inbox.update": {
          const draft = (msg.draft ?? null) as { id?: string; app?: string; sender?: string; draft_reply?: string } | null;
          const notif = (msg.notification ?? null) as { app?: string; title?: string } | null;
          if (draft?.draft_reply) {
            const label = `Draft reply ready (${str(draft.app)} · ${str(draft.sender)}): "${str(draft.draft_reply)}"`;
            addLog("task", label);
            toast.push("info", label, { to: draft.id ? `/inbox#draft-${draft.id}` : "/inbox" });
          } else if (notif?.title) {
            addLog("task", `${str(notif.app)}: ${str(notif.title)}`);
          }
          break;
        }
        case "nexus.error": {
          const errCode = str(msg.error_code);
          const errMsg = str(msg.message, "Unknown error");
          if (errCode === "DEVICE_INACTIVE" || errCode === "DEVICE_REVOKED") {
            void getLocalDeviceId()
              .then((id) => deleteDeviceSecret(id))
              .catch(() => {});
          }
          addLog("error", errMsg);
          toast.push("error", errMsg);
          setVoice("idle");
          setTask((t) => (t.status === "running" ? { ...t, status: "failed", summary: errMsg } : t));
          break;
        }
        case "task.progress": {
          const shot = str(msg.screenshot_base64);
          const tc = (msg.target_coords ?? null) as { x_norm?: number; y_norm?: number } | null;
          const strategyUsed = str(msg.strategy_used);
          const modelUsed = str(msg.model_used);
          const stepIndex = num(msg.step_index);
          const reasoning = str(msg.reasoning);
          setTask((t) => ({
            ...t,
            status: "running",
            mode: str(msg.mode) === "gui" ? "gui" : "cmd",
            step: str(msg.step, t.step),
            thought: str(msg.thought, t.thought),
            thinking: withThought(t.thinking, {
              step: stepIndex, action: str(msg.step), model: modelUsed, text: str(msg.thought) || reasoning, status: "running",
            }),
            progress: num(msg.progress) ?? t.progress,
            grounding: str(msg.grounding, t.grounding),
            elementsSeen: num(msg.ui_elements_seen) ?? t.elementsSeen,
            banter: str(msg.banter, t.banter),
            strategyMeta:
              strategyUsed || modelUsed || stepIndex !== null || reasoning
                ? {
                    strategy_used: strategyUsed || t.strategyMeta?.strategy_used || "",
                    step_index: stepIndex ?? t.strategyMeta?.step_index ?? null,
                    reasoning: reasoning || t.strategyMeta?.reasoning || "",
                    model_used: modelUsed || t.strategyMeta?.model_used || "",
                  }
                : t.strategyMeta,
          }));
          const somBoxes = parseSomBoxes(msg.som_boxes);
          if (shot) {
            setLive({
              image: shot,
              x: num(tc?.x_norm),
              y: num(tc?.y_norm),
              somBoxes: somBoxes.length > 0 ? somBoxes : undefined,
            });
          } else if (somBoxes.length > 0) {
            setLive((prev) => (prev ? { ...prev, somBoxes } : prev));
          }
          addLog("task", str(msg.step));
          break;
        }
        case "nexus.strategy.step":
        case "nexus.execution.step": {
          const strategyUsed = str(msg.strategy_used);
          const stepIndex = num(msg.step_index);
          const reasoning = str(msg.reasoning);
          const modelUsed = str(msg.model_used);
          const shot = str(msg.screenshot_base64);
          const somBoxes = parseSomBoxes(msg.som_boxes);
          const tc = (msg.target_coords ?? null) as { x_norm?: number; y_norm?: number } | null;
          setTask((t) => ({
            ...t,
            status: t.status === "idle" ? "running" : t.status,
            thinking: withThought(t.thinking, {
              step: stepIndex, action: str(msg.action), model: modelUsed, text: reasoning, status: str(msg.status),
            }),
            strategyMeta: {
              strategy_used: strategyUsed || t.strategyMeta?.strategy_used || "",
              step_index: stepIndex ?? t.strategyMeta?.step_index ?? null,
              reasoning: reasoning || t.strategyMeta?.reasoning || "",
              model_used: modelUsed || t.strategyMeta?.model_used || "",
            },
          }));
          if (shot) {
            setLive((prev) => ({
              image: shot,
              x: num(tc?.x_norm) ?? prev?.x ?? null,
              y: num(tc?.y_norm) ?? prev?.y ?? null,
              somBoxes: somBoxes.length > 0 ? somBoxes : prev?.somBoxes,
            }));
          } else if (somBoxes.length > 0) {
            setLive((prev) => (prev ? { ...prev, somBoxes } : prev));
          }
          if (strategyUsed || modelUsed || reasoning) {
            addLog(
              "task",
              `[${strategyUsed || "strategy"}${stepIndex !== null ? ` #${stepIndex}` : ""}]${modelUsed ? ` (${modelUsed})` : ""}${reasoning ? ` ${reasoning}` : ""}`,
            );
          }
          break;
        }
        case "nexus.screen.frame": {
          const shot = str(msg.screenshot_base64) || str(msg.data);
          const somBoxes = parseSomBoxes(msg.som_boxes);
          const tc = (msg.target_coords ?? null) as { x_norm?: number; y_norm?: number } | null;
          if (shot) {
            setLive((prev) => ({
              image: shot,
              x: num(tc?.x_norm) ?? prev?.x ?? null,
              y: num(tc?.y_norm) ?? prev?.y ?? null,
              somBoxes: somBoxes.length > 0 ? somBoxes : prev?.somBoxes,
            }));
          } else if (somBoxes.length > 0) {
            setLive((prev) => (prev ? { ...prev, somBoxes } : prev));
          }
          break;
        }
        case "nexus.task.completed": {
          const plan = (msg.plan ?? {}) as { segments?: { title?: string; status?: string }[] };
          const media = (msg.media ?? {}) as { images?: MediaItem[]; videos?: MediaItem[]; links?: MediaItem[] };
          const doneSummary = str(msg.summary, "Task finished");
          const mergedMedia = [
            ...(media.images ?? []).map((x) => ({ type: "image", ...x })),
            ...(media.videos ?? []).map((x) => ({ type: "video", ...x })),
            ...(media.links ?? []).map((x) => ({ type: "link", ...x })),
          ].slice(0, 14);
          setTask((t) => ({
            ...t,
            status: "done",
            progress: 100,
            summary: doneSummary,
            steps: (plan.segments ?? []).map((s) => ({ title: str(s.title), status: str(s.status) })),
            media: mergedMedia,
          }));
          if (activeOrganizerTaskIdRef.current) {
            const tid = activeOrganizerTaskIdRef.current;
            activeOrganizerTaskIdRef.current = null;
            void updateTask(tid, { completed: true, notes: `Completed: ${doneSummary.slice(0, 160)}` }).catch(() => {});
          }
          setClarification(null);
          setConfirmation(null);
          addLog("task", `Done: ${doneSummary}`);
          break;
        }
        case "nexus.task.cancelled": {
          const cancelMsg = str(msg.message, "Stopped");
          setTask((t) => ({ ...t, status: "stopped", summary: cancelMsg }));
          if (activeOrganizerTaskIdRef.current) {
            const tid = activeOrganizerTaskIdRef.current;
            activeOrganizerTaskIdRef.current = null;
            void updateTask(tid, { completed: false, notes: `Cancelled: ${cancelMsg.slice(0, 160)}` }).catch(() => {});
          }
          setConfirmation(null);
          setClarification(null);
          setLive(null);
          addLog("task", str(msg.message, "Task cancelled"));
          break;
        }
        case "nexus.task.failed": {
          const failMsg = str(msg.error, "Task failed");
          showAgain();
          setTask((t) => ({ ...t, status: "failed", summary: failMsg }));
          if (activeOrganizerTaskIdRef.current) {
            const tid = activeOrganizerTaskIdRef.current;
            activeOrganizerTaskIdRef.current = null;
            void updateTask(tid, { completed: false, notes: `Failed: ${failMsg.slice(0, 160)}` }).catch(() => {});
          }
          addLog("error", `Task failed: ${failMsg}`);
          break;
        }
        case "nexus.ui.navigate": {
          const route = str(msg.route, "/");
          const label = str(msg.label, route);
          window.dispatchEvent(new CustomEvent("ultron-navigate", { detail: { route, label } }));
          addLog("info", `Navigated to ${label} (${route})`);
          toast.push("info", `Opened ${label}`);
          break;
        }
        case "nexus.task.confirmation_decided": {
          const ok = msg.approved === true;
          setConfirmation(null);
          setTask((t) => ({ ...t, status: ok ? "running" : t.status }));
          addLog("task", ok ? "Approved by voice" : "Declined by voice");
          break;
        }
        case "nexus.task.waiting_confirmation": {
          const decision = routeConfirmation("target", true);
          if (decision.showApprovalModal) {
            showAgain();
            setTask((t) => ({ ...t, status: "waiting" }));
            setConfirmation({
              planId: str(msg.plan_id),
              segmentId: str(msg.segment_id),
              action: str(msg.action),
              parameters: (msg.parameters ?? {}) as Record<string, unknown>,
              risk: str(msg.risk, "sensitive"),
              message: str(msg.message),
            });
            if (msg.listen === true) listenForApprovalRef.current = { heardSpeech: false, askedAt: Date.now() };
          }
          break;
        }
        case "nexus.task.clarification": {
          const evaluation = (msg.evaluation ?? {}) as { missing_parameters?: { name?: string; description?: string }[] };
          const suggested = Array.isArray(msg.suggested_actions) ? (msg.suggested_actions as { id: string; label: string }[]) : [];
          const questions = Array.isArray(msg.questions) ? (msg.questions as string[]).join(" ") : "";
          showAgain();
          setTask((t) => ({ ...t, status: "waiting" }));
          setClarification({
            planId: str(msg.plan_id),
            question: str(msg.question) || questions || str(msg.message, "ULTRON needs your guidance."),
            actions: suggested,
            params: (evaluation.missing_parameters ?? []).map((p) => ({ name: str(p.name), description: str(p.description) })),
          });
          break;
        }
        case "nexus.task.workflows.list":
        case "nexus.task.workflows": {
          const list = Array.isArray(msg.workflows) ? (msg.workflows as Workflow[]) : [];
          setWorkflows(list);
          break;
        }
        case "nexus.command.requested":
          // one command at a time, in arrival order
          commandChain.current = commandChain.current.then(() => handleCommand(msg));
          break;
        case "nexus.screen.request":
          void handleScreenRequest(msg);
          break;
        case "remote.viewer.active": {
          const newState = reduceViewerState(viewerStateRef.current, msg as any);
          viewerStateRef.current = newState;
          setViewerState(newState);
          if (newState.active) {
            addLog("info", `Screen viewing started by ${newState.viewerName}`);
            toast.push("info", `Screen is being viewed by ${newState.viewerName}`);
            startStreamingLoop();
          } else {
            addLog("info", "Screen viewing ended");
            stopStreamingLoop();
          }
          break;
        }
        case "remote.view.stopped": {
          const newState = reduceViewerState(viewerStateRef.current, msg as any);
          viewerStateRef.current = newState;
          setViewerState(newState);
          stopStreamingLoop();
          const reason = str(msg.message) || str(msg.reason) || "Screen view stopped";
          addLog("info", `Remote view stopped: ${reason}`);
          toast.push("info", `Remote view stopped: ${reason}`);
          break;
        }
        case "remote.view.blocked": {
          const newState = reduceViewerState(viewerStateRef.current, msg as any);
          viewerStateRef.current = newState;
          setViewerState(newState);
          const reason = str(msg.reason, "Sensitive window detected");
          addLog("info", `Screen view paused: ${reason}`);
          toast.push("info", "Sensitive window, view paused");
          break;
        }
        case "remote.view.resumed": {
          const newState = reduceViewerState(viewerStateRef.current, msg as any);
          viewerStateRef.current = newState;
          setViewerState(newState);
          addLog("info", "Screen view resumed");
          toast.push("info", "Screen view resumed");
          break;
        }
        case "nexus.task": {
          if (msg.is_remote) {
            const dispatched = handleRemoteTaskIntake(msg as any, (notice) => {
              toast.push("info", notice);
              addLog("task", notice);
            });
            if (dispatched) {
              resetExecutionAbort();
              sendJson(dispatched);
              setTask({ ...IDLE_TASK, status: "running", goal: dispatched.query, progress: 0, step: "Executing remote task..." });
              setLive(null);
              setClarification(null);
              setConfirmation(null);
            }
          }
          break;
        }
        default:
          break;
      }
    },
    [addLog, handleCommand, handleScreenRequest, sendJson, showAgain, startStreamingLoop, stopStreamingLoop, toast],
  );

  const connect = useCallback(async () => {
    if (disposed.current) return;
    if (
      wsRef.current &&
      (wsRef.current.readyState === WebSocket.OPEN || wsRef.current.readyState === WebSocket.CONNECTING)
    ) {
      return;
    }
    setLink("connecting");
    const [token, localDevId] = await Promise.all([
      getFreshAccessToken(),
      getLocalDeviceId().catch(() => null),
    ]);
    if (!token || disposed.current) {
      setLink("closed");
      return;
    }
    if (
      wsRef.current &&
      (wsRef.current.readyState === WebSocket.OPEN || wsRef.current.readyState === WebSocket.CONNECTING)
    ) {
      return;
    }
    const devSecret = localDevId ? await getDeviceSecret(localDevId).catch(() => null) : null;
    const query = buildNexusWsParams({
      accessToken: token,
      clientId: session.clientId,
      platform: isTauri() ? "desktop" : "browser",
      deviceId: localDevId,
      hasSecret: Boolean(devSecret),
    });
    const ws = new WebSocket(`${CONFIG.WS_BASE_URL}${CONFIG.NEXUS_WS_PATH}?${query}`);
    ws.binaryType = "arraybuffer";
    wsRef.current = ws;

    ws.onopen = () => {
      attempts.current = 0;
      setLinkError("");
      setLink("open");
      const openPayloads = onOpenMessages({
        deviceId: localDevId,
        deviceSecret: devSecret,
      });
      for (const p of openPayloads) {
        ws.send(JSON.stringify(p));
      }
    };
    ws.onmessage = (ev) => {
      if (ev.data instanceof ArrayBuffer) {
        playAudioRef.current(ev.data);
        return;
      }
      try {
        handleMessageRef.current(JSON.parse(String(ev.data)) as Msg);
      } catch {
        /* ignore malformed frames */
      }
    };
    ws.onclose = (ev) => {
      stopStreamingLoopRef.current();
      if (wsRef.current === ws) wsRef.current = null;
      setLink("closed");
      setVoice("idle");
      setTask((t) => (t.status === "running" ? { ...t, status: "failed", summary: "Connection lost" } : t));
      if (disposed.current) return;
      if (!shouldReconnectOnClose(ev.code, ev.reason)) {
        setLinkError(ev.reason || "Device connection rejected (revoked or unauthorized)");
        return;
      }
      const delay = attempts.current >= 8 ? 30000 : Math.min(1000 * 2 ** attempts.current, 15000);
      if (attempts.current >= 8) {
        setLinkError("Server offline — auto-retrying every 30s");
      }
      attempts.current += 1;
      reconnectTimer.current = window.setTimeout(() => void connectRef.current(), delay);
    };
  }, []);

  handleMessageRef.current = handleMessage;
  playAudioRef.current = playAudio;
  stopStreamingLoopRef.current = stopStreamingLoop;
  sendJsonRef.current = sendJson;
  connectRef.current = connect;

  useEffect(() => {
    disposed.current = false;
    void connectRef.current();
    // The screen shield on this PC must know the owner's blocked apps from the first scan on.
    if (session.user?.role === "admin") void syncPrivacyLists().catch(() => {});
    const heartbeat = window.setInterval(() => sendJsonRef.current({ type: "nexus.heartbeat" }), 20000);
    return () => {
      disposed.current = true;
      stopStreamingLoopRef.current();
      window.clearInterval(heartbeat);
      if (reconnectTimer.current) window.clearTimeout(reconnectTimer.current);
      if (levelTimer.current) window.clearInterval(levelTimer.current);
      streamRef.current?.getTracks().forEach((t) => t.stop());
      void audioCtxRef.current?.close();
      audioRef.current?.pause();
      wsRef.current?.close();
    };
  }, []);

  const reconnect = useCallback(() => {
    attempts.current = 0;
    setLinkError("");
    wsRef.current?.close();
    void connect();
  }, [connect]);

  useEffect(() => {
    const onReconnect = () => reconnect();
    const onWake = () => {
      if (!wsRef.current || wsRef.current.readyState === WebSocket.CLOSED) {
        attempts.current = 0;
        void connectRef.current();
      }
    };
    window.addEventListener("nexus-reconnect", onReconnect);
    window.addEventListener("focus", onWake);
    window.addEventListener("online", onWake);
    return () => {
      window.removeEventListener("nexus-reconnect", onReconnect);
      window.removeEventListener("focus", onWake);
      window.removeEventListener("online", onWake);
    };
  }, [reconnect]);

  // Human mouse-takeover auto-pause (Skydive-style safety): pause GUI automation if physical mouse moves significantly outside synthetic windows.
  useEffect(() => {
    if (task.status !== "running" || task.mode !== "gui") return;
    let lastX: number | null = null;
    let lastY: number | null = null;
    const onMouseMove = (ev: MouseEvent) => {
      if (isSyntheticInputWindow()) {
        lastX = ev.screenX;
        lastY = ev.screenY;
        return;
      }
      if (lastX === null || lastY === null) {
        lastX = ev.screenX;
        lastY = ev.screenY;
        return;
      }
      const dist = Math.hypot(ev.screenX - lastX, ev.screenY - lastY);
      if (dist > 36) {
        void abortExecution("Paused: human mouse takeover detected");
        sendJsonRef.current({ type: "nexus.task.abort", reason: "Human mouse takeover detected" });
        setTask((t) => ({ ...t, status: "stopped", summary: "Paused: human mouse takeover detected" }));
        addLog("task", "Paused active GUI task due to human mouse movement");
        toast.push("info", "Task paused: mouse takeover detected");
      }
    };
    window.addEventListener("mousemove", onMouseMove, { passive: true });
    return () => window.removeEventListener("mousemove", onMouseMove);
  }, [task.status, task.mode, addLog, toast]);

  // ---- voice ----
  const stopMeter = useCallback(() => {
    if (levelTimer.current) window.clearInterval(levelTimer.current);
    levelTimer.current = null;
    if (pcmProcessorRef.current) {
      try {
        pcmProcessorRef.current.disconnect();
      } catch {
        /* ignore disconnect error */
      }
      pcmProcessorRef.current.onaudioprocess = null;
      pcmProcessorRef.current = null;
    }
    void audioCtxRef.current?.close();
    audioCtxRef.current = null;
    setLevel(0);
  }, []);

  const startRecording = useCallback(async (opts?: { autoStopOnSilence?: boolean }) => {
    if (recording) return;
    if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) {
      toast.push("error", "Not connected to ULTRON");
      return;
    }
    const mime = pickMime();
    if (!mime) {
      toast.push("error", "This webview cannot record audio in a supported format");
      return;
    }
    autoStopRef.current = Boolean(opts?.autoStopOnSilence);
    try {
      stopPlayback();
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;
      const recorder = new MediaRecorder(stream, { mimeType: mime });
      recorderRef.current = recorder;
      uploadChain.current = Promise.resolve();
      let silentTurn = false;
      const prompt = confirmationRef.current;
      sendJson({
        type: "audio.start",
        mime_type: mime,
        early_stt: true,
        rate: 16000,
        ...(prompt ? { confirm_plan_id: prompt.planId, confirm_segment_id: prompt.segmentId } : {}),
      });

      try {
        const ctx = new AudioContext();
        audioCtxRef.current = ctx;
        const source = ctx.createMediaStreamSource(stream);
        const analyser = ctx.createAnalyser();
        analyser.fftSize = 256;
        source.connect(analyser);

        // Stream lightweight 16kHz mono PCM frames to EarlyTranscriber (runs warm on 250ms pauses)
        if (typeof ctx.createScriptProcessor === "function") {
          const proc = ctx.createScriptProcessor(4096, 1, 1);
          pcmProcessorRef.current = proc;
          const srcRate = ctx.sampleRate || 48000;
          const step = Math.max(1, srcRate / 16000);
          proc.onaudioprocess = (ev) => {
            const ws = wsRef.current;
            if (!ws || ws.readyState !== WebSocket.OPEN) return;
            const input = ev.inputBuffer.getChannelData(0);
            const outLen = Math.floor(input.length / step);
            if (outLen <= 0) return;
            const pcm16 = new Int16Array(outLen);
            for (let i = 0; i < outLen; i++) {
              const s = Math.max(-1, Math.min(1, input[Math.floor(i * step)] ?? 0));
              pcm16[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
            }
            const bytes = new Uint8Array(pcm16.buffer);
            let bin = "";
            for (let i = 0; i < bytes.length; i += 0x2000) {
              bin += String.fromCharCode(...bytes.subarray(i, i + 0x2000));
            }
            ws.send(JSON.stringify({ type: "audio.pcm_chunk", pcm_base64: btoa(bin), rate: 16000 }));
          };
          source.connect(proc);
          proc.connect(ctx.destination);
        }
        const buf = new Uint8Array(analyser.fftSize);
        const prefs = getVoicePreferences();
        const voiceThreshold = Math.max(0.03, 0.12 - prefs.vadSensitivity * 0.08);
        const startedAt = Date.now();
        let heardSpeech = false;
        let lastVoiceAt = startedAt;
        let noiseFloor = voiceThreshold * 0.45;
        // A click when the mic opens, or the echo of ULTRON's own voice, used to count as speech: the
        // recording then stopped after a second of quiet and sent nothing. So the first moment is ignored,
        // and only a run of loud ticks (a spoken word) counts as the owner speaking.
        let loudTicksInARow = 0;
        levelTimer.current = window.setInterval(() => {
          analyser.getByteTimeDomainData(buf);
          let sum = 0;
          for (const v of buf) sum += ((v - 128) / 128) ** 2;
          const curLevel = Math.min(1, Math.sqrt(sum / buf.length) * 3);
          setLevel(curLevel);

          if (autoStopRef.current) {
            const now = Date.now();
            const dynamicThreshold = Math.max(voiceThreshold, noiseFloor * 2.1);
            if (!heardSpeech && curLevel < dynamicThreshold) {
              noiseFloor = noiseFloor * 0.94 + curLevel * 0.06;
            }
            const loud = curLevel >= dynamicThreshold && now - startedAt > MIC_SETTLE_MS;
            loudTicksInARow = loud ? loudTicksInARow + 1 : 0;
            if (loud && (heardSpeech || loudTicksInARow >= SPEECH_MIN_TICKS)) {
              heardSpeech = true;
              lastVoiceAt = now;
            } else if (loud) {
              // Too short so far to be a word; wait for the next tick.
            } else if ((heardSpeech && now - lastVoiceAt > 880) || (!heardSpeech && now - startedAt > 6500)) {
              if (!heardSpeech) silentTurn = true;
              const r = recorderRef.current;
              if (r && r.state !== "inactive") r.stop();
            }
          }
        }, 60);
      } catch {
        /* the level meter is cosmetic */
      }

      recorder.ondataavailable = (e) => {
        if (e.data.size === 0) return;
        uploadChain.current = uploadChain.current.then(async () => {
          const data = await e.data.arrayBuffer();
          const ws = wsRef.current;
          if (ws && ws.readyState === WebSocket.OPEN) ws.send(data);
        });
      };
      recorder.onstop = () => {
        stream.getTracks().forEach((t) => t.stop());
        streamRef.current = null;
        stopMeter();
        // Nothing was said: do not transcribe noise. Otherwise wait for the reply before listening again.
        const type = silentTurn ? "audio.cancel" : "audio.end";
        setVoice(silentTurn ? "idle" : "processing");
        void uploadChain.current.then(() => sendJson({ type }));
        setRecording(false);
      };
      recorder.start(250);
      setRecording(true);
      setTranscript("");
    } catch (e) {
      toast.push("error", `Microphone unavailable: ${e instanceof Error ? e.message : String(e)}`);
    }
  }, [recording, sendJson, stopMeter, toast, stopPlayback]);

  /** A click rather than a hold: keep listening and send when the speaker goes quiet. */
  const stopOnSilence = useCallback(() => {
    autoStopRef.current = true;
  }, []);

  const stopRecording = useCallback(() => {
    const r = recorderRef.current;
    if (r && r.state !== "inactive") r.stop();
  }, []);

  // ---- tasks ----
  const abortTask = useCallback(async () => {
    // 1. Drop command queue and reject running command
    commandChain.current = Promise.resolve();
    void abortExecution("Emergency stop triggered");

    // 2. Stop voice playback immediately
    stopPlayback();
    setVoice("idle");
    stopRecording();

    // 3. Send nexus.task.abort to backend
    sendJson({ type: "nexus.task.abort" });

    // 4. Update UI to Stopped and reset pending state
    setTask((t) => ({ ...t, status: "stopped", summary: "Stopped" }));
    setClarification(null);
    setConfirmation(null);
    setLive(null);
    addLog("task", "Emergency STOP triggered - automation stopped");
    toast.push("error", "Emergency STOP triggered");
  }, [addLog, sendJson, stopRecording, toast, stopPlayback]);

  /**
   * While ULTRON is asking how to go on with a task, what the owner says or types next (voice, task bar
   * or chat) answers that question: the backend joins it to the paused task and continues from the
   * current screen, instead of starting a new task that has forgotten the first one.
   */
  const answerOpenQuestion = useCallback(
    (text: string): boolean => {
      const open = clarificationRef.current;
      const q = text.trim();
      if (!open || !q) return false;
      if (!sendJson({ type: "nexus.task.clarification_reply", plan_id: open.planId, answers: { instruction: q } })) {
        return false;
      }
      setClarification(null);
      setTask((t) => ({ ...t, status: "running", step: "Continuing the task with your guidance..." }));
      addLog("task", `Guidance for the open task: ${q}`);
      return true;
    },
    [addLog, sendJson],
  );

  const runTask = useCallback(
    (query: string): boolean => {
      const q = query.trim();
      if (answerOpenQuestion(q)) return true;
      if (!q || task.status === "running") return false;
      resetExecutionAbort();
      if (!sendJson({ type: "nexus.task", query: q, silent: silentMode, parameters: { background_mode: backgroundMode } })) {
        toast.push("error", "Not connected to ULTRON");
        return false;
      }
      setTask((prev) => ({
        ...IDLE_TASK,
        taskRunSeq: prev.taskRunSeq + 1,
        status: "running",
        goal: q,
        progress: 0,
        step: "Planning...",
      }));
      setLive(null);
      setClarification(null);
      setConfirmation(null);
      addLog("task", `Task: ${q}`);
      const srcPath = typeof window !== "undefined" ? window.location.pathname : "/";
      void createTask({
        title: q.slice(0, 250),
        due_date: todayDateString(),
        recurrence: "none",
        notes: `Source: ${srcPath} | Status: running`,
      })
        .then((created) => {
          activeOrganizerTaskIdRef.current = created.id;
        })
        .catch(() => {});
      return true;
    },
    [addLog, answerOpenQuestion, backgroundMode, sendJson, silentMode, task.status, toast],
  );

  const answerClarification = useCallback(
    (answers: Record<string, string>) => {
      if (!clarification) return;
      sendJson({ type: "nexus.task.clarification_reply", plan_id: clarification.planId, answers });
      setClarification(null);
      setTask((t) => ({ ...t, status: "running" }));
      addLog("task", "Reply sent");
    },
    [addLog, clarification, sendJson],
  );

  const decide = useCallback(
    (approved: boolean) => {
      if (!confirmation) return;
      sendJson({
        type: "nexus.task.confirm",
        plan_id: confirmation.planId,
        segment_id: confirmation.segmentId,
        approved,
      });
      setConfirmation(null);
      setTask((t) => ({ ...t, status: approved ? "running" : t.status }));
      addLog("task", approved ? `Approved ${confirmation.action}` : `Declined ${confirmation.action}`);
    },
    [addLog, confirmation, sendJson],
  );

  const dispatchTextCommand = useCallback(
    (cmd: string): boolean => {
      const q = cmd.trim();
      if (!q) return false;
      // "Hey Ultron, approve" answers the open prompt instead of starting a new command.
      const answer = confirmationRef.current ? parseDecision(q) : null;
      if (answer !== null) {
        decide(answer);
        return true;
      }
      // A typed "haan" / "nahi" right after "N cheezein review ke liye hain, dikhaun?".
      const reviewAnswer = Date.now() - reviewAskedAtRef.current < 90_000 ? parseReviewAnswer(q) : null;
      if (reviewAnswer !== null) {
        reviewAskedAtRef.current = 0;
        listenForReviewRef.current = null;
        if (reviewAnswer) window.dispatchEvent(new CustomEvent(REVIEW_OPEN_EVENT));
        else toast.push("info", "Theek hai, baad mein. Ghanti ke icon mein sab rahega.");
        return true;
      }
      if (answerOpenQuestion(q)) return true;
      interruptSpeech();
      resetExecutionAbort();
      if (!sendJson({ type: "nexus.text.command", text: q, silent: silentMode, parameters: { background_mode: backgroundMode } })) {
        toast.push("error", "Not connected to ULTRON");
        return false;
      }
      setTask((prev) => ({
        ...IDLE_TASK,
        taskRunSeq: prev.taskRunSeq + 1,
        status: "running",
        goal: q,
        progress: 0,
        step: "Executing command...",
      }));
      setLive(null);
      setClarification(null);
      setConfirmation(null);
      addLog("command", `Command: ${q}`);
      return true;
    },
    [addLog, answerOpenQuestion, backgroundMode, decide, interruptSpeech, sendJson, silentMode, toast],
  );

  const setWakeWordEnabled = useCallback((val: boolean) => {
    const updated = saveVoicePreferences({ wakeWordEnabled: val });
    setWakeWordEnabledState(updated.wakeWordEnabled);
    window.dispatchEvent(new CustomEvent("ultron:voice-prefs-changed", { detail: updated }));
  }, []);

  useEffect(() => {
    const onPrefsChanged = (ev: Event) => {
      const detail = (ev as CustomEvent<{ wakeWordEnabled?: boolean }>).detail;
      if (detail && typeof detail.wakeWordEnabled === "boolean") {
        setWakeWordEnabledState(detail.wakeWordEnabled);
      } else {
        setWakeWordEnabledState(getVoicePreferences().wakeWordEnabled);
      }
    };
    window.addEventListener("ultron:voice-prefs-changed", onPrefsChanged);
    return () => window.removeEventListener("ultron:voice-prefs-changed", onPrefsChanged);
  }, []);

  useEffect(() => {
    if (!handsFreeMode || recording || voice !== "idle" || link !== "open") return;
    const timer = window.setTimeout(() => {
      if (handsFreeMode && !recording && voice === "idle" && link === "open") {
        void startRecording({ autoStopOnSilence: true });
      }
    }, 700);
    return () => window.clearTimeout(timer);
  }, [handsFreeMode, recording, voice, link, startRecording]);

  // After ULTRON has spoken its "save as contact?" question, open the mic once for the yes/no.
  // If no speech comes (silent mode, voice failed), open it after 6 seconds anyway.
  useEffect(() => {
    const listen = listenForContactRef.current;
    if (!listen || !contactQuestion || recording || link !== "open") return;
    if (voice === "speaking") {
      listen.heardSpeech = true;
      return;
    }
    if (voice !== "idle") return;
    const waitMs = listen.heardSpeech ? 400 : Math.max(0, 6000 - (Date.now() - contactQuestion.askedAt));
    const timer = window.setTimeout(() => {
      if (listenForContactRef.current !== listen) return;
      listenForContactRef.current = null;
      void startRecording({ autoStopOnSilence: true });
    }, waitMs);
    return () => window.clearTimeout(timer);
  }, [contactQuestion, voice, recording, link, startRecording]);

  // Same for an approval: after the spoken "Approve karun?" open the mic once; the answer goes through
  // dispatchTextCommand -> parseDecision, like a click on Approve / Decline.
  useEffect(() => {
    const listen = listenForApprovalRef.current;
    if (!listen) return;
    if (!confirmation) {
      listenForApprovalRef.current = null; // answered by click
      return;
    }
    if (recording || link !== "open") return;
    if (voice === "speaking") {
      listen.heardSpeech = true;
      return;
    }
    if (voice !== "idle") return;
    const waitMs = listen.heardSpeech ? 400 : Math.max(0, 6000 - (Date.now() - listen.askedAt));
    const timer = window.setTimeout(() => {
      if (listenForApprovalRef.current !== listen) return;
      listenForApprovalRef.current = null;
      void startRecording({ autoStopOnSilence: true });
    }, waitMs);
    return () => window.clearTimeout(timer);
  }, [confirmation, voice, recording, link, startRecording]);

  // After the spoken review reminder, open the mic once (same way as for an approval).
  useEffect(() => {
    const listen = listenForReviewRef.current;
    if (!listen || recording || link !== "open") return;
    if (voice === "speaking") {
      listen.heardSpeech = true;
      return;
    }
    if (voice !== "idle") return;
    const waitMs = listen.heardSpeech ? 400 : Math.max(0, 6000 - (Date.now() - listen.askedAt));
    const timer = window.setTimeout(() => {
      if (listenForReviewRef.current !== listen) return;
      listenForReviewRef.current = null;
      void startRecording({ autoStopOnSilence: true });
    }, waitMs);
    return () => window.clearTimeout(timer);
  }, [voice, recording, link, startRecording]);

  // When the owner has been idle a while, say what is waiting for review (lib/reviewReminder.ts decides when).
  const lastActivityRef = useRef(Date.now());
  const lastReminderRef = useRef(0);
  useEffect(() => {
    const touch = () => {
      lastActivityRef.current = Date.now();
    };
    window.addEventListener("mousemove", touch);
    window.addEventListener("keydown", touch);
    return () => {
      window.removeEventListener("mousemove", touch);
      window.removeEventListener("keydown", touch);
    };
  }, []);
  useEffect(() => {
    const timer = window.setInterval(() => {
      const busy = recording || voice !== "idle" || task.status === "running" || Boolean(confirmation) || link !== "open";
      if (!shouldRemindReview({ now: Date.now(), lastActivity: lastActivityRef.current, lastReminder: lastReminderRef.current, busy, silent: silentMode })) return;
      lastReminderRef.current = Date.now();
      void remindReview().catch(() => {});
    }, 60_000);
    return () => window.clearInterval(timer);
  }, [recording, voice, task.status, confirmation, link, silentMode]);

  const answerContactQuestion = useCallback(
    (save: boolean) => {
      listenForContactRef.current = null;
      setContactQuestion(null);
      void api
        .post("/contacts/suggestion", { save })
        .then((res) => {
          const text = String((res.data?.data ?? res.data)?.text ?? "");
          if (text) toast.push(save ? "ok" : "info", text);
        })
        .catch(() => toast.push("error", "Could not answer the contact question"));
    },
    [toast],
  );

  // Hands-free: talking over a spoken reply stops it, and the effect above then starts listening.
  useEffect(() => {
    if (!handsFreeMode || voice !== "speaking") return;
    let cancelled = false;
    let stream: MediaStream | null = null;
    let ctx: AudioContext | null = null;
    let timer: number | null = null;
    void (async () => {
      try {
        stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
        if (cancelled) {
          stream.getTracks().forEach((track) => track.stop());
          return;
        }
        ctx = new AudioContext();
        const analyser = ctx.createAnalyser();
        analyser.fftSize = 256;
        ctx.createMediaStreamSource(stream).connect(analyser);
        const buf = new Uint8Array(analyser.fftSize);
        let loudTicks = 0;
        timer = window.setInterval(() => {
          analyser.getByteTimeDomainData(buf);
          let sum = 0;
          for (const v of buf) sum += ((v - 128) / 128) ** 2;
          // Higher than the normal speech threshold, and sustained: leftover echo must not count.
          loudTicks = Math.sqrt(sum / buf.length) * 3 > 0.18 ? loudTicks + 1 : 0;
          if (loudTicks >= 6) interruptSpeech();
        }, 60);
      } catch {
        /* without a microphone the Stop Speech button still works */
      }
    })();
    return () => {
      cancelled = true;
      if (timer !== null) window.clearInterval(timer);
      stream?.getTracks().forEach((track) => track.stop());
      void ctx?.close();
    };
  }, [handsFreeMode, voice, interruptSpeech]);

  // "Hey Ultron" continuous wake-word detector when armed in Settings or Voice Console
  useEffect(() => {
    if (!wakeWordEnabled || handsFreeMode || recording || voice !== "idle" || link !== "open") {
      setWakeWordListening(false);
      return;
    }
    const w = window as unknown as {
      SpeechRecognition?: new () => {
        lang: string;
        continuous: boolean;
        interimResults: boolean;
        onresult: ((ev: { results: ArrayLike<ArrayLike<{ transcript: string }> & { isFinal?: boolean }>; resultIndex?: number }) => void) | null;
        onerror: ((ev: { error?: string }) => void) | null;
        onend: (() => void) | null;
        start: () => void;
        stop: () => void;
      };
      webkitSpeechRecognition?: new () => {
        lang: string;
        continuous: boolean;
        interimResults: boolean;
        onresult: ((ev: { results: ArrayLike<ArrayLike<{ transcript: string }> & { isFinal?: boolean }>; resultIndex?: number }) => void) | null;
        onerror: ((ev: { error?: string }) => void) | null;
        onend: (() => void) | null;
        start: () => void;
        stop: () => void;
      };
    };
    const Ctor = w.SpeechRecognition || w.webkitSpeechRecognition;

    let cancelled = false;
    let triggered = false;
    let rec: InstanceType<NonNullable<typeof Ctor>> | null = null;
    let restartTimer: number | null = null;
    let vadCleanup: (() => void) | null = null;
    let speechErrors = 0;

    const triggerWake = (heard: string) => {
      if (cancelled || triggered) return false;
      const match = heard.match(WAKE_PHRASE_RE);
      if (!match) return false;
      const afterWake = heard.slice((match.index ?? 0) + match[0].length).replace(/^[\s,.:!?-]+/, "").trim();
      triggered = true;
      setWakeWordListening(false);
      try { rec?.stop(); } catch { /* ignore */ }
      vadCleanup?.();
      vadCleanup = null;
      playWakeChime();

      if (afterWake.length >= 3) {
        addLog("voice", `Wake triggered: "${afterWake}"`);
        toast.push("info", `Hey Ultron -> "${afterWake}"`);
        dispatchTextCommand(afterWake);
      } else {
        addLog("voice", 'Wake phrase "Hey Ultron" heard — listening...');
        toast.push("info", "Hey Ultron active — speak your command");
        window.setTimeout(() => {
          if (!cancelled) void startRecording({ autoStopOnSilence: true });
        }, 180);
      }
      return true;
    };

    const startVadWakeFallback = async () => {
      if (cancelled || triggered || vadCleanup) return;
      const mime = pickMime();
      if (!mime || typeof navigator === "undefined" || !navigator.mediaDevices?.getUserMedia) {
        setWakeWordListening(false);
        return;
      }
      try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        if (cancelled || triggered) {
          stream.getTracks().forEach((t) => t.stop());
          return;
        }
        const ctx = new AudioContext();
        const source = ctx.createMediaStreamSource(stream);
        const analyser = ctx.createAnalyser();
        analyser.fftSize = 256;
        source.connect(analyser);
        const buf = new Uint8Array(analyser.fftSize);

        let activeRec: MediaRecorder | null = null;
        let chunks: Blob[] = [];
        let speaking = false;
        let speechStartAt = 0;
        let lastVoiceAt = 0;
        let transcribing = false;
        // 23 Dec: music and room noise started a "Hey Ultron" check every few seconds (dozens of
        // "no speech" in 7 minutes, each costing the backend ~5 s of Whisper). So: the room's own noise
        // level is learned, a burst must last WAKE_MIN_BURST_MS, and after an empty result it waits longer.
        let noiseFloor = 0.03;
        let quietUntil = 0;
        let emptyInARow = 0;

        const beginBurst = () => {
          if (activeRec || transcribing || cancelled || triggered) return;
          chunks = [];
          const r = new MediaRecorder(stream, { mimeType: mime });
          activeRec = r;
          r.ondataavailable = (ev) => {
            if (ev.data.size > 0) chunks.push(ev.data);
          };
          r.onstop = async () => {
            activeRec = null;
            const dur = Date.now() - speechStartAt;
            if (cancelled || triggered || dur < WAKE_MIN_BURST_MS || chunks.length === 0) return;
            transcribing = true;
            try {
              const blob = new Blob(chunks, { type: mime });
              const token = await getFreshAccessToken().catch(() => session.accessToken);
              const uid = String(session.user?.id ?? session.userId ?? "2");
              const form = new FormData();
              form.append("file", blob, mime.includes("ogg") ? "wake.ogg" : "wake.webm");
              form.append("user_id", uid);
              const resp = await fetch(`${CONFIG.API_BASE_URL}/speech/transcribe`, {
                method: "POST",
                headers: token ? { Authorization: `Bearer ${token}` } : undefined,
                body: form,
              });
              if (resp.ok) {
                const body = (await resp.json()) as { data?: { transcript?: string }; transcript?: string };
                const text = String(body?.data?.transcript ?? body?.transcript ?? "").trim();
                if (text && triggerWake(text)) emptyInARow = 0;
                else emptyInARow += 1;
              } else {
                emptyInARow += 1;
              }
              // Noise, not "Hey Ultron": 2 s, 4 s, 8 s ... up to 20 s before the next check.
              if (emptyInARow > 0) quietUntil = Date.now() + Math.min(20000, 1000 * 2 ** emptyInARow);
            } catch {
              /* ignore transient wake STT errors */
            } finally {
              transcribing = false;
            }
          };
          r.start(200);
        };

        const timer = window.setInterval(() => {
          if (cancelled || triggered) return;
          analyser.getByteTimeDomainData(buf);
          let sum = 0;
          for (const v of buf) sum += ((v - 128) / 128) ** 2;
          const levelNow = Math.min(1, Math.sqrt(sum / buf.length) * 3);
          const now = Date.now();
          if (!speaking) noiseFloor = noiseFloor * 0.97 + levelNow * 0.03;
          const wakeThreshold = Math.max(0.085, noiseFloor * 2.5);
          if (levelNow >= wakeThreshold && now >= quietUntil) {
            lastVoiceAt = now;
            if (!speaking) {
              speaking = true;
              speechStartAt = now;
              beginBurst();
            }
          } else if (speaking && (now - lastVoiceAt > 650 || now - speechStartAt > 3600)) {
            speaking = false;
            if (activeRec && activeRec.state !== "inactive") activeRec.stop();
          }
          if (speaking && now - speechStartAt > 3600) {
            speaking = false;
            if (activeRec && activeRec.state !== "inactive") activeRec.stop();
          }
        }, 75);

        setWakeWordListening(true);
        vadCleanup = () => {
          window.clearInterval(timer);
          try { if (activeRec && activeRec.state !== "inactive") activeRec.stop(); } catch { /* ignore */ }
          stream.getTracks().forEach((t) => t.stop());
          void ctx.close().catch(() => {});
        };
      } catch {
        setWakeWordListening(false);
      }
    };

    const startListener = () => {
      if (cancelled || triggered) return;
      if (!Ctor) {
        void startVadWakeFallback();
        return;
      }
      try {
        rec = new Ctor();
        rec.lang = "en-IN";
        rec.continuous = true;
        rec.interimResults = true;
        rec.onresult = (ev) => {
          if (cancelled || triggered) return;
          speechErrors = 0;
          const startIdx = typeof ev.resultIndex === "number" ? ev.resultIndex : 0;
          let heard = "";
          let isFinal = false;
          for (let i = startIdx; i < ev.results.length; i++) {
            heard += " " + (ev.results[i]?.[0]?.transcript || "");
            if (ev.results[i]?.isFinal) isFinal = true;
          }
          const match = heard.match(WAKE_PHRASE_RE);
          if (!match) return;
          const afterWake = heard.slice((match.index ?? 0) + match[0].length).replace(/^[\s,.:!?-]+/, "").trim();
          if (afterWake && !isFinal) return;
          triggerWake(heard);
        };
        rec.onerror = (ev) => {
          if (ev.error === "not-allowed") {
            cancelled = true;
            setWakeWordListening(false);
            return;
          }
          speechErrors += 1;
          if (ev.error === "network" || ev.error === "service-not-allowed" || ev.error === "audio-capture" || speechErrors >= 2) {
            try { rec?.stop(); } catch { /* ignore */ }
            rec = null;
            void startVadWakeFallback();
          }
        };
        rec.onend = () => {
          if (vadCleanup) return;
          setWakeWordListening(false);
          if (!cancelled && !triggered) {
            restartTimer = window.setTimeout(startListener, 450);
          }
        };
        rec.start();
        setWakeWordListening(true);
      } catch {
        void startVadWakeFallback();
      }
    };

    startListener();
    return () => {
      cancelled = true;
      setWakeWordListening(false);
      if (restartTimer) window.clearTimeout(restartTimer);
      try { rec?.stop(); } catch { /* ignore */ }
      vadCleanup?.();
    };
  }, [wakeWordEnabled, handsFreeMode, recording, voice, link, addLog, toast, dispatchTextCommand, startRecording]);

  const refreshWorkflows = useCallback(() => {
    sendJson({ type: "nexus.task.workflows" });
  }, [sendJson]);

  const stopRemoteViewing = useCallback(() => {
    stopStreamingLoop();
    sendJson({ type: "remote.view.stop" });
    const newState = reduceViewerState(viewerStateRef.current, { type: "remote.view.stopped" });
    viewerStateRef.current = newState;
    setViewerState(newState);
    if (isTauri()) {
      void import("@tauri-apps/api/event").then(({ emit }) => emit("nexus-status", { status: "idle" }));
    }
    toast.push("info", "Screen viewing stopped");
  }, [sendJson, stopStreamingLoop, toast]);

  useEffect(() => {
    let unlisten: (() => void) | undefined;
    void tauriListen("emergency-stop", () => {
      interruptSpeech();
      stopRemoteViewing();
      void abortTask();
    }).then((fn) => {
      unlisten = fn;
    });
    return () => {
      unlisten?.();
    };
  }, [abortTask, interruptSpeech, stopRemoteViewing]);

  useEffect(() => {
    const onSpotlightCommand = (event: Event) => {
      const detail = (event as CustomEvent<{ command?: string }>).detail;
      const cmd = detail?.command?.trim();
      if (!cmd) return;
      dispatchTextCommand(cmd);
    };
    window.addEventListener("ultron:spotlight-command", onSpotlightCommand);
    return () => window.removeEventListener("ultron:spotlight-command", onSpotlightCommand);
  }, [dispatchTextCommand]);

  // Proactive Notification Briefing on screen wake-up / return after idle
  useEffect(() => {
    let lastHiddenAt = 0;
    const onVisibility = () => {
      if (document.visibilityState === "hidden") {
        lastHiddenAt = Date.now();
        return;
      }
      if (document.visibilityState === "visible" && lastHiddenAt > 0 && Date.now() - lastHiddenAt >= 120_000) {
        lastHiddenAt = 0;
        void fetchInbox()
          .then((inbox) => {
            const pending = (inbox.drafts ?? []).filter((d) => d.status === "pending");
            if (pending.length > 0) {
              const top = pending[0];
              const msg = `Welcome back! ${pending.length} important message(s) need approval (${top.app}: ${top.sender}).`;
              addLog("info", msg);
              toast.push("info", msg);
            }
          })
          .catch(() => {
            /* ignore when offline */
          });
      }
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => document.removeEventListener("visibilitychange", onVisibility);
  }, [addLog, toast]);

  const dismissAmbientBriefing = useCallback(() => {
    setAmbientBriefing(null);
  }, []);

  const activeLinks = useMemo(() => {
    const taskSteps = task.steps?.length ?? 0;
    const workflowCount = workflows.length;
    return taskSteps + workflowCount;
  }, [task.steps, workflows]);

  const value = useMemo<NexusApi>(
    () => ({
      link, linkError, voice, recording, level, transcript, turns, task, live, clarification,
      confirmation, workflows, log, activeLinks, desktopReady: isTauri(),
      viewerState, stopRemoteViewing,
      silentMode, setSilentMode, handsFreeMode, setHandsFreeMode, wakeWordEnabled, setWakeWordEnabled, wakeWordListening, backgroundMode, setBackgroundMode, interruptSpeech, dispatchTextCommand,
      reconnect, startRecording, stopRecording, stopOnSilence, runTask, answerClarification, answerOpenQuestion, decide, refreshWorkflows,
      contactQuestion, answerContactQuestion,
      abortTask,
      dismissTask: () => {
        setTask(IDLE_TASK);
        setLive(null);
      },
      clearLog: () => setLog([]),
      fallbackNotice,
      dismissFallback: () => setFallbackNotice(null),
      ambientBriefing,
      setAmbientBriefing,
      dismissAmbientBriefing,
      engineWarmup,
      setEngineWarmup,
      activePipelineTaskId,
      activePipelineTaskType,
      pipelineNodes,
      pipelineEvents,
      pipelineMetrics,
    }),
    [link, linkError, voice, recording, level, transcript, turns, task, live, clarification, confirmation,
      workflows, log, activeLinks, viewerState, stopRemoteViewing, silentMode, handsFreeMode, wakeWordEnabled, wakeWordListening, backgroundMode, setBackgroundMode, fallbackNotice, ambientBriefing, engineWarmup, activePipelineTaskId, activePipelineTaskType, pipelineNodes, pipelineEvents, pipelineMetrics, interruptSpeech, dispatchTextCommand, reconnect, startRecording, stopRecording, stopOnSilence, runTask, answerClarification, answerOpenQuestion, decide, refreshWorkflows, abortTask, dismissAmbientBriefing, contactQuestion, answerContactQuestion],
  );

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}
