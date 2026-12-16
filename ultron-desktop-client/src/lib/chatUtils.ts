import { cleanDisplayText } from "./text.ts";

export interface MediaImage {
  title?: string;
  image?: string;
  url?: string;
}

export interface MediaVideo {
  title?: string;
  url?: string;
}

export interface MediaLink {
  title?: string;
  url?: string;
  description?: string;
  source?: string;
}

export interface ConfirmCardData {
  type?: string;
  name?: string;
  contact_id?: number | null;
  event_type?: string;
  date_value?: string | null;
  display_date?: string | null;
}

export interface ChatMedia {
  images?: MediaImage[];
  videos?: MediaVideo[];
  links?: MediaLink[];
  confirm_card?: ConfirmCardData;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  text: string;
  at: Date;
  media?: ChatMedia;
  image?: string; // data URL of an attached image (user messages)
  error?: boolean;
  masking_note?: string;
}

/**
 * Compares two chat messages to sort them in chronological display order (oldest to newest).
 * Compares by timestamp epoch milliseconds (field: `at`); tie-breaks identical timestamps
 * using numerical message ID (e.g. "h-123" -> 123) and ensures user prompts appear before assistant answers.
 */
export function compareChatMessages(a: ChatMessage, b: ChatMessage): number {
  const tDiff = a.at.getTime() - b.at.getTime();
  if (tDiff !== 0) return tDiff;
  const numA = parseInt(String(a.id).replace(/\D/g, ""), 10);
  const numB = parseInt(String(b.id).replace(/\D/g, ""), 10);
  if (!Number.isNaN(numA) && !Number.isNaN(numB) && numA !== numB) {
    return numA - numB;
  }
  if (a.role === "user" && b.role === "assistant") return -1;
  if (a.role === "assistant" && b.role === "user") return 1;
  return String(a.id).localeCompare(String(b.id));
}

/**
 * Maps database HistoryItem roles to frontend ChatMessage roles.
 * Supports both modern schema (user=2->3, assistant=3->2) and legacy schema (user=1->2, assistant=2->1):
 * - (3, 2) -> "assistant"
 * - (2, 3) -> "user"
 * - (2, 1) -> "assistant" (legacy)
 * - (1, 2) -> "user" (legacy)
 */
export function mapRoleFromHistory(item: {
  sender_chatRole_id?: number | null;
  receiver_chatRole_id?: number | null;
}): ChatMessage["role"] {
  if (item.sender_chatRole_id === 3) return "assistant";
  if (item.sender_chatRole_id === 2 && item.receiver_chatRole_id === 1) return "assistant";
  return "user";
}

export interface SerializedChatMessage {
  id: string;
  role: "user" | "assistant";
  text: string;
  at: string;
  media?: ChatMedia;
  image?: string;
  error?: boolean;
  masking_note?: string;
}

export interface ChatSessionRecord {
  id: string;
  title: string;
  customTitle?: boolean;
  createdAt: string;
  updatedAt: string;
  messages: SerializedChatMessage[];
}

export function serializeChatMessages(msgs: ChatMessage[]): SerializedChatMessage[] {
  return msgs.map((m) => ({
    id: m.id,
    role: m.role,
    text: m.text,
    at: m.at instanceof Date ? m.at.toISOString() : new Date(m.at).toISOString(),
    media: m.media,
    image: m.image,
    error: m.error,
    masking_note: m.masking_note,
  }));
}

export function deserializeChatMessages(raw: SerializedChatMessage[] | undefined): ChatMessage[] {
  if (!Array.isArray(raw)) return [];
  return raw
    .map((m) => ({
      id: String(m.id || ""),
      role: (m.role === "assistant" ? "assistant" : "user") as ChatMessage["role"],
      text: String(m.text || ""),
      at: new Date(m.at || Date.now()),
      media: m.media,
      image: m.image,
      error: m.error,
      masking_note: m.masking_note,
    }))
    .sort(compareChatMessages);
}

const LEAD_FILLER_RE =
  /^(?:hey|hi|hello|ultron|jarvis|please|pls|can you|could you|would you|tell me|explain|describe|show me|give me|check|how does|how do|how to|what is|what happens|what shortcut|where is|why does|according to my|in my|btao|btana|batao|mujhe|ye|karo|krdo)\b[\s,:-]*/i;

const STOP_WORDS = new Set([
  "the", "a", "an", "and", "or", "but", "in", "on", "at", "to", "for", "of", "with",
  "by", "from", "up", "about", "into", "is", "are", "was", "were", "be", "been",
  "have", "has", "had", "do", "does", "did", "will", "would", "could", "should",
  "can", "my", "your", "our", "this", "that", "these", "those", "it", "its",
  "you", "me", "i", "we", "they", "what", "when", "where", "how", "why", "which",
  "please", "pls", "hai", "hain", "ho", "ka", "ki", "ke", "ko", "se", "me", "mai",
  "kr", "kro", "krna", "kya", "bhai", "boss", "ultron", "using", "based", "there",
]);

