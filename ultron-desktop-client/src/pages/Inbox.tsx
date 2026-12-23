import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  analyzeNotificationDeep,
  approveAndSendDraft,
  dismissDraft,
  fetchInbox,
  markDraftSent,
  updateDraftReply,
  type NotificationDeepAnalysis,
  type ReplyDraftItem,
  type SystemNotificationItem,
} from "../api/inbox";
import { Modal } from "../components/Modal";
import { useToast } from "../components/Toast";
import { useNexus } from "../hooks/NexusProvider";

/** Inbox & Smart Reply Drafts: always-on system monitor + one-click send on user order. */
export function Inbox() {
  const toast = useToast();
  const nav = useNavigate();
  const nexus = useNexus();
  const [notifications, setNotifications] = useState<SystemNotificationItem[]>([]);
  const [drafts, setDrafts] = useState<ReplyDraftItem[]>([]);
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(true);
  const [analysis, setAnalysis] = useState<NotificationDeepAnalysis | null>(null);
  const [analysisReply, setAnalysisReply] = useState("");
  const [analyzingId, setAnalyzingId] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const data = await fetchInbox();
      setNotifications(data.notifications ?? []);
      setDrafts(data.drafts ?? []);
    } catch {
      toast.push("error", "Failed to load inbox");
    } finally {
      setLoading(false);
    }
  }, [toast]);

  useEffect(() => {
    void load();
    const id = window.setInterval(() => void load(), 5000);
    return () => window.clearInterval(id);
  }, [load]);

  const handleSendDraft = async (d: ReplyDraftItem) => {
    const replyText = (edits[d.id] ?? d.draft_reply).trim();
    if (!replyText) return;
    try {
      if (replyText !== d.draft_reply) {
        await updateDraftReply(d.id, replyText);
      }
      const ok = nexus.runTask(
        `Open ${d.app}, find chat or message from "${d.sender}", type and send this reply: ${replyText}`,
      );
      if (ok) {
        await markDraftSent(d.id);
        toast.push("ok", `Sending reply in ${d.app} on your order`);
        void load();
        nav("/console");
      } else {
        toast.push("error", "Core WebSocket is offline — reconnect first");
      }
    } catch {
      toast.push("error", "Could not dispatch draft reply");
    }
  };

  const handleDismiss = async (id: string) => {
    try {
      await dismissDraft(id);
      void load();
    } catch {
      toast.push("error", "Failed to dismiss draft");
    }
  };

  const handleDeepAnalyze = async (payload: {
    notification_id?: string | number;
    app?: string;
    title?: string;
    body?: string;
  }) => {
    const key = String(payload.notification_id ?? payload.title ?? "item");
    setAnalyzingId(key);
    try {
      const res = await analyzeNotificationDeep(payload);
      setAnalysis(res);
      setAnalysisReply(res.recommended_reply || "");
      void load();
    } catch {
      toast.push("error", "Could not analyze notification");
    } finally {
      setAnalyzingId(null);
    }
  };

  const handleApproveAnalysisSend = async () => {
    if (!analysis?.draft?.id || !analysisReply.trim()) return;
    try {
      const approved = await approveAndSendDraft(analysis.draft.id, analysisReply.trim());
      const ok = nexus.runTask(approved.recommended_task);
      setAnalysis(null);
      if (ok) {
        toast.push("ok", `Approved! Sending reply in ${analysis.app}`);
        void load();
        nav("/console");
      } else {
        toast.push("error", "Core WebSocket is offline — reconnect first");
      }
    } catch {
      toast.push("error", "Could not approve and send reply");
    }
  };

  const pendingDrafts = drafts.filter((d) => d.status === "pending");

  return (
    <section className="page">
      <header className="page-head">
        <h2>Inbox &amp; Smart Drafts</h2>
        <button title="Load notifications and drafts again" type="button" className="ghost" onClick={() => void load()}>
          Refresh
        </button>
      </header>

      <div className="card">
        <h3>Suggested Reply Drafts ({pendingDrafts.length})</h3>
        <p className="muted small">
          Important messages par auto-drafts bante hain — sirf aapke order par send honge.
        </p>
        {loading && <p className="muted small">Loading...</p>}
        {!loading && pendingDrafts.length === 0 && (
          <p className="muted small">Abhi koi pending reply draft nahi hai.</p>
        )}
        <div style={{ display: "flex", flexDirection: "column", gap: "12px", marginTop: "8px" }}>
          {pendingDrafts.map((d) => (
            <div
              key={d.id}
              id={`draft-${d.id}`}
              style={{
                padding: "12px",
                borderRadius: "10px",
                background: "rgba(255,255,255,0.04)",
                border: "1px solid var(--line-solid)",
              }}
            >
              <div style={{ fontWeight: 700, fontSize: "0.9rem" }}>
                {d.app} · {d.sender}
              </div>
              {d.message && <p className="muted small" style={{ margin: "4px 0 8px" }}>{d.message}</p>}
              <textarea
                rows={2}
                value={edits[d.id] ?? d.draft_reply}
                onChange={(e) => setEdits((prev) => ({ ...prev, [d.id]: e.target.value }))}
                style={{ width: "100%", marginBottom: "8px" }}
              />
              <div className="row" style={{ gap: "8px" }}>
                <button title="Send this reply to the person now" type="button" className="primary" onClick={() => void handleSendDraft(d)}>
                  Send on My Order
                </button>
                <button title="Remove this draft without sending it" type="button" className="ghost" onClick={() => void handleDismiss(d.id)}>
                  Dismiss
                </button>
              </div>
            </div>
          ))}
        </div>
      </div>

      <div className="card">
        <h3>Monitored System Notifications ({notifications.length})</h3>
        {notifications.length === 0 ? (
          <p className="muted small">Laptop par aane wale notifications yahan background mein record honge.</p>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: "8px", maxHeight: "340px", overflowY: "auto" }}>
            {notifications.map((n) => (
              <div
                key={n.id}
                id={`notif-${n.id}`}
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  gap: "12px",
                  padding: "8px 10px",
                  borderRadius: "8px",
                  border: "1px solid var(--line-solid)",
                }}
              >
                <div style={{ minWidth: 0 }}>
                  <div style={{ fontWeight: 600, fontSize: "0.85rem" }}>{n.app} · {n.title}</div>
                  {n.body && <div className="muted small">{n.body}</div>}
                </div>
                <div className="row" style={{ gap: "8px" }}>
                  <button title="Let the AI read this notification in detail and suggest a reply"
                    type="button"
                    className="ghost"
                    disabled={analyzingId === String(n.id)}
                    onClick={() =>
                      void handleDeepAnalyze({
                        notification_id: n.id,
                        app: n.app,
                        title: n.title,
                        body: n.body,
                      })
                    }
                  >
                    {analyzingId === String(n.id) ? "Analyzing..." : "Deep Analyze"}
                  </button>
                  <button title="Let ULTRON open the app and deal with this notification"
                    type="button"
                    className="ghost"
                    onClick={() => {
                      nexus.runTask(`Open ${n.app} and handle notification: ${n.title}`);
                      nav("/console");
                    }}
                  >
                    Act
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
      <Modal
        open={Boolean(analysis)}
        title={analysis ? `${analysis.app} · ${analysis.title}` : "Notification Analysis"}
        subtitle={
          analysis
            ? `Importance: ${analysis.importance.toUpperCase()} (${analysis.score}/100) — ${analysis.reason}`
            : ""
        }
        onClose={() => setAnalysis(null)}
        maxWidth={580}
        footer={
          analysis && (
            <>
              <button title="Close this analysis" type="button" className="ghost" onClick={() => setAnalysis(null)}>
                Close
              </button>
              <button title="Send the suggested reply now"
                type="button"
                className="primary"
                disabled={!analysisReply.trim()}
                onClick={() => void handleApproveAnalysisSend()}
              >
                Approve &amp; Send Reply
              </button>
            </>
          )
        }
      >
        {analysis && (
          <div className="col" style={{ gap: "12px" }}>
            <div style={{ padding: "10px 12px", borderRadius: 10, background: "var(--bg2)", border: "1px solid var(--line-solid)" }}>
              <strong style={{ fontSize: "0.85rem" }}>Deep Summary</strong>
              <p className="small" style={{ margin: "4px 0 0" }}>{analysis.summary}</p>
            </div>
            <label className="field">
              Recommended Reply (Editable before approval)
              <textarea
                rows={3}
                value={analysisReply}
                onChange={(e) => setAnalysisReply(e.target.value)}
              />
            </label>
          </div>
        )}
      </Modal>
    </section>
  );
}
