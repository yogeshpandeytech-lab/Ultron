import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { pingServer } from "../api/auth";
import { getUpcomingDates, type UpcomingDateItem } from "../api/contacts";
import { getAmbientBriefing, triggerAmbientBriefing } from "../api/ambient";
import { getEnginesWarmup, triggerEnginesWarmup, type EngineWarmupSnapshot } from "../api/adminConfig";
import { useAuth } from "../AuthContext";
import { useNexus } from "../hooks/NexusProvider";
import { captureFrame, type Frame } from "../desktop/executor";
import { StatusPill } from "../components/StatusPill";
import { canSaveTaskAsMacro, buildMacroPayloadFromTask, defaultMacroNameFromGoal, saveMacro } from "../api/mcp";
import { useToast } from "../components/Toast";
import { Icon } from "../components/Icon";
import { UltronAvatar } from "../components/UltronAvatar";
import { CommandCenterArchitecture } from "../components/CommandCenterArchitecture";
import { GreetingModal, fromUpcomingDate, type GreetingTarget } from "../components/GreetingModal";
import { BRAND } from "../lib/brand";
import { tauriInvoke } from "../lib/tauri";
import { ClaudeRunsCard } from "../components/ClaudeRunsCard";

interface SystemInfoPayload {
  platform: string;
  hostname: string;
  cpuName: string;
  cpuUsage: number;
  logicalCores: number;
  memoryUsedBytes: number;
  memoryTotalBytes: number;
  uptimeSeconds: number;
  activeLinks?: number;
  uptimeHuman?: string;
}

interface RadialTelemetryProps {
  label: string;
  valueLabel: string;
  subLabel: string;
  percent: number;
  accent: "cyan" | "violet" | "crimson" | "emerald";
}

function RadialTelemetryRing({
  label,
  valueLabel,
  subLabel,
  percent,
  accent,
}: RadialTelemetryProps) {
  const clamped = Math.max(0, Math.min(100, Number.isFinite(percent) ? percent : 0));
  const r = 26;
  const c = 2 * Math.PI * r;
  const offset = c - (clamped / 100) * c;
  const [animate, setAnimate] = useState(false);

  useEffect(() => {
    setAnimate(true);
  }, []);

  return (
    <div className={`hud-telemetry-card hud-accent-${accent}`} data-animated={animate}>
      <div className="hud-ring-wrap" aria-hidden="true">
        <svg viewBox="0 0 64 64" className="hud-ring-svg">
          <circle cx="32" cy="32" r={r} className="hud-ring-track" />
          <circle
            cx="32"
            cy="32"
            r={r}
            className="hud-ring-fill"
            strokeDasharray={c}
            strokeDashoffset={offset}
          />
        </svg>
        <span className="hud-ring-pct">{Math.round(clamped)}%</span>
      </div>
      <div className="hud-telemetry-meta">
        <span className="hud-telemetry-label">{label}</span>
        <strong className="hud-telemetry-value">{valueLabel}</strong>
        <span className="muted small">{subLabel}</span>
      </div>
    </div>
  );
}

