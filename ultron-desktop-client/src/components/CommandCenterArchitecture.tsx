import { useMemo, useState } from "react";
import type { EngineWarmupSnapshot } from "../api/adminConfig";
import type {
  PipelineMetrics,
  PipelineStageNode,
  PipelineStreamEvent,
  TaskState,
  ThinkingEntry,
} from "../hooks/NexusProvider";

export interface CommandCenterProps {
  taskId: string | null;
  taskType: string;
  taskState: TaskState;
  nodes: PipelineStageNode[];
  events: PipelineStreamEvent[];
  metrics: PipelineMetrics;
  warmup: EngineWarmupSnapshot | null;
  coreLatencyMs: number | null;
  linkState: string;
  wakeWordEnabled: boolean;
  wakeWordListening: boolean;
}

const NODE_ICONS: Record<string, string> = {
  ingress: "IN",
  classifier: "CL",
  router: "RT",
  orchestrator: "OR",
  rag: "RG",
  stt: "ST",
  tts: "TT",
  web_search: "WB",
  mcp: "MC",
  desktop_cmd: "OS",
  vision_gui: "VS",
  llm: "LM",
  safety: "SF",
  infra: "DB",
  vision: "VL",
  delivery: "WS",
};

function SparklineSvg({ values, stroke }: { values: number[]; stroke: string }) {
  const safe = values.length >= 2 ? values : [12, 16, 14, 18];
  const max = Math.max(...safe, 1);
  const min = Math.min(...safe, 0);
  const span = Math.max(1, max - min);
  const pts = safe
    .map((v, i) => {
      const x = (i / (safe.length - 1)) * 100;
      const y = 26 - ((v - min) / span) * 20;
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
  const areaPts = `0,28 ${pts} 100,28`;
  return (
    <svg viewBox="0 0 100 28" className="cc-sparkline" preserveAspectRatio="none" aria-hidden="true">
      <polygon points={areaPts} fill={stroke} fillOpacity="0.16" />
      <polyline fill="none" stroke={stroke} strokeWidth="2" points={pts} strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function statusTone(status: string): "ok" | "running" | "error" | "skipped" | "queued" {
  const s = (status || "").toLowerCase();
  if (s === "completed" || s === "ready") return "ok";
  if (s === "running" || s === "warming") return "running";
  if (s === "error" || s === "failed") return "error";
  if (s === "skipped") return "skipped";
  return "queued";
}

export function computeOverallPipelinePct(nodes: PipelineStageNode[]): number {
  if (nodes.length === 0) return 0;
  const maxOverall = Math.max(...nodes.map((n) => n.overall_pct || 0));
  if (maxOverall > 0) return Math.min(100, maxOverall);
  const doneCount = nodes.filter((n) => statusTone(n.status) === "ok" || statusTone(n.status) === "skipped").length;
  return Math.round((doneCount / nodes.length) * 100);
}

/** Progressive real-time Backend Architecture Command Center (2D Flow <-> 3D Layered View). */
export function CommandCenterArchitecture({
  taskId,
  taskType,
  taskState,
  nodes,
  events,
  metrics,
  warmup,
  coreLatencyMs,
  linkState,
  wakeWordEnabled,
  wakeWordListening,
}: CommandCenterProps) {
  const [viewMode, setViewMode] = useState<"2d" | "3d">("2d");
  const [liveFlow, setLiveFlow] = useState(true);
  const [showProgress, setShowProgress] = useState(true);
  const [highlightActive, setHighlightActive] = useState(true);
  const [selectedNodeKey, setSelectedNodeKey] = useState<string | null>(null);
  const [eventFilter, setEventFilter] = useState<"all" | "running" | "error">("all");

  const overallPct = useMemo(() => computeOverallPipelinePct(nodes), [nodes]);
  const activeStage = useMemo(
    () =>
      nodes.find((n) => n.node === selectedNodeKey) ||
      [...nodes].reverse().find((n) => statusTone(n.status) === "running") ||
      nodes[nodes.length - 1] ||
      null,
    [nodes, selectedNodeKey],
  );

  const visibleEvents = useMemo(() => {
    if (eventFilter === "running") return events.filter((e) => statusTone(e.status) === "running");
    if (eventFilter === "error") return events.filter((e) => statusTone(e.status) === "error");
    return events;
  }, [events, eventFilter]);

  const activeTaskCount = (taskState.status === "running" ? 1 : 0) + (warmup?.status === "warming" ? 1 : 0);
  const readinessPct = warmup?.summary?.total
    ? Math.round((warmup.summary.ready / warmup.summary.total) * 100)
    : linkState === "open"
      ? 100
      : 0;
  const errorRate = metrics.totalOps > 0 ? ((metrics.errorCount / metrics.totalOps) * 100).toFixed(2) : "0.00";

  const ringRadius = 32;
  const ringCircum = 2 * Math.PI * ringRadius;
  const ringOffset = ringCircum - (overallPct / 100) * ringCircum;

  const coreServices = useMemo(() => {
    const pick = (stageKey: string, fallbackLabel: string) => {
      const list = (warmup?.engines || []).filter((e) => e.stage === stageKey);
      const ready = list.find((e) => e.status === "ready");
      const any = ready || list[0];
      return {
        label: fallbackLabel,
        state: any ? (any.status === "ready" ? "Healthy" : any.status === "failed" ? "Degraded" : "Standby") : linkState === "open" ? "Healthy" : "Offline",
        tone: any?.status === "ready" ? "ok" : any?.status === "failed" ? "error" : "warn",
        detail: any?.provider || "idle",
      };
    };
    return [
      { label: "FastAPI + WebSocket Core", state: linkState === "open" ? "Healthy" : "Reconnecting", tone: linkState === "open" ? "ok" : "error", detail: "127.0.0.1:8000" },
      pick("infra", "Qdrant Vector Matrix"),
      pick("stt", "STT Voice Chain (Qwen3/Parakeet)"),
      pick("tts", "TTS Voice Chain (Qwen3/Fish/Kokoro)"),
      pick("llm", "LLM & FreeLLMModels Router"),
    ];
  }, [warmup, linkState]);

  return (
    <section className="card cc-shell" aria-label="Dynamic Backend Command Center">
      {/* Top 4 Sparkline KPI Cards */}
      <div className="cc-kpi-grid">
        <div className="cc-kpi-card cc-kpi-cyan">
          <div className="cc-kpi-head">
            <span className="cc-kpi-label">Active Pipelines</span>
            <strong className="cc-kpi-value">{activeTaskCount}</strong>
            <span className="cc-kpi-sub">
              {wakeWordEnabled ? (wakeWordListening ? '"Hey Ultron" Armed' : "Wake Standby") : "Voice Manual"}
            </span>
          </div>
          <SparklineSvg values={[1, 2, 1, 3, activeTaskCount + 1, 2, activeTaskCount + 1]} stroke="#2de2e6" />
        </div>

        <div className="cc-kpi-card cc-kpi-blue">
          <div className="cc-kpi-head">
            <span className="cc-kpi-label">Stage Events / Live</span>
            <strong className="cc-kpi-value">{metrics.totalOps}</strong>
            <span className="cc-kpi-sub">{nodes.length} active node(s) rendered</span>
          </div>
          <SparklineSvg values={[4, 8, 6, 11, 9, 14, Math.max(2, nodes.length * 2)]} stroke="#4cc9f0" />
        </div>

        <div className="cc-kpi-card cc-kpi-violet">
          <div className="cc-kpi-head">
            <span className="cc-kpi-label">Avg Stage Latency</span>
            <strong className="cc-kpi-value">
              {metrics.avgLatencyMs > 0 ? `${metrics.avgLatencyMs} ms` : coreLatencyMs !== null ? `${coreLatencyMs} ms` : "—"}
            </strong>
            <span className="cc-kpi-sub">Live WebSocket telemetry</span>
          </div>
          <SparklineSvg values={metrics.latencyHistory} stroke="#a855f7" />
        </div>

        <div className="cc-kpi-card cc-kpi-green">
          <div className="cc-kpi-head">
            <span className="cc-kpi-label">Readiness / Error Rate</span>
            <strong className="cc-kpi-value">
              {readinessPct}% <span className="muted small">/ {errorRate}% err</span>
            </strong>
            <span className="cc-kpi-sub">
              {warmup?.summary ? `${warmup.summary.ready}/${warmup.summary.total} engines hot` : "Awaiting warmup"}
            </span>
          </div>
          <SparklineSvg values={[85, 88, 92, 95, readinessPct || 90]} stroke="#3ddc97" />
        </div>
      </div>

      {/* Main Split: Left Canvas + Pipeline + Timeline, Right Execution Rail */}
      <div className="cc-main-grid">
        <div className="cc-left-col">
          {/* Dynamic Progressive Architecture Canvas */}
          <div className="cc-canvas-panel">
            <div className="cc-panel-header">
              <div>
                <h3 style={{ margin: 0 }}>Dynamic Backend Architecture</h3>
                <p className="muted small" style={{ margin: "2px 0 0" }}>
                  Nodes mount live step-by-step only as your request activates each subsystem · Task:{" "}
                  <strong>{taskId || "IDLE"}</strong> ({taskType})
                </p>
              </div>
              <div className="cc-controls">
                <div className="cc-segmented" role="group" aria-label="Architecture view mode">
                  <button title="Show the steps of the task as a flat flow"
                    type="button"
                    className={`cc-seg-btn ${viewMode === "2d" ? "is-active" : ""}`}
                    onClick={() => setViewMode("2d")}
                  >
                    2D Flow
                  </button>
                  <button title="Show the steps of the task as stacked 3D layers"
                    type="button"
                    className={`cc-seg-btn ${viewMode === "3d" ? "is-active" : ""}`}
                    onClick={() => setViewMode("3d")}
                  >
                    3D Layers
                  </button>
                </div>
                <label className="cc-toggle">
                  <input type="checkbox" checked={liveFlow} onChange={(e) => setLiveFlow(e.target.checked)} />
                  <span>Live Flow</span>
                </label>
                <label className="cc-toggle">
                  <input type="checkbox" checked={showProgress} onChange={(e) => setShowProgress(e.target.checked)} />
                  <span>Progress %</span>
                </label>
                <label className="cc-toggle">
                  <input type="checkbox" checked={highlightActive} onChange={(e) => setHighlightActive(e.target.checked)} />
                  <span>Highlight</span>
                </label>
              </div>
            </div>

            {nodes.length === 0 ? (
              <div className="cc-empty-stage">
                <div className="cc-empty-pulse" />
                <div>
                  <strong>Standing by for live execution trace</strong>
                  <p className="muted small" style={{ margin: "4px 0 0" }}>
                    Say <code>"Hey Ultron"</code>, ask a question in Chat, or run a command — each active stage
                    (Ingress &rarr; Classifier &rarr; RAG/Search &rarr; LLM &rarr; STT/TTS &rarr; Delivery) will render here dynamically in real time.
                  </p>
                </div>
              </div>
            ) : (
              <div className={`cc-graph-stage mode-${viewMode} ${liveFlow ? "flow-animated" : ""}`}>
                {nodes.map((node, idx) => {
                  const tone = statusTone(node.status);
                  const isHighlighted = highlightActive && (tone === "running" || node.node === activeStage?.node);
                  return (
                    <div key={`${node.task_id}-${node.node}`} className="cc-graph-step">
                      <button
                        type="button"
                        className={`cc-arch-node tone-${tone} ${isHighlighted ? "is-highlighted" : ""}`}
                        onClick={() => setSelectedNodeKey(node.node)}
                        title={node.subtitle || node.label}
                      >
                        <div className="cc-node-top">
                          <span className="cc-node-glyph">{NODE_ICONS[node.node] || "ST"}</span>
                          <span className={`cc-node-pill tone-${tone}`}>
                            <i />
                            {tone === "ok"
                              ? "DONE"
                              : tone === "running"
                                ? "ACTIVE"
                                : tone === "error"
                                  ? "ERROR"
                                  : tone === "skipped"
                                    ? "STANDBY"
                                    : "QUEUE"}
                          </span>
                        </div>
                        <div className="cc-node-title">{node.label}</div>
                        <div className="cc-node-sub">{node.subtitle || node.route || node.node}</div>
                        {showProgress && (
                          <div className="cc-node-bar-row">
                            <div className="cc-node-bar">
                              <span style={{ width: `${node.node_pct}%` }} />
                            </div>
                            <span className="cc-node-pct">
                              {node.node_pct}%{typeof node.latency_ms === "number" ? ` · ${node.latency_ms}ms` : ""}
                            </span>
                          </div>
                        )}
                      </button>
                      {idx < nodes.length - 1 && (
                        <div className={`cc-connector tone-${tone}`} aria-hidden="true">
                          <span className="cc-connector-pulse" />
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* Numbered Live Execution Pipeline Cards (01, 02, 03...) */}
          <div className="cc-pipeline-panel">
            <div className="row between wrap" style={{ gap: 8, marginBottom: 10 }}>
              <div>
                <h4 style={{ margin: 0 }}>Live Execution Pipeline</h4>
                <span className="muted small">Real-time step sequence for active task</span>
              </div>
              <div className="row" style={{ gap: 8 }}>
                <span className="badge">Task: {taskId || "STANDBY"}</span>
                <span
                  className="badge"
                  style={{
                    color: overallPct >= 100 ? "var(--ok)" : "var(--accent)",
                    borderColor: overallPct >= 100 ? "var(--ok)" : "var(--accent)",
                  }}
                >
                  {overallPct >= 100 ? "COMPLETED" : nodes.length > 0 ? "IN PROGRESS" : "IDLE"}
                </span>
              </div>
            </div>

            <div className="cc-step-strip">
              {nodes.length === 0 ? (
                <div className="muted small">No steps executed in this trace yet.</div>
              ) : (
                nodes.map((node, i) => {
                  const tone = statusTone(node.status);
                  return (
                    <div
                      key={`pipe-${node.task_id}-${node.node}`}
                      className={`cc-step-card tone-${tone} ${selectedNodeKey === node.node ? "is-selected" : ""}`}
                      onClick={() => setSelectedNodeKey(node.node)}
                    >
                      <div className="row between" style={{ marginBottom: 4 }}>
                        <span className="cc-step-num">{String(i + 1).padStart(2, "0")}</span>
                        <span className="cc-step-time">
                          {typeof node.latency_ms === "number" ? `${node.latency_ms}ms` : node.timestamp}
                        </span>
                      </div>
                      <div className="cc-step-title">{node.label}</div>
                      <div className="cc-step-state">
                        {tone === "ok"
                          ? "Completed"
                          : tone === "running"
                            ? "Processing"
                            : tone === "error"
                              ? "Failed"
                              : "Standby"}
                      </div>
                      <div className="cc-step-bar">
                        <span style={{ width: `${node.node_pct}%` }} />
                      </div>
                      <div className="cc-step-pct">{node.node_pct}%</div>
                    </div>
                  );
                })
              )}
            </div>
          </div>

          {/* Bottom 4D Execution Timeline Scrubber */}
          <div className="cc-timeline-panel">
            <div className="row between wrap" style={{ marginBottom: 8 }}>
              <strong style={{ fontSize: 13 }}>Execution Timeline (Progressive Trace)</strong>
              <span className="muted small">
                {nodes.length} stage{nodes.length === 1 ? "" : "s"} · Overall {overallPct}%
              </span>
            </div>
            <div className="cc-timeline-track">
              {nodes.map((node, idx) => {
                const tone = statusTone(node.status);
                return (
                  <button title="Show the details of this step"
                    key={`tl-${node.task_id}-${node.node}`}
                    type="button"
                    className={`cc-timeline-chip tone-${tone} ${activeStage?.node === node.node ? "is-active" : ""}`}
                    onClick={() => setSelectedNodeKey(node.node)}
                  >
                    <span className="cc-tl-index">{String(idx + 1).padStart(2, "0")}</span>
                    <span className="cc-tl-name">{node.label}</span>
                    <span className="cc-tl-ms">
                      {typeof node.latency_ms === "number" ? `${node.latency_ms}ms` : `${node.node_pct}%`}
                    </span>
                  </button>
                );
              })}
            </div>
          </div>
        </div>

        {/* Right Telemetry Rail: Real-Time Gauge + Event Stream + Service Health */}
        <aside className="cc-right-col">
          {taskState.status === "running" && <LiveThought entries={taskState.thinking ?? []} />}
          <div className="cc-side-card">
            <div className="row between" style={{ marginBottom: 8 }}>
              <strong style={{ fontSize: 13 }}>Execution in Real Time</strong>
              <span className="badge">{overallPct}%</span>
            </div>
            <div className="cc-gauge-row">
              <div className="cc-gauge-wrap">
                <svg viewBox="0 0 80 80" className="cc-gauge-svg">
                  <circle cx="40" cy="40" r={ringRadius} className="cc-gauge-track" />
                  <circle
                    cx="40"
                    cy="40"
                    r={ringRadius}
                    className="cc-gauge-fill"
                    strokeDasharray={ringCircum}
                    strokeDashoffset={ringOffset}
                  />
                </svg>
                <span className="cc-gauge-pct">{overallPct}%</span>
              </div>
              <div className="cc-gauge-meta">
                <div style={{ fontWeight: 600 }}>{taskId || "No Active Task"}</div>
                <div className="muted small">{taskType}</div>
                <div className="muted small" style={{ marginTop: 4 }}>
                  Stage: {activeStage ? activeStage.label : "Standing by"}
                </div>
              </div>
            </div>
            {activeStage && (
              <div className="cc-focus-box">
                <div className="muted small">Focused Stage</div>
                <div style={{ fontWeight: 600, fontSize: 12.5 }}>{activeStage.label}</div>
                <div className="muted small">{activeStage.subtitle || activeStage.route}</div>
              </div>
            )}
          </div>

          <div className="cc-side-card">
            <div className="row between" style={{ marginBottom: 8 }}>
              <strong style={{ fontSize: 13 }}>Live Event Stream</strong>
              <select
                aria-label="Filter live stream"
                value={eventFilter}
                onChange={(e) => setEventFilter(e.target.value as "all" | "running" | "error")}
                style={{ width: "auto", padding: "2px 6px", fontSize: 11 }}
              >
                <option value="all">All</option>
                <option value="running">Active</option>
                <option value="error">Errors</option>
              </select>
            </div>
            <div className="cc-event-list">
              {visibleEvents.length === 0 ? (
                <div className="muted small">Awaiting live WebSocket events...</div>
              ) : (
                visibleEvents.slice(0, 10).map((ev) => (
                  <div key={ev.id} className={`cc-event-row tone-${statusTone(ev.status)}`}>
                    <span className="cc-event-dot" />
                    <div className="cc-event-body">
                      <div className="cc-event-title">
                        {ev.label} ({ev.node_pct}%)
                      </div>
                      <div className="cc-event-sub">{ev.subtitle || ev.task_id}</div>
                    </div>
                    <span className="cc-event-ts">{ev.timestamp}</span>
                  </div>
                ))
              )}
            </div>
          </div>

          <div className="cc-side-card">
            <div className="row between" style={{ marginBottom: 8 }}>
              <strong style={{ fontSize: 13 }}>Service Health</strong>
              <span className="small" style={{ color: "var(--ok)" }}>
                {coreServices.filter((s) => s.tone === "ok").length}/{coreServices.length} Healthy
              </span>
            </div>
            <div className="cc-health-list">
              {coreServices.map((svc) => (
                <div key={svc.label} className="cc-health-row">
                  <span className={`cc-health-dot tone-${svc.tone}`} />
                  <span className="cc-health-name">{svc.label}</span>
                  <span className={`cc-health-state tone-${svc.tone}`}>{svc.state}</span>
                </div>
              ))}
            </div>
          </div>
        </aside>
      </div>
    </section>
  );
}

/**
 * What ULTRON is doing or thinking right now. Each new step replaces the last one, and the card goes
 * away when the task ends: only the final answer stays on screen (owner's choice, 2026-12-22).
 */
function LiveThought({ entries }: { entries: ThinkingEntry[] }) {
  const now = entries[entries.length - 1];
  return (
    <div className="cc-side-card cc-thinking">
      <div className="row between" style={{ marginBottom: 8 }}>
        <strong style={{ fontSize: 13 }}>Abhi kya chal raha hai</strong>
        <span className="small muted">{now?.model || "Soch raha hai..."}</span>
      </div>
      {now ? (
        <div key={now.at} className="cc-thinking-now">
          <div className="cc-event-title">
            {now.step !== null ? `Step ${now.step}` : "Soch"}
            {now.action ? ` · ${now.action}` : ""}
          </div>
          <div className="cc-event-sub cc-thinking-text">{now.text}</div>
        </div>
      ) : (
        <div className="muted small">Kaam shuru ho raha hai...</div>
      )}
    </div>
  );
}
