import {
  createContext,
  createElement,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { CONFIG } from "../config";
import { getFreshAccessToken } from "../api/client";
import { fetchHistory } from "../api/chat";
import { session } from "../lib/session";
import { createUUID } from "../lib/id.ts";
import { cleanDisplayText } from "../lib/text";
import { resetExecutionAbort } from "../desktop/executor.ts";
import {
  type ChatMessage,
  type ChatMedia,
  type MediaImage,
  type MediaVideo,
  type MediaLink,
  type ConfirmCardData,
  type ChatSessionRecord,
  analyzeChatHeading,
  compareChatMessages,
  deserializeChatMessages,
  mapRoleFromHistory,
  serializeChatMessages,
} from "../lib/chatUtils";

export type {
  ChatMessage,
  ChatMedia,
  MediaImage,
  MediaVideo,
  MediaLink,
  ConfirmCardData,
  ChatSessionRecord,
};
export { analyzeChatHeading, compareChatMessages, mapRoleFromHistory };

export type SocketState = "connecting" | "open" | "closed";

interface ServerEvent {
  type: "status" | "result" | "error";
  step?: string;
  message?: string;
  error_code?: string;
  data?: { answer?: string | null; media?: ChatMedia | null; masking_note?: string | null } | null;
}

export interface ChatContextValue {
  messages: ChatMessage[];
  sessions: ChatSessionRecord[];
  activeSessionId: string;
  state: SocketState;
  busy: boolean;
  progress: string;
  closeReason: string;
  hasMore: boolean;
  loadingHistory: boolean;
  send: (text: string, image?: { base64: string; preview: string }) => boolean;
  pushNotice: (role: ChatMessage["role"], text: string, error?: boolean, media?: ChatMedia) => string;
  updateMessage: (
    sessionId: string,
    msgId: string,
    patch: Partial<Pick<ChatMessage, "text" | "media" | "error" | "masking_note">>,
  ) => void;
  reconnect: () => void;
  newConversation: () => void;
  selectSession: (sessionId: string) => void;
  renameSession: (sessionId: string, title: string) => void;
  deleteSession: (sessionId: string) => void;
  loadHistory: (forceSqlImport?: boolean) => Promise<void>;
}

const CONV_KEY = "nexus_conversation_id";
const SESSIONS_KEY_PREFIX = "ultron_chat_sessions_v2:";
const MAX_RECONNECT = 8;

function sessionsStorageKey(): string {
  const uid = session.userId || "default";
  return `${SESSIONS_KEY_PREFIX}${uid}`;
}

function loadStoredSessions(): ChatSessionRecord[] {
  try {
    const raw = localStorage.getItem(sessionsStorageKey());
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return (parsed as ChatSessionRecord[]).map((s) => ({
      ...s,
      title: cleanDisplayText(String(s.title || "Conversation")).replace(/\s+/g, " ").trim() || "Conversation",
    }));
  } catch {
    return [];
  }
}

function saveStoredSessions(list: ChatSessionRecord[]): void {
  try {
    localStorage.setItem(sessionsStorageKey(), JSON.stringify(list.slice(0, 60)));
  } catch {
    // ignore storage quota failures
  }
}

function createEmptySessionRecord(id?: string): ChatSessionRecord {
  const nowIso = new Date().toISOString();
  return {
    id: id || createUUID(),
    title: "New chat",
    customTitle: false,
    createdAt: nowIso,
    updatedAt: nowIso,
    messages: [],
  };
}

const ChatContext = createContext<ChatContextValue | null>(null);

function useChatController(): ChatContextValue {
  const initialData = useMemo(() => {
    const stored = loadStoredSessions();
    const savedId = localStorage.getItem(CONV_KEY);
    if (stored.length > 0) {
      const target = stored.find((s) => s.id === savedId) ?? stored[0];
      localStorage.setItem(CONV_KEY, target.id);
      return {
        sessions: stored,
        activeId: target.id,
        messages: deserializeChatMessages(target.messages),
        needsInitialSql: false,
      };
    }
    const fresh = createEmptySessionRecord(savedId || undefined);
    localStorage.setItem(CONV_KEY, fresh.id);
    return {
      sessions: [fresh],
      activeId: fresh.id,
      messages: [] as ChatMessage[],
      needsInitialSql: true,
    };
  }, []);

  const [sessions, setSessions] = useState<ChatSessionRecord[]>(initialData.sessions);
  const [activeSessionId, setActiveSessionId] = useState<string>(initialData.activeId);
  const [messages, setMessages] = useState<ChatMessage[]>(initialData.messages);
  const [state, setState] = useState<SocketState>("connecting");
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState("");
  const [closeReason, setCloseReason] = useState("");
  const [historyPage, setHistoryPage] = useState(0);
  const [hasMore, setHasMore] = useState(initialData.needsInitialSql);
  const [loadingHistory, setLoadingHistory] = useState(false);

  // Bumped when the user leaves the current chat, so a history load still under way is thrown away.
  const historyEpoch = useRef(0);
  const activeSessionIdRef = useRef(activeSessionId);
  activeSessionIdRef.current = activeSessionId;

  const wsRef = useRef<WebSocket | null>(null);
  const attempts = useRef(0);
  const timer = useRef<number | null>(null);
  const disposed = useRef(false);
  const connectIdRef = useRef(0);
  const connectRef = useRef<() => Promise<void>>(async () => {});

  const syncSessionMessages = useCallback((targetId: string, nextMsgs: ChatMessage[]) => {
    const nowIso = new Date().toISOString();
    const serialized = serializeChatMessages(nextMsgs);
    setSessions((prev) => {
      const idx = prev.findIndex((s) => s.id === targetId);
      let updated: ChatSessionRecord[];
      if (idx === -1) {
        const title = analyzeChatHeading(nextMsgs);
        const created: ChatSessionRecord = {
          id: targetId,
          title,
          customTitle: false,
          createdAt: nowIso,
          updatedAt: nowIso,
          messages: serialized,
        };
        updated = [created, ...prev];
      } else {
        const existing = prev[idx];
        const nextTitle = existing.customTitle ? existing.title : analyzeChatHeading(nextMsgs);
        const nextRec: ChatSessionRecord = {
          ...existing,
          title: nextTitle,
          updatedAt: nowIso,
          messages: serialized,
        };
        updated = [nextRec, ...prev.filter((s) => s.id !== targetId)];
      }
      saveStoredSessions(updated);
      return updated;
    });
  }, []);

  const pushToSession = useCallback(
    (targetSessionId: string, m: Omit<ChatMessage, "id" | "at">): string => {
      const id = createUUID();
      const entry: ChatMessage = { ...m, id, at: new Date() };
      if (targetSessionId === activeSessionIdRef.current) {
        setMessages((prev) => {
          const next = [...prev, entry];
          syncSessionMessages(targetSessionId, next);
          return next;
        });
      } else {
        setSessions((prev) => {
          const target = prev.find((s) => s.id === targetSessionId);
          const merged = [...deserializeChatMessages(target?.messages), entry];
          const nextTitle = target?.customTitle ? target.title : analyzeChatHeading(merged);
          const nextRec: ChatSessionRecord = {
            ...(target ?? createEmptySessionRecord(targetSessionId)),
            title: nextTitle,
            updatedAt: new Date().toISOString(),
            messages: serializeChatMessages(merged),
          };
          const updated = [nextRec, ...prev.filter((s) => s.id !== targetSessionId)];
          saveStoredSessions(updated);
          return updated;
        });
      }
      return id;
    },
    [syncSessionMessages],
  );
  const pushToSessionRef = useRef(pushToSession);
  pushToSessionRef.current = pushToSession;
  const inflightSessionRef = useRef<string>(activeSessionId);

  const pushNotice = useCallback(
    (role: ChatMessage["role"], text: string, error = false, media?: ChatMedia): string => {
      return pushToSessionRef.current(activeSessionIdRef.current, { role, text, error, media });
    },
    [],
  );

  const updateMessage = useCallback(
    (
      targetSessionId: string,
      msgId: string,
      patch: Partial<Pick<ChatMessage, "text" | "media" | "error" | "masking_note">>,
    ) => {
      if (!targetSessionId || !msgId) return;
      if (targetSessionId === activeSessionIdRef.current) {
        setMessages((prev) => {
          const next = prev.map((m) => (m.id === msgId ? { ...m, ...patch, at: new Date() } : m));
          syncSessionMessages(targetSessionId, next);
          return next;
        });
      } else {
        setSessions((prev) => {
          const target = prev.find((s) => s.id === targetSessionId);
          if (!target) return prev;
          const updatedMsgs = deserializeChatMessages(target.messages).map((m) =>
            m.id === msgId ? { ...m, ...patch, at: new Date() } : m,
          );
          const nextTitle = target.customTitle ? target.title : analyzeChatHeading(updatedMsgs);
          const nextRec: ChatSessionRecord = {
            ...target,
            title: nextTitle,
            updatedAt: new Date().toISOString(),
            messages: serializeChatMessages(updatedMsgs),
          };
          const updated = [nextRec, ...prev.filter((s) => s.id !== targetSessionId)];
          saveStoredSessions(updated);
          return updated;
        });
      }
    },
    [syncSessionMessages],
  );

  const connect = useCallback(async () => {
    if (disposed.current) return;
    if (
      wsRef.current &&
      (wsRef.current.readyState === WebSocket.OPEN || wsRef.current.readyState === WebSocket.CONNECTING)
    ) {
      return;
    }
    const myId = ++connectIdRef.current;
    setState("connecting");

    const token = await getFreshAccessToken();
    if (!token || disposed.current || myId !== connectIdRef.current) {
      if (myId === connectIdRef.current) setState("closed");
      return;
    }

    if (
      wsRef.current &&
      (wsRef.current.readyState === WebSocket.OPEN || wsRef.current.readyState === WebSocket.CONNECTING)
    ) {
      return;
    }

    const url = `${CONFIG.WS_BASE_URL}${CONFIG.CHAT_WS_PATH}?access_token=${encodeURIComponent(token)}`;
    const ws = new WebSocket(url);
    wsRef.current = ws;

    ws.onopen = () => {
      if (myId !== connectIdRef.current) {
        ws.close();
        return;
      }
      attempts.current = 0;
      setCloseReason("");
      setState("open");
    };

    ws.onmessage = (ev) => {
      let event: ServerEvent;
      try {
        event = JSON.parse(String(ev.data)) as ServerEvent;
      } catch {
        return;
      }
      const targetSid = inflightSessionRef.current || activeSessionIdRef.current;
      if (event.type === "status") {
        setProgress(event.message ?? "");
      } else if (event.type === "result") {
        setBusy(false);
        setProgress("");
        pushToSessionRef.current(targetSid, {
          role: "assistant",
          text: event.data?.answer?.trim() || "I could not find an answer.",
          media: event.data?.media ?? undefined,
          masking_note: event.data?.masking_note ?? undefined,
        });
      } else if (event.type === "error") {
        setBusy(false);
        setProgress("");
        pushToSessionRef.current(targetSid, {
          role: "assistant",
          text: event.message ?? "Request failed.",
          error: true,
        });
      }
    };

    ws.onclose = (ev) => {
      if (wsRef.current === ws) wsRef.current = null;
      if (myId !== connectIdRef.current) return;
      setState("closed");
      setBusy(false);
      setProgress("");
      if (disposed.current) return;
      const reason = ev.reason || "";
      if (ev.code === 1008 && !/expired/i.test(reason)) {
        setCloseReason(reason || "Connection rejected by the server");
        return;
      }
      const delay = attempts.current >= MAX_RECONNECT ? 20000 : Math.min(1000 * 2 ** attempts.current, 15000);
      if (attempts.current >= MAX_RECONNECT) {
        setCloseReason("Server reconnecting...");
      }
      attempts.current += 1;
      timer.current = window.setTimeout(() => void connectRef.current(), delay);
    };
  }, []);

  connectRef.current = connect;

  useEffect(() => {
    disposed.current = false;
    void connectRef.current();
    return () => {
      disposed.current = true;
      if (timer.current) window.clearTimeout(timer.current);
      if (wsRef.current) {
        wsRef.current.onopen = null;
        wsRef.current.onmessage = null;
        wsRef.current.onerror = null;
        wsRef.current.onclose = null;
        wsRef.current.close();
        wsRef.current = null;
      }
    };
  }, []);

  const send = useCallback(
    (text: string, image?: { base64: string; preview: string }): boolean => {
      const query = text.trim() || (image ? "What is in this image?" : "");
      const ws = wsRef.current;
      if (!query || !ws || busy) return false;
      const userId = session.userId;
      if (!userId) return false;

      // A new request from the owner ends an earlier emergency STOP, as the task bar and voice already do;
      // otherwise every desktop step this chat message starts would be dropped.
      resetExecutionAbort();
      const sid = activeSessionIdRef.current;
      inflightSessionRef.current = sid;
      pushToSessionRef.current(sid, { role: "user", text: query, image: image?.preview });
      setBusy(true);
      setProgress("Sending...");
      const payload: Record<string, unknown> = { user_id: userId, uuid: sid, query };
      if (image) payload.image_base64 = image.base64;

      const sendPayload = () => {
        try {
          ws.send(JSON.stringify(payload));
        } catch {
          setBusy(false);
          setProgress("");
        }
      };

      if (ws.readyState === WebSocket.OPEN) {
        sendPayload();
      } else if (ws.readyState === WebSocket.CONNECTING) {
        ws.addEventListener("open", sendPayload, { once: true });
      } else {
        setBusy(false);
        setProgress("");
        return false;
      }
      return true;
    },
    [busy],
  );

  const reconnect = useCallback(() => {
    attempts.current = 0;
    setCloseReason("");
    if (wsRef.current) {
      wsRef.current.close();
      wsRef.current = null;
    }
    void connectRef.current();
  }, []);

  const newConversation = useCallback(() => {
    historyEpoch.current += 1;
    setLoadingHistory(false);
    setHistoryPage(0);
    setHasMore(false);
    // Reuse current empty top session if user clicks New Chat twice in a row
    if (messages.length === 0) return;
    const fresh = createEmptySessionRecord();
    localStorage.setItem(CONV_KEY, fresh.id);
    activeSessionIdRef.current = fresh.id;
    setActiveSessionId(fresh.id);
    setMessages([]);
    setSessions((prev) => {
      const updated = [fresh, ...prev];
      saveStoredSessions(updated);
      return updated;
    });
  }, [messages.length]);

  const selectSession = useCallback(
    (sessionId: string) => {
      if (sessionId === activeSessionIdRef.current) return;
      const found = sessions.find((s) => s.id === sessionId);
      if (!found) return;
      historyEpoch.current += 1;
      setLoadingHistory(false);
      localStorage.setItem(CONV_KEY, found.id);
      activeSessionIdRef.current = found.id;
      setActiveSessionId(found.id);
      setMessages(deserializeChatMessages(found.messages));
      setHasMore(false);
    },
    [sessions],
  );

  const renameSession = useCallback((sessionId: string, title: string) => {
    const clean = title.trim().slice(0, 60);
    if (!clean) return;
    setSessions((prev) => {
      const updated = prev.map((s) => (s.id === sessionId ? { ...s, title: clean, customTitle: true } : s));
      saveStoredSessions(updated);
      return updated;
    });
  }, []);

  const deleteSession = useCallback((sessionId: string) => {
    setSessions((prev) => {
      const remaining = prev.filter((s) => s.id !== sessionId);
      if (remaining.length === 0) {
        const fresh = createEmptySessionRecord();
        localStorage.setItem(CONV_KEY, fresh.id);
        activeSessionIdRef.current = fresh.id;
        setActiveSessionId(fresh.id);
        setMessages([]);
        const updated = [fresh];
        saveStoredSessions(updated);
        return updated;
      }
      if (sessionId === activeSessionIdRef.current) {
        const nextActive = remaining[0];
        localStorage.setItem(CONV_KEY, nextActive.id);
        activeSessionIdRef.current = nextActive.id;
        setActiveSessionId(nextActive.id);
        setMessages(deserializeChatMessages(nextActive.messages));
      }
      saveStoredSessions(remaining);
      return remaining;
    });
  }, []);

  const loadHistory = useCallback(
    async (forceSqlImport = false) => {
      if (loadingHistory || (!hasMore && !forceSqlImport)) return;
      const epoch = historyEpoch.current;
      setLoadingHistory(true);
      try {
        const next = historyPage + 1;
        const page = await fetchHistory(next, 30);
        if (epoch !== historyEpoch.current) return;
        const older: ChatMessage[] = page.items
          .map((i) => ({
            id: `h-${i.id}`,
            role: mapRoleFromHistory(i),
            text: i.msg,
            at: new Date(i.sended_at),
          }))
          .sort(compareChatMessages);
        const sid = activeSessionIdRef.current;
        setMessages((prev) => {
          const map = new Map<string, ChatMessage>();
          for (const m of [...older, ...prev]) {
            map.set(m.id, m);
          }
          const merged = Array.from(map.values()).sort(compareChatMessages);
          syncSessionMessages(sid, merged);
          return merged;
        });
        setHistoryPage(next);
        setHasMore(next < page.total_pages);
      } catch {
        if (epoch === historyEpoch.current) setHasMore(false);
      } finally {
        if (epoch === historyEpoch.current) setLoadingHistory(false);
      }
    },
    [hasMore, historyPage, loadingHistory, syncSessionMessages],
  );

  return useMemo(
    () => ({
      messages,
      sessions,
      activeSessionId,
      state,
      busy,
      progress,
      closeReason,
      hasMore,
      loadingHistory,
      send,
      pushNotice,
      updateMessage,
      reconnect,
      newConversation,
      selectSession,
      renameSession,
      deleteSession,
      loadHistory,
    }),
    [
      messages,
      sessions,
      activeSessionId,
      state,
      busy,
      progress,
      closeReason,
      hasMore,
      loadingHistory,
      send,
      pushNotice,
      updateMessage,
      reconnect,
      newConversation,
      selectSession,
      renameSession,
      deleteSession,
      loadHistory,
    ],
  );
}

/** Keeps the `/ws/chat` WebSocket and isolated multi-session history alive across all tab switches. */
export function ChatProvider({ children }: { children: ReactNode }) {
  const value = useChatController();
  return createElement(ChatContext.Provider, { value }, children);
}

export function useChat(): ChatContextValue {
  const ctx = useContext(ChatContext);
  if (!ctx) throw new Error("useChat must be used inside ChatProvider");
  return ctx;
}
