import { useCallback, useEffect, useState, type FormEvent, useRef } from "react";
import { useNexus } from "../hooks/NexusProvider";
import { StatusPill } from "../components/StatusPill";
import { Orb } from "../components/Orb";
import { LiveViewPanel } from "../components/LiveView";
import { AnimatedReply } from "../components/AnimatedReply";
import { cleanDisplayText } from "../lib/text";
import { Icon } from "../components/Icon";
import { useToast } from "../components/Toast";
import { openExternal } from "../lib/tauri";
import { BRAND } from "../lib/brand";
import { errorMessage } from "../api/client";
import {
  buildMacroPayloadFromTask,
  canSaveTaskAsMacro,
  defaultMacroNameFromGoal,
  deleteMacro,
  getMacros,
  saveMacro,
  type MacroRecord,
} from "../api/mcp";

const RISK_TEXT: Record<string, string> = {
  safe: "Low risk",
  sensitive: "Sensitive: changes something on your PC",
  dangerous: "Dangerous: cannot be undone",
};

function ClarificationCard() {
  const n = useNexus();
  const c = n.clarification;
  const [values, setValues] = useState<Record<string, string>>({});
  const [instruction, setInstruction] = useState("");
  if (!c) return null;
  const reply = (extra: Record<string, string>) => {
    n.answerClarification({ ...values, ...extra });
    setValues({});
    setInstruction("");
  };
  return (
    <div className="card callout">
      <h3>ULTRON needs your input</h3>
      <p>{c.question}</p>
      {c.params.map((p) => (
        <label key={p.name} className="field">
          <span>{p.description || p.name}</span>
          <input value={values[p.name] ?? ""} onChange={(e) => setValues({ ...values, [p.name]: e.target.value })} />
        </label>
      ))}
      {c.actions.length > 0 && (
        <>
          <input value={instruction} onChange={(e) => setInstruction(e.target.value)} placeholder="Optional instruction (e.g. a command to run)" />
          <div className="row wrap">
            {c.actions.map((a) => (
              <button title="Continue the task with this option" key={a.id} className={a.id === "cancel" ? "ghost danger-btn" : "ghost"} onClick={() => reply({ action: a.id, instruction })}>{a.label}</button>
            ))}
            {instruction.trim() && (
              <button title="Continue the task with the instruction you typed" type="button" className="primary" onClick={() => reply({ action: "custom", instruction })}>Run Custom Instruction</button>
            )}
            <button type="button" className="ghost danger-btn" onClick={() => void n.abortTask()} title="Abort and dismiss this task">Cancel / Dismiss</button>
          </div>
        </>
      )}
      {c.params.length > 0 && c.actions.length === 0 && (
        <div className="row wrap">
          <button title="Let the task carry on as it is" className="primary" onClick={() => reply({})}>Continue</button>
          <button title="Stop this task completely" type="button" className="ghost danger-btn" onClick={() => void n.abortTask()}>Cancel / Dismiss</button>
        </div>
      )}
    </div>
  );
}