const ACRONYMS = new Set([
  "ultron", "api", "apis", "rag", "pdf", "pdfs", "sql", "mssql", "mcp", "ai",
  "ui", "ux", "uia", "vs", "cli", "ws", "aes", "gcm", "aad", "jwt", "llm",
  "tts", "stt", "http", "https", "json", "css", "html", "cpu", "gpu", "ram",
]);

function toTitleWord(w: string): string {
  const lower = w.toLowerCase();
  if (ACRONYMS.has(lower)) return lower.toUpperCase();
  if (lower === "youtube") return "YouTube";
  if (lower === "github") return "GitHub";
  if (lower === "fastapi") return "FastAPI";
  if (lower === "typescript") return "TypeScript";
  if (lower === "python") return "Python";
  return lower.charAt(0).toUpperCase() + lower.slice(1);
}

/**
 * Analyzes the entire conversation (user prompts + non-error assistant replies)
 * to produce a concise, Claude-style topic heading up to 48 characters.
 */
export function analyzeChatHeading(msgs: ChatMessage[]): string {
  if (!msgs || msgs.length === 0) return "New chat";

  const meaningful = msgs.filter(
    (m) =>
      m.text &&
      !m.error &&
      !/^I could not (?:complete|find)/i.test(m.text.trim()) &&
      !/^Request failed/i.test(m.text.trim()),
  );
  const sourceMsgs = meaningful.length > 0 ? meaningful : msgs.filter((m) => m.text?.trim());
  if (sourceMsgs.length === 0) return "New chat";

  // 1. Check for markdown heading inside assistant responses across conversation
  for (const m of sourceMsgs) {
    if (m.role === "assistant") {
      const cleanedMsg = cleanDisplayText(m.text);
      const headingMatch = cleanedMsg.match(/^#{1,3}\s+([^\n]{4,48})/m);
      if (headingMatch?.[1]) {
        const cleanHeading = headingMatch[1].replace(/[*_`#]/g, "").trim();
        if (cleanHeading.length >= 4 && cleanHeading.length <= 48) {
          return cleanHeading;
        }
      }
    }
  }

  // 2. Score key topic terms across ALL user & assistant messages (multi-turn context)
  const termFreq = new Map<string, number>();
  const firstSeenOrder = new Map<string, number>();
  let orderIdx = 0;

  for (const m of sourceMsgs) {
    const weight = m.role === "user" ? 2.2 : 1.0;
    const rawWords = cleanDisplayText(m.text)
      .replace(/^\/(?:task|open|search|run|cmd)\s+/i, "")
      .replace(/[^\p{L}\p{N}._-]+/gu, " ")
      .trim()
      .split(/\s+/);
    for (const raw of rawWords) {
      const clean = raw.replace(/^[._-]+|[._-]+$/g, "");
      const lower = clean.toLowerCase();
      if (clean.length < 2 || STOP_WORDS.has(lower)) continue;
      termFreq.set(lower, (termFreq.get(lower) ?? 0) + weight);
      if (!firstSeenOrder.has(lower)) firstSeenOrder.set(lower, orderIdx++);
    }
  }

  // 3. Clean first informative user message to keep natural word phrasing when clear
  const firstUser = sourceMsgs.find((m) => m.role === "user") ?? sourceMsgs[0];
  let phrase = cleanDisplayText(firstUser.text)
    .replace(/^\/(?:task|open|search|run|cmd)\s+/i, "")
    .replace(/\s+/g, " ")
    .trim();
  for (let i = 0; i < 3; i++) {
    const next = phrase.replace(LEAD_FILLER_RE, "").trim();
    if (next === phrase || !next) break;
    phrase = next;
  }
  phrase = phrase.replace(/[?!.]+$/, "").trim();

  if (sourceMsgs.length <= 2 && phrase.length >= 3 && phrase.length <= 42) {
    const words = phrase.split(/\s+/).slice(0, 6).map(toTitleWord);
    const joined = words.join(" ");
    if (joined.length >= 3) return joined.slice(0, 48);
  }

  // 4. For multi-turn conversations, synthesize top recurring topic terms across full chat
  const ranked = Array.from(termFreq.entries())
    .sort((a, b) => b[1] - a[1] || (firstSeenOrder.get(a[0]) ?? 0) - (firstSeenOrder.get(b[0]) ?? 0))
    .slice(0, 5)
    .sort((a, b) => (firstSeenOrder.get(a[0]) ?? 0) - (firstSeenOrder.get(b[0]) ?? 0))
    .map(([w]) => toTitleWord(w));

  if (ranked.length >= 2) {
    const synth = ranked.join(" ").slice(0, 48).trim();
    if (synth.length >= 4) return synth;
  }

  if (!phrase) return "Conversation";
  return phrase.length > 44 ? `${phrase.slice(0, 41)}...` : phrase;
}
