import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ChangeEvent, type FormEvent, type KeyboardEvent } from "react";
import { compareChatMessages, useChat, type ChatMessage } from "../hooks/useChat";
import { RichText } from "../components/RichText";
import { AnimatedReply } from "../components/AnimatedReply";
import { NeuralCoreCanvas } from "../components/NeuralCoreCanvas";
import { StatusPill } from "../components/StatusPill";
import { Icon } from "../components/Icon";
import { useToast } from "../components/Toast";
import { cleanDisplayText } from "../lib/text";
import { transcribeAudio } from "../api/chat";
import { errorMessage } from "../api/client";
import { captureFrame } from "../desktop/executor";
import { runScanLight } from "../desktop/uiScan";
import { isTauri, openExternal } from "../lib/tauri";
import { useNexus, type TaskState } from "../hooks/NexusProvider";
import { classifyUltronInput, SMART_PROMPTS } from "../lib/smartRouter";
import { isLocalSttSupported, startLocalRecognition } from "../lib/localStt";
import { session } from "../lib/session";

interface Attachment {
  base64: string;
  preview: string;
}

function fileToAttachment(file: File): Promise<Attachment> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("Could not read the image"));
    reader.onload = () => {
      const url = String(reader.result);
      resolve({ base64: url.slice(url.indexOf(",") + 1), preview: url });
    };
    reader.readAsDataURL(file);
  });
}

function formatChatDayLabel(date: Date): string {
  const now = new Date();
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const target = new Date(date.getFullYear(), date.getMonth(), date.getDate());
  const diffDays = Math.round((today.getTime() - target.getTime()) / (1000 * 60 * 60 * 24));

  if (diffDays === 0) return "Today";
  if (diffDays === 1) return "Yesterday";
  if (diffDays < 7 && diffDays > 1) {
    return date.toLocaleDateString(undefined, { weekday: "long" });
  }
  if (now.getFullYear() === date.getFullYear()) {
    return date.toLocaleDateString(undefined, { month: "short", day: "numeric", weekday: "short" });
  }
  return date.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}

function formatSessionTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const now = new Date();
  if (d.toDateString() === now.toDateString()) {
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  }
  return d.toLocaleDateString([], { month: "short", day: "numeric" });
}

