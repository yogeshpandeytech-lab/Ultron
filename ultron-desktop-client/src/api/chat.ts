import { api, unwrap } from "./client";

export interface HistoryItem {
  id: number;
  msg: string;
  sender_chatRole_id: number; // 2 = user, 3 = assistant
  receiver_chatRole_id?: number; // 3 = assistant, 2 = user
  sended_at: string;
}

export interface HistoryPage {
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
  items: HistoryItem[];
}

export async function fetchHistory(page: number, pageSize = 30): Promise<HistoryPage> {
  const { data } = await api.get("/chat/history", { params: { page, page_size: pageSize } });
  return unwrap<HistoryPage>(data);
}

export async function fetchUserChats(userId: number, from: string, to: string, page = 1): Promise<HistoryPage> {
  const { data } = await api.get("/chat/getUserChatByDateRange", {
    params: { user_id: userId, from_date: from, to_date: to, page, page_size: 100 },
  });
  return unwrap<HistoryPage>(data);
}

/** Speech to text for the dictation button (needs the backend Deepgram key). */
export async function transcribeAudio(blob: Blob, userId: string): Promise<string> {
  const form = new FormData();
  const ext = blob.type.includes("ogg") ? "ogg" : blob.type.includes("mp4") ? "mp4" : "webm";
  form.append("file", blob, `speech.${ext}`);
  form.append("user_id", userId);
  const { data } = await api.post("/speech/transcribe", form, { timeout: 180_000 });
  const body = unwrap<{ text?: string; transcript?: string }>(data);
  return (body.text ?? body.transcript ?? "").trim();
}
