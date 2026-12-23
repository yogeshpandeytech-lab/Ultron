import { useCallback, useEffect, useState } from "react";
import { errorMessage } from "../api/client";
import { cancelClaudeRun, getClaudeRuns, getClaudeStatus, type ClaudeRun, type ClaudeStatus } from "../api/ultronSelf";
import { useToast } from "./Toast";

const POLL_MS = 5000;

function since(seconds: number): string {
  const mins = Math.max(0, Math.round((Date.now() / 1000 - seconds) / 60));
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins} min ago`;
  return `${Math.round(mins / 60)} h ago`;
}

/** Coding jobs ULTRON handed to Claude Code (action claude.delegate): what each is doing, and a Stop button.
 *  Admin only, because the backend routes are admin only. */
export function ClaudeRunsCard() {
  const toast = useToast();
  const [status, setStatus] = useState<ClaudeStatus | null>(null);
  const [runs, setRuns] = useState<ClaudeRun[]>([]);
  const [stopping, setStopping] = useState<string | null>(null);

  const load = useCallback(() => {
    void getClaudeRuns().then(setRuns).catch(() => {});
  }, []);

  useEffect(() => {
    void getClaudeStatus().then(setStatus).catch(() => setStatus(null));
    load();
    // Poll only while something is running; finished runs do not change.
    const timer = window.setInterval(() => {
      setRuns((current) => {
        if (current.some((r) => r.status === "running")) load();
        return current;
      });
    }, POLL_MS);
    return () => window.clearInterval(timer);
  }, [load]);

  return (
    <div className="card" data-testid="claude-runs">
      <div className="row between" style={{ marginBottom: 8 }}>
        <div>
          <h3 style={{ margin: 0 }}>Work Handed to Claude Code</h3>
          <p className="muted small" style={{ margin: "4px 0 0" }}>
            {status === null
              ? "Checking Claude Code..."
              : status.cli_installed
                ? `Claude Code is ready. It may edit only: ${status.allowed_folders.join(", ") || "no folder yet"}.`
                : "Claude Code is not installed on this PC, so ULTRON cannot hand coding work to it."}
          </p>
        </div>
        <button type="button" className="ghost" title="Load the list again" onClick={load}>
          Refresh
        </button>
      </div>

      {runs.length === 0 ? (
        <p className="muted small">No work handed to Claude Code yet.</p>
      ) : (
        <div className="stack" style={{ gap: 8 }}>
          {runs.slice(0, 8).map((run) => (
            <div
              key={run.id}
              style={{ padding: "8px 10px", borderRadius: 8, border: "1px solid var(--border)", background: "rgba(255,255,255,0.02)" }}
            >
              <div className="row between" style={{ gap: 12 }}>
                <strong style={{ fontSize: "0.85rem" }}>{run.task}</strong>
                {run.status === "running" ? (
                  <button
                    type="button"
                    className="ghost danger-btn"
                    style={{ fontSize: "0.75rem", padding: "3px 8px" }}
                    disabled={stopping === run.id}
                    title="Stop this Claude Code job"
                    onClick={() => {
                      setStopping(run.id);
                      void cancelClaudeRun(run.id)
                        .then(() => {
                          toast.push("info", "Claude Code job stopped");
                          load();
                        })
                        .catch((err) => toast.push("error", errorMessage(err)))
                        .finally(() => setStopping(null));
                    }}
                  >
                    Stop
                  </button>
                ) : null}
              </div>
              <div className="muted small">
                {run.status} · started {since(run.started_at)}
                {run.files_changed.length > 0 ? ` · ${run.files_changed.length} file(s) changed` : ""}
              </div>
              {run.status === "running" && run.events.length > 0 ? (
                <div className="muted small">Now: {run.events[run.events.length - 1]}</div>
              ) : null}
              {run.error ? <div className="small" style={{ color: "var(--danger, #f87171)" }}>{run.error}</div> : null}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