function Bubble({ m, onSend, onPreviewImage }: { m: ChatMessage; onSend?: (text: string) => void; onPreviewImage?: (src: string) => void }) {
  const toast = useToast();
  const images = m.media?.images?.filter((i) => i.image) ?? [];
  const videos = m.media?.videos?.filter((v) => v.url) ?? [];
  const links = m.media?.links?.filter((l) => l.url) ?? [];
  const card = m.media?.confirm_card;
  const cleanText = cleanDisplayText(m.text || "");

  return (
    <div className={`msg ${m.role}`}>
      <div className="avatar">{m.role === "user" ? "You" : "U"}</div>
      <div className={`bubble ${m.role} ${m.error ? "error" : ""}`}>
        {m.image && (
          <img
            className="attached"
            src={m.image}
            alt="attachment"
            onClick={() => onPreviewImage?.(m.image!)}
            style={{ cursor: "zoom-in" }}
            title="Click to enlarge"
          />
        )}
        {m.role === "assistant" && !m.error ? (
          <AnimatedReply text={cleanText} animate={Date.now() - m.at.getTime() < 12000} asMarkdown />
        ) : (
          <RichText text={cleanText} />
        )}
        {card && (
          <div className="confirm-card" style={{ marginTop: "10px", padding: "10px", background: "rgba(255,255,255,0.06)", borderRadius: "8px", border: "1px solid rgba(255,255,255,0.15)" }}>
            <div style={{ fontWeight: 600, marginBottom: "6px" }}>
              {card.type === "forget" ? "Confirm Deletion" : "Confirm Memory Entry"}
            </div>
            <div style={{ fontSize: "0.85rem", marginBottom: "8px", color: "var(--text-muted, #ccc)" }}>
              <span>Target: <strong>{card.name}</strong></span>
              {card.display_date && <span> | Date: <strong>{card.display_date}</strong></span>}
            </div>
            <div className="confirm-actions" style={{ display: "flex", gap: "8px" }}>
              <button title="Answer yes to ULTRON's question"
                type="button"
                className="btn-confirm-yes primary"
                style={{ padding: "4px 12px", fontSize: "0.85rem" }}
                onClick={() => onSend?.("haan")}
              >
                Yes / Haan
              </button>
              <button title="Answer no to ULTRON's question"
                type="button"
                className="btn-confirm-no ghost"
                style={{ padding: "4px 12px", fontSize: "0.85rem" }}
                onClick={() => onSend?.("nahi")}
              >
                No / Nahi
              </button>
            </div>
          </div>
        )}
        {m.masking_note && (
          <div className="masking-note" style={{ fontSize: "0.8rem", color: "#f59e0b", margin: "4px 0", display: "flex", alignItems: "center", gap: "4px" }}>
            <Icon name="shield" size={12} />
            <span>{m.masking_note}</span>
          </div>
        )}
        {images.length > 0 && (
          <div className="gallery">
            {images.slice(0, 6).map((img, i) => (
              <img key={i} src={img.image} alt={img.title ?? "result"} loading="lazy" onClick={() => void openExternal(img.url || img.image || "")} />
            ))}
          </div>
        )}
        {videos.length > 0 && (
          <ul className="links">
            {videos.slice(0, 4).map((v, i) => (
              <li key={i}>
                <a href={v.url} onClick={(e) => { e.preventDefault(); void openExternal(v.url ?? ""); }}>
                  {v.title || v.url}
                </a>
              </li>
            ))}
          </ul>
        )}
        {links.length > 0 && (
          <ul className="links" style={{ marginTop: "8px" }}>
            {links.slice(0, 6).map((l, i) => (
              <li key={i}>
                <a href={l.url} onClick={(e) => { e.preventDefault(); void openExternal(l.url ?? ""); }}>
                  {l.source ? `[${l.source}] ` : ""}{l.title || l.url}
                </a>
              </li>
            ))}
          </ul>
        )}
        <div className="bubble-foot">
          <time>{m.at.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</time>
          <button
            className="mini"
            title="Copy"
            onClick={() => void navigator.clipboard.writeText(m.text).then(() => toast.push("ok", "Copied"))}
          >
            <Icon name="copy" size={14} />
          </button>
        </div>
      </div>
    </div>
  );
}

/** Claude-style Chat Interface: isolated multi-session left sidebar with full-chat topic headings, RAG/Web chat, and smart task routing. */
/** The step or thought ULTRON is on right now, cut short to one line (empty when no task runs). */
function liveThought(task: TaskState): string {
  if (task.status !== "running") return "";
  const last = task.thinking?.[task.thinking.length - 1];
  const text = (last?.text || task.step || "").replace(/\s+/g, " ").trim();
  if (!text) return "";
  const what = last?.action ? `${last.action}: ` : "";
  const line = what + text;
  return line.length > 140 ? `${line.slice(0, 137)}...` : line;
}

export function Chat() {
  const chat = useChat();
  const nexus = useNexus();
  const toast = useToast();
  const [text, setText] = useState("");
  const [attachment, setAttachment] = useState<Attachment | null>(null);
  const [lightboxSrc, setLightboxSrc] = useState<string | null>(null);
  const [showScrollBtn, setShowScrollBtn] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [sessionFilter, setSessionFilter] = useState("");
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameDraft, setRenameDraft] = useState("");
  const [dictating, setDictating] = useState(false);
  const [transcribing, setTranscribing] = useState(false);

  const endRef = useRef<HTMLDivElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const prevHeight = useRef(0);
  const loadedOnce = useRef(false);
  const recRef = useRef<MediaRecorder | null>(null);
  const localSttStopRef = useRef<(() => void) | null>(null);
  const pendingChatTaskRef = useRef<{ sessionId: string; msgId: string; minSeq: number } | null>(null);

  useEffect(() => {
    const tracked = pendingChatTaskRef.current;
    if (!tracked) return;
    if (nexus.task.taskRunSeq < tracked.minSeq) return;

    if (nexus.task.status === "running") {
      const stepNote = nexus.task.step ? `*${nexus.task.step}*` : "*Running task...*";
      chat.updateMessage(tracked.sessionId, tracked.msgId, { text: stepNote });
      return;
    }

    if (nexus.task.status === "waiting") {
      chat.updateMessage(tracked.sessionId, tracked.msgId, {
        text: "Waiting for your approval/input in **Voice & Tasks**.",
      });
      return;
    }

    if (nexus.task.status === "done" || nexus.task.status === "failed" || nexus.task.status === "stopped" || nexus.task.status === "cancelled") {
      const images = nexus.task.media.filter((m) => Boolean(m.image));
      const videos = nexus.task.media.filter((m) => m.type === "video" && Boolean(m.url));
      const links = nexus.task.media.filter((m) => m.type === "link" && Boolean(m.url));
      const fallbackText =
        nexus.task.status === "done"
          ? "Completed."
          : nexus.task.status === "failed"
            ? "Task failed."
            : "Task stopped.";
      chat.updateMessage(tracked.sessionId, tracked.msgId, {
        text: nexus.task.summary || fallbackText,
        error: nexus.task.status === "failed",
        media:
          images.length || videos.length || links.length
            ? { images, videos, links }
            : undefined,
      });
      pendingChatTaskRef.current = null;
    }
  }, [
    chat.updateMessage,
    nexus.task.media,
    nexus.task.status,
    nexus.task.step,
    nexus.task.summary,
    nexus.task.taskRunSeq,
  ]);

  const { loadHistory, hasMore } = chat;
  useEffect(() => {
    if (loadedOnce.current || !hasMore) return;
    loadedOnce.current = true;
    void loadHistory();
  }, [hasMore, loadHistory]);

  useLayoutEffect(() => {
    const el = listRef.current;
    if (!el) return;
    if (prevHeight.current && el.scrollHeight > prevHeight.current && el.scrollTop < 40) {
      el.scrollTop = el.scrollHeight - prevHeight.current;
    } else {
      endRef.current?.scrollIntoView({ block: "end" });
    }
    prevHeight.current = el.scrollHeight;
  }, [chat.messages, chat.progress, chat.activeSessionId]);

  const dispatchMessage = (raw: string, img?: Attachment | null) => {
    const trimmed = raw.trim();
    if (!trimmed && !img) return false;
    if (!img) {
      const intent = classifyUltronInput(trimmed);
      if (intent.kind === "stop") {
        nexus.abortTask();
        chat.pushNotice("user", trimmed);
        chat.pushNotice("assistant", "Emergency stop sent to active task.");
        return true;
      }
      if (intent.kind === "command") {
        const expectedSeq = nexus.task.taskRunSeq + 1;
        const sid = chat.activeSessionId;
        const ok = nexus.dispatchTextCommand(intent.command);
        chat.pushNotice("user", trimmed);
        if (ok) {
          const isSearchCmd = /^\/search\s+/i.test(intent.command);
          const msgId = chat.pushNotice(
            "assistant",
            isSearchCmd ? `Searching live web for **${intent.command.slice(8).trim()}**...` : `Running \`${intent.command}\`...`,
          );
          pendingChatTaskRef.current = { sessionId: sid, msgId, minSeq: expectedSeq };
        } else {
          chat.pushNotice("assistant", "Core WebSocket is offline — reconnect first.", true);
        }
        return true;
      }
      if (intent.kind === "task") {
        const expectedSeq = nexus.task.taskRunSeq + 1;
        const sid = chat.activeSessionId;
        const ok = nexus.runTask(intent.goal);
        chat.pushNotice("user", trimmed);
        if (ok) {
          const msgId = chat.pushNotice("assistant", `Starting task: **${intent.goal}**...`);
          pendingChatTaskRef.current = { sessionId: sid, msgId, minSeq: expectedSeq };
        } else {
          chat.pushNotice("assistant", "Could not start task — Core is offline or busy.", true);
        }
        return true;
      }
    }
    // ULTRON asked how to go on with a task: this message is the answer, not a new question.
    if (!img && nexus.answerOpenQuestion(trimmed)) {
      chat.pushNotice("user", trimmed);
      chat.pushNotice("assistant", "Aapki baat chalu kaam mein jod di. Wahin se aage badh raha hoon.");
      return true;
    }
    return chat.send(raw, img ?? undefined);
  };

  const submit = (e?: FormEvent) => {
    e?.preventDefault();
    if (dispatchMessage(text, attachment)) {
      setText("");
      setAttachment(null);
    }
  };

  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      submit();
    }
  };

  const onFile = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    if (!file.type.startsWith("image/")) {
      toast.push("error", "Please pick an image file");
      return;
    }
    setAttachment(await fileToAttachment(file));
  };

  const shoot = async () => {
    try {
      const f = await captureFrame(false);
      if (f.blocked || !f.image_base64) {
        toast.push(
          "error",
          f.blocked === "sensitive_window"
            ? "Screenshot blocked: A sensitive window is in the foreground"
            : "Screenshot blocked: Could not securely determine foreground window",
        );
        return;
      }
      setAttachment({ base64: f.image_base64, preview: `data:image/jpeg;base64,${f.image_base64}` });
    } catch (e) {
      toast.push("error", e instanceof Error ? e.message : "Screenshot failed");
    }
  };

  const dictate = async () => {
    if (dictating) {
      recRef.current?.stop();
      localSttStopRef.current?.();
      localSttStopRef.current = null;
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mime = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus"].find((m) => MediaRecorder.isTypeSupported(m));
      const rec = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
      const parts: Blob[] = [];
      rec.ondataavailable = (ev) => ev.data.size && parts.push(ev.data);
      rec.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        setDictating(false);
        setTranscribing(true);
        try {
          const said = await transcribeAudio(new Blob(parts, { type: rec.mimeType }), session.userId);
          if (said) setText((prev) => (prev ? `${prev} ${said}` : said));
          else toast.push("info", "No speech detected");
        } catch (err) {
          if (isLocalSttSupported()) {
            toast.push("info", "Backend STT unavailable, using browser speech fallback...");
            const stop = startLocalRecognition({
              onFinal: (said) => setText((prev) => (prev ? `${prev} ${said}` : said)),
              onError: () => toast.push("error", errorMessage(err, "Transcription failed")),
            });
            localSttStopRef.current = stop;
          } else {
            toast.push("error", errorMessage(err, "Transcription failed"));
          }
        } finally {
          setTranscribing(false);
        }
      };
      recRef.current = rec;
      rec.start();
      setDictating(true);
    } catch (err) {
      toast.push("error", `Microphone unavailable: ${err instanceof Error ? err.message : String(err)}`);
    }
  };

  const tone = chat.state === "open" ? "ok" : chat.state === "connecting" ? "warn" : "bad";
  const canSend = chat.state === "open" && !chat.busy && (text.trim().length > 0 || attachment !== null);
  const liveIntent = text.trim() && !attachment ? classifyUltronInput(text) : null;

  useEffect(() => {
    if (!isTauri() || !liveIntent) return;
    if (liveIntent.kind === "task" || liveIntent.kind === "command") {
      void runScanLight().catch(() => {});
    }
  }, [liveIntent?.kind]);

  const sortedMessages = useMemo(
    () => [...chat.messages].sort(compareChatMessages),
    [chat.messages],
  );

  const dayGroups = useMemo(() => {
    const groups: { dayKey: string; dayLabel: string; msgs: ChatMessage[] }[] = [];
    let currentGroup: { dayKey: string; dayLabel: string; msgs: ChatMessage[] } | null = null;
    for (const m of sortedMessages) {
      const d = m.at;
      const dayKey = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
      if (!currentGroup || currentGroup.dayKey !== dayKey) {
        currentGroup = { dayKey, dayLabel: formatChatDayLabel(d), msgs: [] };
        groups.push(currentGroup);
      }
      currentGroup.msgs.push(m);
    }
    return groups;
  }, [sortedMessages]);

  const filteredSessions = useMemo(() => {
    const q = sessionFilter.trim().toLowerCase();
    if (!q) return chat.sessions;
    return chat.sessions.filter(
      (s) =>
        s.title.toLowerCase().includes(q) ||
        s.messages.some((m) => m.text.toLowerCase().includes(q)),
    );
  }, [chat.sessions, sessionFilter]);

  const activeSession = chat.sessions.find((s) => s.id === chat.activeSessionId);

  return (
    <section className="page chat chat-shell">
      {sidebarOpen && (
        <aside className="chat-sidebar" aria-label="Chat sessions">
          <div className="chat-sidebar-head">
            <button title="Start a new, empty chat" type="button" className="primary chat-new-btn" onClick={chat.newConversation}>
              + New chat
            </button>
            <button
              type="button"
              className="ghost mini"
              title="Collapse chat sidebar"
              onClick={() => setSidebarOpen(false)}
            >
              ‹
            </button>
          </div>
          <input
            type="search"
            className="chat-search"
            value={sessionFilter}
            onChange={(e) => setSessionFilter(e.target.value)}
            placeholder="Search chats..."
            aria-label="Search chat sessions"
          />
          <div className="chat-session-list">
            {filteredSessions.map((th) => {
              const isActive = th.id === chat.activeSessionId;
              const isRenaming = renamingId === th.id;
              return (
                <div
                  key={th.id}
                  className={`chat-session-item${isActive ? " active" : ""}`}
                  onClick={() => {
                    if (!isRenaming) chat.selectSession(th.id);
                  }}
                >
                  {isRenaming ? (
                    <form
                      onSubmit={(e) => {
                        e.preventDefault();
                        chat.renameSession(th.id, renameDraft);
                        setRenamingId(null);
                      }}
                      style={{ display: "flex", gap: 4, width: "100%" }}
                    >
                      <input
                        autoFocus
                        value={renameDraft}
                        onChange={(e) => setRenameDraft(e.target.value)}
                        onBlur={() => {
                          chat.renameSession(th.id, renameDraft);
                          setRenamingId(null);
                        }}
                        style={{ width: "100%", padding: "2px 6px", fontSize: "12px" }}
                      />
                    </form>
                  ) : (
                    <>
                      <div className="chat-session-body">
                        <div className="chat-session-title" title={cleanDisplayText(th.title)}>{cleanDisplayText(th.title)}</div>
                        <div className="chat-session-meta">
                          {th.messages.length} {th.messages.length === 1 ? "msg" : "msgs"} · {formatSessionTime(th.updatedAt)}
                        </div>
                      </div>
                      <div className="chat-session-actions" onClick={(e) => e.stopPropagation()}>
                        <button
                          type="button"
                          className="mini ghost"
                          title="Rename session"
                          onClick={() => {
                            setRenamingId(th.id);
                            setRenameDraft(th.title);
                          }}
                        >
                          ✎
                        </button>
                        <button
                          type="button"
                          className="mini ghost"
                          title="Delete session"
                          onClick={() => chat.deleteSession(th.id)}
                        >
                          <Icon name="x" size={12} />
                        </button>
                      </div>
                    </>
                  )}
                </div>
              );
            })}
            {filteredSessions.length === 0 && (
              <p className="muted small" style={{ padding: "8px 6px" }}>No matching conversations.</p>
            )}
          </div>
        </aside>
      )}

      <div className="chat-main">
        <header className="page-head">
          <div className="row" style={{ gap: 10 }}>
            {!sidebarOpen && (
              <button
                type="button"
                className="ghost mini"
                title="Show chat sessions"
                onClick={() => setSidebarOpen(true)}
              >
                ☰ Chats ({chat.sessions.length})
              </button>
            )}
            <div>
              <h2>Chat</h2>
              {activeSession && activeSession.title !== "New chat" && (
                <div className="muted small" style={{ marginTop: 2 }}>{activeSession.title}</div>
              )}
            </div>
          </div>
          <div className="row">
            <StatusPill label={chat.state === "open" ? "Connected" : chat.state} tone={tone} title={chat.closeReason} />
            <button title="Start a new, empty chat" type="button" className="ghost" onClick={chat.newConversation}>New chat</button>
          </div>
        </header>

        {chat.state === "closed" && (
          <div className="alert">
            {chat.closeReason || "Disconnected from the server."}{" "}
            <button title="Connect to the ULTRON backend again" className="link" onClick={chat.reconnect}>Reconnect</button>
          </div>
        )}

        <div
          className="messages"
          ref={listRef}
          onScroll={() => {
            const el = listRef.current;
            if (!el) return;
            const distFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
            setShowScrollBtn(distFromBottom > 120);
          }}
        >
          {chat.hasMore && chat.messages.length > 0 && (
            <button title="Load older messages of this chat from the database" className="ghost center" onClick={() => void chat.loadHistory(true)} disabled={chat.loadingHistory}>
              {chat.loadingHistory ? "Loading..." : "Load older SQL history"}
            </button>
          )}
          {chat.loadingHistory && chat.messages.length === 0 && (
            <div className="empty">
              <NeuralCoreCanvas state="thinking" size={96} />
              <h3 style={{ marginTop: 12 }}>Connecting to Neural Memory...</h3>
              <p className="muted">Retrieving chronological conversation history from SQL Server.</p>
            </div>
          )}
          {chat.messages.length === 0 && !chat.loadingHistory && (
            <div className="empty">
              <NeuralCoreCanvas state={chat.busy ? "thinking" : "idle"} size={112} />
              <h3 style={{ marginTop: 12 }}>ULTRON Neural Core Ready</h3>
              <p className="muted" style={{ marginBottom: 14 }}>
                Start an isolated chat thread here, ask about your PDFs in My Files, or run <code>/task</code>, <code>/open</code>, or <code>/search</code>.
              </p>
              <div className="row wrap center-row" style={{ gap: 8, maxWidth: 580, margin: "0 auto", justifyContent: "center" }}>
                {SMART_PROMPTS.map((sp) => (
                  <button title="Send this example to ULTRON"
                    key={sp.label}
                    type="button"
                    className="chip"
                    onClick={() => void dispatchMessage(sp.prompt)}
                  >
                    <Icon name="bolt" size={13} /> {sp.label}
                  </button>
                ))}
              </div>
            </div>
          )}
          {dayGroups.map((group) => (
            <div key={group.dayKey} className="chat-day-group" style={{ display: "contents" }}>
              <div className="chat-date-separator">
                <span>{group.dayLabel}</span>
              </div>
              {group.msgs.map((m) => (
                <Bubble key={m.id} m={m} onSend={(val) => chat.send(val)} onPreviewImage={(src) => setLightboxSrc(src)} />
              ))}
            </div>
          ))}
          {(chat.busy || nexus.task.status === "running") && (
            <div className="msg assistant">
              <div className="avatar">U</div>
              <div className="bubble assistant pending">
                <span className="dots"><i /><i /><i /></span>
                {/* Only the current step or thought, replaced by the next; the final answer is the only line that stays. */}
                {liveThought(nexus.task) || chat.progress}
              </div>
            </div>
          )}
          <div ref={endRef} />
        </div>

        {showScrollBtn && (
          <button
            type="button"
            className="ghost mini"
            onClick={() => endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" })}
            title="Jump to latest"
            style={{ alignSelf: "center", marginBottom: 6 }}
          >
            ↓ Latest
          </button>
        )}

        {lightboxSrc && (
          <div
            role="dialog"
            aria-modal="true"
            onClick={() => setLightboxSrc(null)}
            style={{
              position: "fixed",
              inset: 0,
              zIndex: 9999,
              background: "rgba(5, 8, 16, 0.88)",
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              padding: 24,
              cursor: "zoom-out",
            }}
          >
            <img
              src={lightboxSrc}
              alt="Enlarged attachment"
              style={{ maxWidth: "92vw", maxHeight: "90vh", borderRadius: 10, boxShadow: "0 12px 40px rgba(0,0,0,0.6)" }}
            />
          </div>
        )}

        {attachment && (
          <div className="attach-preview">
            <img src={attachment.preview} alt="attachment preview" />
            <button className="mini" onClick={() => setAttachment(null)} title="Remove"><Icon name="x" size={14} /></button>
          </div>
        )}

        <form className="composer" onSubmit={submit}>
          <input ref={fileRef} type="file" accept="image/*" hidden onChange={(e) => void onFile(e)} />
          <button type="button" className="ghost round" title="Attach image" onClick={() => fileRef.current?.click()}>
            <Icon name="clip" />
          </button>
          {isTauri() && (
            <button type="button" className="ghost round" title="Attach a screenshot" onClick={() => void shoot()}>
              <Icon name="camera" />
            </button>
          )}
          <button
            type="button"
            className={`ghost round ${dictating ? "live" : ""}`}
            title={dictating ? "Stop dictation" : "Dictate"}
            onClick={() => void dictate()}
            disabled={transcribing}
          >
            <Icon name={dictating ? "stop" : "mic"} />
          </button>
          <textarea
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={onKey}
            placeholder={transcribing ? "Transcribing..." : chat.state === "open" ? "Message ULTRON (Enter to send, Shift+Enter for a new line)" : "Waiting for connection..."}
            rows={1}
            maxLength={4000}
          />
          {liveIntent && liveIntent.kind !== "chat" && (
            <span
              className="pill info"
              title="Detected local execution intent"
              style={{ fontSize: "0.72rem", padding: "3px 8px", whiteSpace: "nowrap" }}
            >
              {liveIntent.kind === "stop" ? "STOP" : liveIntent.kind === "command" ? "CMD" : "TASK"}
            </span>
          )}
          <button type="submit" className="primary round-send" disabled={!canSend} title="Send" onClick={(e) => { e.preventDefault(); submit(); }}>
            <Icon name="send" />
          </button>
        </form>
      </div>
    </section>
  );
}