/** Voice & Autonomous Tasks Console: Push-to-talk voice orb, desktop task automation stepper, and emergency stop. */
export function Console() {
  const n = useNexus();
  const pressedAt = useRef(0);
  const toast = useToast();
  const [query, setQuery] = useState("");
  const [macros, setMacros] = useState<MacroRecord[]>([]);
  const [macrosLoading, setMacrosLoading] = useState(false);
  const [macrosOpen, setMacrosOpen] = useState(true);
  const [macroFormOpen, setMacroFormOpen] = useState(false);
  const [macroName, setMacroName] = useState("");
  const [macroSaving, setMacroSaving] = useState(false);
  const connected = n.link === "open";
  const running = n.task.status === "running";
  const voiceBusy = n.voice !== "idle" && !n.recording;

  const refreshMacros = useCallback(async () => {
    setMacrosLoading(true);
    try {
      const list = await getMacros();
      setMacros(list);
    } catch {
      /* backend may be offline or macros endpoint unavailable */
    } finally {
      setMacrosLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshMacros();
  }, [refreshMacros]);

  const handleOpenSaveMacro = () => {
    setMacroName(defaultMacroNameFromGoal(n.task.goal));
    setMacroFormOpen(true);
  };

  const handleSaveMacro = async (e: FormEvent) => {
    e.preventDefault();
    setMacroSaving(true);
    try {
      const payload = buildMacroPayloadFromTask(macroName, n.task.goal, n.task.steps);
      const saved = await saveMacro(payload);
      setMacros((prev) => [saved, ...prev.filter((m) => m.id !== saved.id)]);
      setMacroFormOpen(false);
      setMacrosOpen(true);
      toast.push("ok", `Saved macro "${saved.name}"`);
    } catch (err) {
      toast.push("error", errorMessage(err, "Failed to save macro"));
    } finally {
      setMacroSaving(false);
    }
  };

  const handleDeleteMacro = async (macro: MacroRecord) => {
    try {
      await deleteMacro(macro.id);
      setMacros((prev) => prev.filter((m) => m.id !== macro.id));
      toast.push("info", `Deleted macro "${macro.name}"`);
    } catch (err) {
      toast.push("error", errorMessage(err, "Failed to delete macro"));
    }
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!query.trim()) return;
    if (query.trim().startsWith("/")) {
      if (n.dispatchTextCommand(query)) setQuery("");
    } else {
      if (n.runTask(query)) setQuery("");
    }
  };

  const handleQuickCommand = (prefix: string) => {
    setQuery(prefix);
  };

  return (
    <section className="page console">
      <header className="page-head">
        <h2>Voice &amp; Tasks</h2>
        <div className="row">
          <StatusPill label={connected ? "Core online" : n.link} tone={connected ? "ok" : n.link === "connecting" ? "warn" : "bad"} title={n.linkError} />
          {!connected && <button title="Connect to the ULTRON backend again" className="ghost" onClick={n.reconnect}>Reconnect</button>}
        </div>
      </header>
      {n.linkError && <div className="alert">{n.linkError}</div>}
      {n.fallbackNotice && (
        <div className="callout danger row between" style={{ padding: "8px 12px", marginBottom: "10px", borderRadius: "10px" }}>
          <span style={{ fontSize: "0.85rem" }}><Icon name="alert" size={14} /> {n.fallbackNotice}</span>
          <button title="Hide this notice" type="button" className="ghost" style={{ padding: "2px 8px", fontSize: "0.75rem" }} onClick={n.dismissFallback}>Dismiss</button>
        </div>
      )}

      {n.confirmation && (
        <div className="card callout danger">
          <h3><Icon name="alert" /> Approve this step?</h3>
          <p>
            {BRAND.appName} wants to run <b>{n.confirmation.action}</b>. {RISK_TEXT[n.confirmation.risk] ?? ""}
          </p>
          <pre className="params">{JSON.stringify(n.confirmation.parameters, null, 2)}</pre>
          <div className="row">
            <button title="Allow this step and let ULTRON carry it out" className="primary" onClick={() => n.decide(true)}><Icon name="check" /> Approve</button>
            <button title="Do not allow this step" className="ghost" onClick={() => n.decide(false)}><Icon name="x" /> Decline</button>
          </div>
        </div>
      )}
      <ClarificationCard />

      <div className="grid2">
        <div className="card voice-card">
          <div className="row between">
            <h3>Voice Assistant</h3>
            <div className="row wrap" style={{ gap: "6px" }}>
              <button
                type="button"
                className={`ghost ${n.wakeWordEnabled ? "primary" : ""}`}
                style={{ fontSize: "0.75rem", padding: "3px 8px" }}
                onClick={() => n.setWakeWordEnabled(!n.wakeWordEnabled)}
                title='Listen in background for "Hey Ultron"'
              >
                {n.wakeWordListening ? 'Wake: "Hey Ultron" ARMED' : `Wake Word: ${n.wakeWordEnabled ? "ON" : "OFF"}`}
              </button>
              <button
                type="button"
                className={`ghost ${n.handsFreeMode ? "primary" : ""}`}
                style={{ fontSize: "0.75rem", padding: "3px 8px" }}
                onClick={() => n.setHandsFreeMode(!n.handsFreeMode)}
                title="Continuous hands-free conversation"
              >
                Hands-Free: {n.handsFreeMode ? "ON" : "OFF"}
              </button>
              <button
                type="button"
                className={`ghost ${n.silentMode ? "danger-btn" : ""}`}
                style={{ fontSize: "0.75rem", padding: "3px 8px" }}
                onClick={() => n.setSilentMode(!n.silentMode)}
                title="Mute spoken voice responses"
              >
                {n.silentMode ? "Voice Muted" : "Voice On"}
              </button>
              <button
                type="button"
                className={`ghost ${n.backgroundMode ? "primary" : ""}`}
                style={{ fontSize: "0.75rem", padding: "3px 8px" }}
                onClick={() => n.setBackgroundMode(!n.backgroundMode)}
                title="Zero-Cursor Background Mode: prefer background.click / background.type / UIA & private capture without moving your visible cursor"
              >
                Zero-Cursor BG: {n.backgroundMode ? "ON" : "OFF"}
              </button>
            </div>
          </div>
          <p className="muted small">
            {n.handsFreeMode
              ? "Hands-free active: speak naturally (auto-sends on silence), click orb to interrupt."
              : n.wakeWordListening
                ? 'Listening for "Hey Ultron"... say your command or hold mic to talk.'
                : "Hold to talk or tap spacebar. Tap orb anytime while speaking to interrupt."}
          </p>
          <Orb status={n.voice} recording={n.recording} level={n.level} onInterrupt={n.interruptSpeech} />
          {(n.transcript || n.voice === "listening" || n.voice === "processing" || n.voice === "speaking") && (
            <div className="muted small" style={{ textAlign: "center", margin: "4px 0 6px", minHeight: "18px" }}>
              {n.transcript ? <><b>Live STT:</b> &ldquo;{n.transcript}&rdquo;</> : n.voice === "speaking" ? "Live TTS playing..." : "Processing live speech..."}
            </div>
          )}
          <div className="row" style={{ gap: "8px", marginTop: "8px" }}>
            <button title="Talk to ULTRON: click and speak, it stops when you stop. Or hold, speak and release"
              className={`mic ${n.recording ? "live" : ""}`}
              disabled={!connected || (voiceBusy && !n.handsFreeMode)}
              onPointerDown={(e) => {
                try {
                  e.currentTarget.setPointerCapture(e.pointerId);
                } catch {
                  /* ignore */
                }
                if (n.recording) {
                  pressedAt.current = 0;
                  n.stopRecording();
                  return;
                }
                pressedAt.current = Date.now();
                void n.startRecording();
              }}
              onPointerUp={() => {
                if (!pressedAt.current) return;
                // Held: send on release. Clicked: keep listening until the speaker goes quiet.
                if (Date.now() - pressedAt.current > 600) n.stopRecording();
                else n.stopOnSilence();
              }}
              onPointerCancel={n.stopRecording}
              style={{ flex: 1 }}
            >
              <Icon name="mic" size={20} /> {n.recording ? "Listening… release or click to send" : "Click or hold to talk"}
            </button>
            {n.voice === "speaking" && (
              <button type="button" className="ghost danger-btn" onClick={n.interruptSpeech} title="Interrupt speech (Barge-in)">
                <Icon name="stop" size={16} /> Stop Speech
              </button>
            )}
          </div>
          <div className="turns">
            {n.turns.length === 0 && <p className="muted small">Your voice conversation appears here.</p>}
            {[...n.turns].reverse().map((t) => (
              <div key={t.id} className="turn">
                {t.user && <p><b>You</b> {t.user}</p>}
                <p><b className="accent">{BRAND.appName}</b> {t.bot}</p>
                {t.masking_note && (
                  <div className="masking-note" style={{ fontSize: "0.8rem", color: "#f59e0b", margin: "4px 0", display: "flex", alignItems: "center", gap: "4px" }}>
                    <Icon name="shield" size={12} />
                    <span>{t.masking_note}</span>
                  </div>
                )}
              </div>
            ))}
          </div>
        </div>

        <div className="card">
          <div className="row between">
            <h3>Autonomous Task &amp; Command Bar</h3>
            {running && (
              <button title="Stop the running task now" type="button" className="ghost danger-btn" style={{ padding: "4px 10px", fontSize: "0.8rem" }} onClick={() => void n.abortTask()}>
                <Icon name="stop" size={14} /> Abort Task
              </button>
            )}
          </div>
          <p className="muted small">
            Direct deterministic CLI + Win32 Vision GUI automation with grounded Live Web Search.
          </p>
          <form onSubmit={submit} className="row" style={{ gap: "6px" }}>
            <input
              value={query}
              onChange={(e) => {
                // Typing barges in / silences active speech
                if (n.voice === "speaking") n.interruptSpeech();
                setQuery(e.target.value);
              }}
              placeholder="e.g. /search latest AI models or open notepad"
              disabled={!connected || running}
            />
            <button title="Give the typed task to ULTRON" className="primary" disabled={!connected || running || !query.trim()}>
              {running ? "Running..." : "Run"}
            </button>
          </form>

          <div className="row wrap" style={{ gap: "6px", marginTop: "6px" }}>
            <button title="Put /search in the box: search the web for what you type after it" type="button" className="ghost" style={{ fontSize: "0.75rem", padding: "2px 6px" }} onClick={() => handleQuickCommand("/search ")}>
              🔍 /search &lt;query&gt;
            </button>
            <button title="Put /open in the box: open the app you name after it" type="button" className="ghost" style={{ fontSize: "0.75rem", padding: "2px 6px" }} onClick={() => handleQuickCommand("/open ")}>
              🚀 /open &lt;app&gt;
            </button>
            <button title="Put /task in the box: ULTRON plans and does the goal you type after it" type="button" className="ghost" style={{ fontSize: "0.75rem", padding: "2px 6px" }} onClick={() => handleQuickCommand("/task ")}>
              ⚡ /task &lt;goal&gt;
            </button>
            {running && (
              <button title="Stop the running task now" type="button" className="ghost danger-btn" style={{ fontSize: "0.75rem", padding: "2px 6px" }} onClick={() => void n.abortTask()}>
                ⏹ /stop
              </button>
            )}
          </div>

          {n.task.status !== "idle" && (
            <div className="task" style={{ marginTop: "14px" }}>
              <div className="row between">
                <div className="task-goal" style={{ fontWeight: 600 }}>{n.task.goal}</div>
                <div className="row" style={{ gap: "6px" }}>
                  {n.task.mode && (
                    <span className="badge" style={{ fontSize: "0.75rem", textTransform: "uppercase" }}>
                      {n.task.mode}
                    </span>
                  )}
                  <StatusPill
                    label={n.task.status}
                    tone={n.task.status === "done" ? "ok" : n.task.status === "running" || n.task.status === "waiting" ? "warn" : "bad"}
                  />
                  {running && (
                    <button title="Stop the running task now" type="button" className="ghost danger-btn" style={{ padding: "2px 6px", fontSize: "0.75rem" }} onClick={() => void n.abortTask()}>
                      STOP
                    </button>
                  )}
                </div>
              </div>

              {n.task.progress !== null && n.task.status === "running" && (
                <div className="bar" style={{ marginTop: "8px" }}><div style={{ width: `${n.task.progress}%` }} /></div>
              )}

              {n.task.strategyMeta &&
                (n.task.strategyMeta.strategy_used ||
                  n.task.strategyMeta.model_used ||
                  n.task.strategyMeta.step_index !== null) && (
                  <div className="strategy-hud-pill" role="status" aria-live="polite">
                    <div className="row wrap" style={{ gap: "6px" }}>
                      {n.task.strategyMeta.strategy_used && (
                        <span className="strategy-badge">
                          <Icon name="bolt" size={12} /> {n.task.strategyMeta.strategy_used}
                        </span>
                      )}
                      {n.task.strategyMeta.step_index !== null && (
                        <span className="cap-pill">Step #{n.task.strategyMeta.step_index}</span>
                      )}
                      {n.task.strategyMeta.vision_mode === "local" && (
                        <span className="cap-pill cap-local-vision">Local Vision</span>
                      )}
                      {n.task.strategyMeta.model_used && (
                        <span className="cap-pill cap-vision">{n.task.strategyMeta.model_used}</span>
                      )}
                    </div>
                    {n.task.strategyMeta.reasoning && (
                      <p className="muted small" style={{ margin: "4px 0 0" }}>
                        {n.task.strategyMeta.reasoning}
                      </p>
                    )}
                  </div>
                )}

              {n.task.step && n.task.status === "running" && (
                <p className="small" style={{ marginTop: "6px" }}>
                  <b>Action:</b> {n.task.step}
                </p>
              )}

              {n.task.thought && n.task.status === "running" && (
                <p className="muted small" style={{ fontStyle: "italic", margin: "4px 0" }}>
                  <b>Thought:</b> {n.task.thought}
                </p>
              )}

              {n.task.banter && (
                <div className="callout" style={{ margin: "8px 0", padding: "8px 12px", borderRadius: "6px", fontSize: "0.85rem", background: "rgba(59, 130, 246, 0.08)" }}>
                  💬 {n.task.banter}
                </div>
              )}

              {n.live && <LiveViewPanel live={n.live} grounding={n.task.grounding} elements={n.task.elementsSeen} />}

              {n.task.summary && n.task.status !== "running" && (
                <div className={n.task.status === "done" ? "ok" : "bad-text"} style={{ marginTop: "8px" }}>
                  <AnimatedReply text={cleanDisplayText(n.task.summary)} animate={false} asMarkdown />
                </div>
              )}

              {n.task.steps.length > 0 && (
                <ol className="steps" style={{ marginTop: "8px" }}>
                  {n.task.steps.map((s, i) => (
                    <li key={i} className={s.status}>{s.title}</li>
                  ))}
                </ol>
              )}

              {n.task.media.some((m) => m.image || m.thumbnail) && (
                <div className="gallery" style={{ marginTop: "8px" }}>
                  {n.task.media.map((m, i) =>
                    m.image || m.thumbnail ? (
                      <img key={i} src={m.image || m.thumbnail} alt={m.title ?? "result"} onClick={() => void openExternal(m.url || m.image || "")} />
                    ) : null,
                  )}
                </div>
              )}

              {n.task.media.some((m) => m.url && !m.image && !m.thumbnail) && (
                <ul className="links" style={{ marginTop: "8px" }}>
                  {n.task.media
                    .filter((m) => m.url && !m.image && !m.thumbnail)
                    .slice(0, 6)
                    .map((m, i) => (
                      <li key={i}>
                        <a href={m.url} onClick={(e) => { e.preventDefault(); void openExternal(m.url || ""); }}>
                          {m.source ? `[${m.source}] ` : ""}{m.title || m.url}
                        </a>
                      </li>
                    ))}
                </ul>
              )}

              {n.task.status !== "running" && n.task.status !== "waiting" && (
                <div className="col" style={{ gap: "8px", marginTop: "10px" }}>
                  <div className="row wrap" style={{ gap: "8px" }}>
                    <button title="Remove this finished task from the screen" className="ghost" onClick={n.dismissTask}>Clear Task</button>
                    {canSaveTaskAsMacro(n.task.status, n.task.goal, n.task.steps) && !macroFormOpen && (
                      <button title="Save these steps so ULTRON can repeat them later" type="button" className="primary" onClick={handleOpenSaveMacro}>
                        <Icon name="bolt" size={14} /> Save as Macro
                      </button>
                    )}
                  </div>
                  {macroFormOpen && (
                    <form onSubmit={(e) => void handleSaveMacro(e)} className="macro-save-inline row wrap">
                      <input
                        value={macroName}
                        onChange={(e) => setMacroName(e.target.value)}
                        placeholder="Macro name (e.g. Daily Standup Prep)"
                        disabled={macroSaving}
                        style={{ flex: "1 1 200px" }}
                      />
                      <button title="Save the steps under this name" type="submit" className="primary" disabled={macroSaving || !macroName.trim()}>
                        {macroSaving ? "Saving..." : "Confirm Save"}
                      </button>
                      <button title="Close without saving" type="button" className="ghost" onClick={() => setMacroFormOpen(false)} disabled={macroSaving}>
                        Cancel
                      </button>
                    </form>
                  )}
                </div>
              )}
            </div>
          )}
        </div>
      </div>

      <div className="card">
        <div className="row between wrap" style={{ gap: "8px" }}>
          <button title="Show or hide the tasks you saved to repeat"
            type="button"
            className="ghost"
            style={{ padding: "4px 8px", fontWeight: 600 }}
            onClick={() => setMacrosOpen((v) => !v)}
            aria-expanded={macrosOpen}
          >
            {macrosOpen ? "▾" : "▸"} Saved Macros ({macros.length})
          </button>
          <button title="Load the saved tasks again"
            type="button"
            className="ghost"
            onClick={() => void refreshMacros()}
            disabled={macrosLoading}
          >
            <Icon name="refresh" size={14} /> {macrosLoading ? "Loading..." : "Refresh"}
          </button>
        </div>
        {macrosOpen && (
          <div className="macro-drawer-list">
            {macros.length === 0 ? (
              <p className="muted small" style={{ marginTop: "8px" }}>
                No saved macros yet. Complete a multi-step task and click <b>Save as Macro</b> to create a one-click replay.
              </p>
            ) : (
              macros.map((m) => (
                <div key={m.id || m.name} className="macro-row">
                  <div className="macro-row-info">
                    <div className="row wrap" style={{ gap: "6px" }}>
                      <strong>{m.name}</strong>
                      <span className="cap-pill">{m.steps.length} steps</span>
                    </div>
                    <p className="muted small" style={{ margin: "2px 0 0" }}>
                      {m.goal}
                    </p>
                  </div>
                  <div className="row" style={{ gap: "6px" }}>
                    <button
                      type="button"
                      className="primary"
                      style={{ padding: "4px 10px", fontSize: "12px" }}
                      disabled={!connected || running}
                      onClick={() => n.runTask(m.goal)}
                      title={`Replay "${m.name}"`}
                    >
                      <Icon name="play" size={13} /> Replay
                    </button>
                    <button
                      type="button"
                      className="ghost danger-btn"
                      style={{ padding: "4px 8px", fontSize: "12px" }}
                      onClick={() => void handleDeleteMacro(m)}
                      title={`Delete "${m.name}"`}
                    >
                      <Icon name="trash" size={13} />
                    </button>
                  </div>
                </div>
              ))
            )}
          </div>
        )}
      </div>

      {n.workflows.length > 0 && (
        <div className="card">
          <div className="row between">
            <h3>Learned workflows</h3>
            <button title="Load the list again" className="ghost" onClick={n.refreshWorkflows}><Icon name="refresh" /> Refresh</button>
          </div>
          <div className="chips">
            {n.workflows.map((w) => (
              <button key={w.id} className="chip" disabled={!connected || running} title={w.description} onClick={() => n.runTask(w.intent_trigger)}>
                <Icon name="play" size={14} /> {w.intent_trigger}
              </button>
            ))}
          </div>
        </div>
      )}

      <div className="card">
        <div className="row between">
          <h3>Activity</h3>
          <button title="Clear this log from the screen" className="ghost" onClick={n.clearLog}>Clear</button>
        </div>
        <ul className="log">
          {n.log.length === 0 && <li className="muted">No activity yet.</li>}
          {[...n.log].reverse().map((l) => (
            <li key={l.id} className={l.kind}><time>{l.at.toLocaleTimeString()}</time> {l.text}</li>
          ))}
        </ul>
      </div>
    </section>
  );
}