/** Home Dashboard: 2050 ULTRON HUD, radial telemetry, ambient briefings, and UI accessibility check. */
export function Home() {
  const { user } = useAuth();
  const n = useNexus();
  const navigate = useNavigate();
  const toast = useToast();
  const [latency, setLatency] = useState<number | null>(null);
  const [serverErr, setServerErr] = useState("");
  const [sysInfo, setSysInfo] = useState<SystemInfoPayload | null>(null);
  const [frame, setFrame] = useState<Frame | null>(null);
  const [scanning, setScanning] = useState(false);
  const [scanErr, setScanErr] = useState("");
  const [upcoming, setUpcoming] = useState<UpcomingDateItem[]>([]);
  const [briefingBusy, setBriefingBusy] = useState(false);
  const [macroSaving, setMacroSaving] = useState(false);
  const [warmupState, setWarmupState] = useState<EngineWarmupSnapshot | null>(n.engineWarmup);
  const [rewarmBusy, setRewarmBusy] = useState(false);
  const [engineFilter, setEngineFilter] = useState<string>("all");
  const [greetingTarget, setGreetingTarget] = useState<GreetingTarget | null>(null);

  const check = useCallback(async () => {
    try {
      // One slow reply on a busy PC is not an outage, so ask twice before saying so.
      setLatency(await pingServer().catch(() => pingServer()));
      setServerErr("");
    } catch {
      setLatency(null);
      setServerErr("Backend unreachable");
    }
  }, []);

  const refreshSystem = useCallback(async () => {
    try {
      const info = await tauriInvoke<SystemInfoPayload>("system_info");
      if (info) setSysInfo(info);
    } catch {
      /* ignore outside Tauri */
    }
  }, []);

  useEffect(() => {
    if (n.engineWarmup) {
      setWarmupState(n.engineWarmup);
    }
  }, [n.engineWarmup]);

  useEffect(() => {
    void check();
    void refreshSystem();
    void getUpcomingDates(14).then(setUpcoming).catch(() => {});
    let settled = false;
    void getEnginesWarmup()
      .then((w) => {
        setWarmupState(w);
        n.setEngineWarmup(w);
        settled = w.status === "ready" || w.status === "degraded";
      })
      .catch(() => {});
    void getAmbientBriefing()
      .then((b) => {
        if (b && !b.dismissed) n.setAmbientBriefing(b);
      })
      .catch(() => {});

    const t = window.setInterval(() => {
      if (document.hidden) return;
      void check();
      void getUpcomingDates(14).then(setUpcoming).catch(() => {});
    }, 30000);
    const warmupPoll = window.setInterval(() => {
      if (document.hidden || settled) return;
      void getEnginesWarmup()
        .then((w) => {
          setWarmupState(w);
          n.setEngineWarmup(w);
          if (w.status === "ready" || w.status === "degraded") settled = true;
        })
        .catch(() => {});
    }, 3000);
    const sysTimer = window.setInterval(() => {
      if (!document.hidden) void refreshSystem();
    }, 30000);

    return () => {
      window.clearInterval(t);
      window.clearInterval(warmupPoll);
      window.clearInterval(sysTimer);
    };
  }, [check, refreshSystem]);

  const handleRewarm = async () => {
    setRewarmBusy(true);
    try {
      const snap = await triggerEnginesWarmup();
      setWarmupState(snap);
      n.setEngineWarmup(snap);
      toast.push("info", "Sequential engine warmup pipeline triggered");
    } catch (err) {
      toast.push("error", err instanceof Error ? err.message : "Failed to trigger warmup");
    } finally {
      setRewarmBusy(false);
    }
  };

  const diagnose = async () => {
    setScanning(true);
    setScanErr("");
    try {
      setFrame(await captureFrame(true));
    } catch (e) {
      setFrame(null);
      setScanErr(e instanceof Error ? e.message : String(e));
    } finally {
      setScanning(false);
    }
  };

  const handleRefreshBriefing = async () => {
    setBriefingBusy(true);
    try {
      const b = await triggerAmbientBriefing();
      if (b) n.setAmbientBriefing(b);
    } catch {
      /* backend may not have ambient data ready */
    } finally {
      setBriefingBusy(false);
    }
  };

  const handleSendGreeting = (event: UpcomingDateItem) => {
    setGreetingTarget(fromUpcomingDate(event));
  };

  const handleSaveMacro = async () => {
    if (!canSaveTaskAsMacro(n.task.status, n.task.goal, n.task.steps)) return;
    setMacroSaving(true);
    try {
      const macroName = defaultMacroNameFromGoal(n.task.goal);
      const payload = buildMacroPayloadFromTask(macroName, n.task.goal, n.task.steps);
      await saveMacro(payload);
      toast.push("ok", `Saved macro "${macroName}"`);
    } catch (err) {
      toast.push("error", `Failed to save macro: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setMacroSaving(false);
    }
  };

  const cpuPct = sysInfo ? Math.max(0, Math.min(100, sysInfo.cpuUsage)) : 0;
  const ramPct =
    sysInfo && sysInfo.memoryTotalBytes > 0
      ? (sysInfo.memoryUsedBytes / sysInfo.memoryTotalBytes) * 100
      : 0;
  const ramUsedGb = sysInfo ? (sysInfo.memoryUsedBytes / 1024 ** 3).toFixed(1) : "—";
  const ramTotalGb = sysInfo ? (sysInfo.memoryTotalBytes / 1024 ** 3).toFixed(0) : "—";
  const latencyPct = latency !== null ? Math.max(8, Math.min(100, 100 - (latency / 400) * 100)) : 0;
  const activeModel = n.task.strategyMeta?.model_used || "Core Auto-Router";
  const isFallback = Boolean(n.fallbackNotice);
  const avatarStatus = n.task.status === "running" ? "working" : n.voice;

  return (
    <section className="page">
      <header className="hud-hero card">
        <div className="hud-hero-core">
          <UltronAvatar
            status={avatarStatus}
            recording={n.recording}
            level={n.level}
            size="lg"
            interactive
            shielded={n.viewerState.blocked}
            fallback={isFallback}
          />
        </div>
        <div className="hud-hero-info">
          <div className="hud-kicker">ULTRON 2050 NEURAL COMMAND HUD</div>
          <h2>Welcome back, {user?.name}</h2>
          <p className="muted">
            Autonomous voice, desktop grounding, and proactive intelligence online. Press{" "}
            <kbd className="hud-kbd">Ctrl</kbd>+<kbd className="hud-kbd">Space</kbd> anywhere for Spotlight.
          </p>
          <div className="row wrap gap" style={{ marginTop: 10 }}>
            <StatusPill
              label={n.task.strategyMeta?.vision_mode === "local" ? "Local Vision" : `Model: ${activeModel}`}
              tone={n.task.strategyMeta?.vision_mode === "local" ? "ok" : (isFallback ? "warn" : "ok")}
              title={n.task.strategyMeta?.vision_mode === "local" ? "Edge VLM engaged (offline)" : (n.fallbackNotice || "Primary model chain active")}
            />
            <StatusPill
              label={isFallback ? "Fallback Active" : "Primary Route"}
              tone={isFallback ? "warn" : "ok"}
            />
            <StatusPill
              label={`Core ${n.link}`}
              tone={n.link === "open" ? "ok" : n.link === "connecting" ? "warn" : "bad"}
              title={n.linkError}
            />
            <StatusPill
              label={n.desktopReady ? "Desktop Hands Ready" : "Browser Mode"}
              tone={n.desktopReady ? "ok" : "idle"}
            />
          </div>
        </div>
      </header>

      {/* Radial System Telemetry Rings */}
      <div className="hud-telemetry-grid">
        <RadialTelemetryRing
          label="CPU Load"
          valueLabel={sysInfo ? `${sysInfo.cpuUsage.toFixed(0)}%` : "N/A"}
          subLabel={sysInfo ? `${sysInfo.logicalCores} cores` : "Desktop only"}
          percent={cpuPct}
          accent="cyan"
        />
        <RadialTelemetryRing
          label="Memory"
          valueLabel={sysInfo ? `${ramUsedGb} / ${ramTotalGb} GB` : "N/A"}
          subLabel={sysInfo ? `${Math.round(ramPct)}% allocated` : "Desktop only"}
          percent={ramPct}
          accent="violet"
        />
        <RadialTelemetryRing
          label="Core Latency"
          valueLabel={latency !== null ? `${latency} ms` : serverErr || "Checking"}
          subLabel={latency !== null ? "Uplink nominal" : "Reconnecting"}
          percent={latencyPct}
          accent={latency !== null && latency < 180 ? "emerald" : "crimson"}
        />
        <div className="hud-telemetry-card hud-accent-cyan">
          <div className="hud-telemetry-meta">
            <span className="hud-telemetry-label">Uptime</span>
            <strong className="hud-telemetry-value">
              {sysInfo && sysInfo.uptimeSeconds
                ? `${Math.floor(sysInfo.uptimeSeconds / 3600)}h ${Math.floor((sysInfo.uptimeSeconds % 3600) / 60)}m`
                : "N/A"}
            </strong>
            <span className="muted small">Neural core online time</span>
          </div>
        </div>
        <div className="hud-telemetry-card hud-accent-violet">
          <div className="hud-telemetry-meta">
            <span className="hud-telemetry-label">Active Links</span>
            <strong className="hud-telemetry-value">{n.activeLinks}</strong>
            <span className="muted small">Open connections</span>
          </div>
        </div>
        <div className="hud-telemetry-card hud-accent-emerald">
          <div className="hud-telemetry-meta">
            <span className="hud-telemetry-label">Task Progress</span>
            <strong className="hud-telemetry-value">
              {n.task.progress !== null ? `${n.task.progress}%` : "—"}
            </strong>
            <span className="muted small">Execution status</span>
          </div>
        </div>
        <div className="hud-telemetry-card hud-accent-crimson">
          <div className="hud-telemetry-meta">
            <span className="hud-telemetry-label">Task Engine</span>
            <strong className="hud-telemetry-value" style={{ textTransform: "capitalize" }}>
              {n.task.status}
            </strong>
            <span className="muted small">
              {n.task.goal ? n.task.goal.slice(0, 38) : "Ready for autonomous execution"}
            </span>
            {n.task.progress !== null && (
              <div className="hud-progress-bar">
                <div
                  className="hud-progress-fill"
                  style={{ width: `${n.task.progress}%` }}
                />
              </div>
            )}
          </div>
          <div className="row wrap" style={{ gap: "6px", marginTop: "6px" }}>
            {canSaveTaskAsMacro(n.task.status, n.task.goal, n.task.steps) && (
              <button title="Save the steps of this task so ULTRON can repeat them later"
                type="button"
                className="primary"
                disabled={macroSaving}
                onClick={handleSaveMacro}
                style={{ padding: "4px 8px", fontSize: "12px" }}
              >
                {macroSaving ? "Saving..." : "Save as Macro"}
              </button>
            )}
            <Link to="/console" className="ghost small" style={{ textDecoration: "none", padding: "4px 8px" }}>
              Open Console
            </Link>
          </div>
        </div>
      </div>

      {/* Progressive Dynamic Backend Command Center (2D Flow <-> 3D Depth Layers) */}
      <CommandCenterArchitecture
        taskId={n.activePipelineTaskId}
        taskType={n.activePipelineTaskType}
        taskState={n.task}
        nodes={n.pipelineNodes}
        events={n.pipelineEvents}
        metrics={n.pipelineMetrics}
        warmup={warmupState}
        coreLatencyMs={latency}
        linkState={n.link}
        wakeWordEnabled={n.wakeWordEnabled}
        wakeWordListening={n.wakeWordListening}
      />

      {user?.role === "admin" && <ClaudeRunsCard />}

      {/* Neural Engine Sequential Warmup Pipeline (2050 Telemetry) */}
      <div className={`card pipeline-hud pipeline-hud-${warmupState?.status ?? "idle"}`}>
        <div className="row between wrap" style={{ gap: "12px", marginBottom: 10 }}>
          <div className="row" style={{ gap: 10 }}>
            <span className={`pipeline-reactor pipeline-reactor-${warmupState?.status ?? "idle"}`} aria-hidden="true" />
            <div>
              <h3 style={{ margin: 0 }}>Neural Engine Warmup Pipeline</h3>
              <p className="muted small" style={{ margin: "2px 0 0" }}>
                Sequential startup sequence · Qdrant, BGE-M3, Reranker, Safety, Qwen3-ASR / Whisper STT, Kokoro / Edge TTS &amp; LLM Orchestrator
              </p>
            </div>
          </div>
          <div className="row wrap" style={{ gap: 8 }}>
            <span className="pill">
              <i style={{ background: warmupState?.status === "ready" ? "var(--ok)" : warmupState?.status === "warming" ? "var(--accent)" : "var(--warn)" }} />
              {warmupState?.status === "warming"
                ? `Warming ${warmupState.progress_pct}%`
                : warmupState?.status === "ready"
                  ? `${warmupState.summary.ready}/${warmupState.summary.total} Engines Hot`
                  : warmupState
                    ? `${warmupState.summary.ready} Hot · ${warmupState.summary.failed} Issue · ${warmupState.summary.skipped} Standby`
                    : "Connecting..."}
            </span>
            {user?.role === "admin" && (
              <button title="Check and load all the AI models again"
                type="button"
                className="ghost"
                style={{ padding: "5px 10px", fontSize: 12 }}
                disabled={rewarmBusy || warmupState?.status === "warming"}
                onClick={() => void handleRewarm()}
              >
                <Icon name="refresh" size={14} />
                {warmupState?.status === "warming" ? "Warming..." : rewarmBusy ? "Starting..." : "Re-Warm Pipeline"}
              </button>
            )}
            <Link to="/settings" className="ghost small" style={{ textDecoration: "none", padding: "5px 10px" }}>
              Orchestrator &rarr;
            </Link>
          </div>
        </div>

        <div className="pipeline-beam-track" role="progressbar" aria-valuenow={warmupState?.progress_pct ?? 0} aria-valuemin={0} aria-valuemax={100}>
          <div
            className={`pipeline-beam-fill ${warmupState?.status === "warming" ? "is-animating" : ""}`}
            style={{ width: `${warmupState?.progress_pct ?? 0}%` }}
          />
        </div>

        <div className="row wrap between" style={{ margin: "10px 0 12px", gap: 8 }}>
          <div className="row wrap" style={{ gap: 6 }}>
            {[
              { id: "all", label: "All Stages" },
              { id: "infra", label: "Infra & RAG" },
              { id: "stt", label: "STT Voice" },
              { id: "tts", label: "TTS Voice" },
              { id: "llm", label: "LLM & Vision" },
            ].map((f) => (
              <button title="Show only this group of models"
                key={f.id}
                type="button"
                className={`chip ${engineFilter === f.id ? "pipeline-chip-active" : ""}`}
                style={{ padding: "4px 10px", fontSize: 11.5 }}
                onClick={() => setEngineFilter(f.id)}
              >
                {f.label}
              </button>
            ))}
          </div>
          {warmupState && (
            <div className="row wrap" style={{ gap: 6 }}>
              <span className="badge" style={{ color: "var(--ok)", borderColor: "var(--ok)" }}>Ready: {warmupState.summary.ready}</span>
              <span className="badge" style={{ color: "var(--warn)", borderColor: "var(--warn)" }}>Standby: {warmupState.summary.skipped}</span>
              {warmupState.summary.failed > 0 && (
                <span className="badge" style={{ color: "var(--bad)", borderColor: "var(--bad)" }}>Needs Key/Check: {warmupState.summary.failed}</span>
              )}
            </div>
          )}
        </div>

        {!warmupState || warmupState.engines.length === 0 ? (
          <p className="muted small" style={{ margin: 0 }}>
            Waiting for backend engine pipeline telemetry...
          </p>
        ) : (
          <div className="pipeline-rail">
            {warmupState.engines
              .filter((eng) => {
                if (engineFilter === "all") return true;
                if (engineFilter === "infra") return eng.stage === "infra" || eng.stage === "rag" || eng.stage === "safety";
                if (engineFilter === "llm") return eng.stage === "llm" || eng.stage === "vision";
                return eng.stage === engineFilter;
              })
              .map((eng, idx, arr) => (
                <div key={eng.id} className="pipeline-step-wrap">
                  <div className={`engine-node engine-status-${eng.status}`} title={eng.detail || eng.title}>
                    <div className="row between" style={{ gap: 6 }}>
                      <span className="engine-stage-tag">{eng.stage.toUpperCase()}</span>
                      <span className={`engine-status-pill status-${eng.status}`}>
                        <span className="engine-dot" />
                        {eng.status === "ready"
                          ? "READY"
                          : eng.status === "warming"
                            ? "WARMING"
                            : eng.status === "failed"
                              ? "CHECK KEY"
                              : eng.status === "skipped"
                                ? "STANDBY"
                                : "QUEUED"}
                      </span>
                    </div>
                    <div className="engine-title">{eng.title}</div>
                    <div className="engine-model-meta">
                      <span>{eng.provider}</span>
                      {typeof eng.latency_ms === "number" && (
                        <span className="engine-latency">{eng.latency_ms} ms</span>
                      )}
                    </div>
                    <div className="engine-detail">{eng.detail || "Pending"}</div>
                  </div>
                  {idx < arr.length - 1 && (
                    <div className={`engine-conduit ${eng.status === "ready" ? "conduit-ready" : eng.status === "warming" ? "conduit-warming" : ""}`} aria-hidden="true">
                      <span />
                    </div>
                  )}
                </div>
              ))}
          </div>
        )}
      </div>

      {/* Ambient Briefing Action Card (ULT-111 UI) */}
      <div className="card hud-briefing-card">
        <div className="row between" style={{ marginBottom: 8 }}>
          <div className="row" style={{ gap: 10 }}>
            <Icon name="bolt" />
            <h3>Proactive Ambient Briefing</h3>
            {n.ambientBriefing && (
              <StatusPill
                label={n.ambientBriefing.urgency}
                tone={
                  n.ambientBriefing.urgency === "high"
                    ? "bad"
                    : n.ambientBriefing.urgency === "low"
                      ? "ok"
                      : "warn"
                }
              />
            )}
          </div>
          <div className="row">
            <button title="Make a new summary of your day now"
              type="button"
              className="ghost"
              onClick={() => void handleRefreshBriefing()}
              disabled={briefingBusy}
            >
              {briefingBusy ? "Refreshing..." : "Refresh Briefing"}
            </button>
            {n.ambientBriefing && (
              <button
                type="button"
                className="ghost"
                onClick={n.dismissAmbientBriefing}
                title="Dismiss briefing"
              >
                Dismiss
              </button>
            )}
          </div>
        </div>

        {n.ambientBriefing ? (
          <div className="hud-briefing-body">
            <div className="hud-briefing-title">{n.ambientBriefing.title}</div>
            <p className="muted" style={{ marginBottom: 10 }}>
              {n.ambientBriefing.summary}
            </p>
            <div className="row wrap gap">
              {typeof n.ambientBriefing.tasks_due === "number" && (
                <span className="badge">Tasks due: {n.ambientBriefing.tasks_due}</span>
              )}
              {typeof n.ambientBriefing.unread_count === "number" && (
                <span className="badge">Unread: {n.ambientBriefing.unread_count}</span>
              )}
              {n.ambientBriefing.actions.map((act) => (
                <button title="Do this suggested action"
                  key={act.id}
                  type="button"
                  className={act.tone === "primary" ? "primary" : "ghost"}
                  onClick={() => {
                    if (act.command) {
                      n.dispatchTextCommand(act.command);
                      navigate("/console");
                    } else if (act.route) {
                      navigate(act.route);
                    }
                  }}
                >
                  {act.label}
                </button>
              ))}
            </div>
          </div>
        ) : (
          <p className="muted small" style={{ margin: 0 }}>
            No active ambient briefing right now. ULTRON will surface high-signal summaries here when
            tasks, inbox items, or upcoming events need attention.
          </p>
        )}
      </div>

      <div className="grid3">
        <Link to="/chat" className="card action">
          <Icon name="chat" size={22} />
          <h3>Chat</h3>
          <p className="muted">Ask questions, attach images or a screenshot, dictate by voice.</p>
        </Link>
        <Link to="/console" className="card action">
          <Icon name="mic" size={22} />
          <h3>Voice &amp; Tasks</h3>
          <p className="muted">Talk to {BRAND.appName} or give it work to do on this PC.</p>
        </Link>
        {user?.role === "admin" ? (
          <Link to="/files" className="card action">
            <Icon name="book" size={22} />
            <h3>My Files</h3>
            <p className="muted">Upload PDFs and manage personal documents.</p>
          </Link>
        ) : (
          <Link to="/settings" className="card action">
            <Icon name="sliders" size={22} />
            <h3>Settings</h3>
            <p className="muted">Theme, connection and diagnostics.</p>
          </Link>
        )}
      </div>

      {/* Upcoming Birthdays Card */}
      <div className="card">
        <div className="row between">
          <h3>
            <Icon name="bolt" /> Upcoming Birthdays &amp; Anniversaries
          </h3>
          <Link to="/contacts" className="small">View Contacts &rarr;</Link>
        </div>
        {upcoming.length === 0 ? (
          <p className="muted small" style={{ marginTop: 8 }}>
            No birthdays or anniversaries in the next 14 days.
          </p>
        ) : (
          <div className="row wrap gap" style={{ marginTop: 10 }}>
            {upcoming.map((u, i) => (
              <div
                key={i}
                className="card row between"
                style={{
                  flex: "1 1 280px",
                  margin: 0,
                  padding: "10px 14px",
                  background: "var(--bg2)",
                  border: "1px solid var(--line-solid)",
                }}
              >
                <div>
                  <div style={{ fontWeight: 600 }}>{u.contact_name}</div>
                  <div className="muted small">
                    {u.date_type === "birthday" ? "🎂 Birthday" : "💍 Anniversary"}: {u.event_date}
                  </div>
                </div>
                <div className="row" style={{ gap: 4 }}>
                  <button
                    type="button"
                    className="ghost small"
                    style={{ fontSize: "11px", padding: "2px 6px" }}
                    onClick={() => handleSendGreeting(u)}
                    title="Send greeting"
                  >
                    💌
                  </button>
                  <StatusPill
                    label={u.days_until === 0 ? "Today!" : u.days_until === 1 ? "Tomorrow" : `In ${u.days_until}d`}
                    tone={u.days_until <= 2 ? "warn" : "ok"}
                  />
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="card">
        <div className="row between">
          <div>
            <h3>Screen &amp; UI-tree check</h3>
            <p className="muted small">
              Captures the screen and reads the Windows accessibility tree, exactly what {BRAND.appName} sends the backend
              for accurate clicking.
            </p>
          </div>
          <button title="Take one look at the screen to test whether ULTRON can see it" className="primary" onClick={() => void diagnose()} disabled={scanning || !n.desktopReady}>
            {scanning ? "Scanning..." : "Run check"}
          </button>
        </div>
        {!n.desktopReady && <p className="muted small">Needs the desktop app (npm run tauri dev).</p>}
        {scanErr && <div className="alert">{scanErr}</div>}
        {frame && (
          <>
            <div className="row wrap small">
              <StatusPill label={`${frame.ui_elements.length} elements`} tone={frame.ui_elements.length > 0 ? "ok" : "warn"} />
              <span className="muted">{frame.ui_scan_ms} ms</span>
              <span className="muted">Foreground: {frame.foreground || "unknown"}</span>
              <span className="muted">{frame.physical_width}x{frame.physical_height}</span>
            </div>
            {frame.ui_scan_error && <div className="alert">UI scan: {frame.ui_scan_error}. Clicks fall back to vision-only.</div>}
            <div className="live-frame">
              <img src={`data:image/jpeg;base64,${frame.image_base64}`} alt="Screen capture" />
              {frame.ui_elements.map((el) => (
                <span
                  key={el.id}
                  className="box"
                  title={`${el.type}: ${el.name}`}
                  style={{
                    left: `${(el.x / frame.physical_width) * 100}%`,
                    top: `${(el.y / frame.physical_height) * 100}%`,
                    width: `${(el.w / frame.physical_width) * 100}%`,
                    height: `${(el.h / frame.physical_height) * 100}%`,
                  }}
                />
              ))}
            </div>
          </>
        )}
      </div>

      <GreetingModal target={greetingTarget} onClose={() => setGreetingTarget(null)} />
    </section>
  );
}
