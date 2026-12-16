import { api } from "./client";

export interface SystemNotificationItem {
  id: number;
  app: string;
  title: string;
  body: string;
  timestamp: number;
}

export interface ReplyDraftItem {
  id: string;
  notification_id: number;
  app: string;
  sender: string;
  message: string;
  draft_reply: string;
  status: "pending" | "sent" | "dismissed";
  created_at: number;
}

export interface InboxStateResponse {
  notifications: SystemNotificationItem[];
  drafts: ReplyDraftItem[];
}

export async function fetchInbox(): Promise<InboxStateResponse> {
  const res = await api.get<InboxStateResponse>("/inbox");
  return res.data;
}

export async function updateDraftReply(draftId: string, draftReply: string): Promise<ReplyDraftItem> {
  const res = await api.patch<ReplyDraftItem>(`/inbox/drafts/${encodeURIComponent(draftId)}`, {
    draft_reply: draftReply,
  });
  return res.data;
}

export async function dismissDraft(draftId: string): Promise<ReplyDraftItem> {
  const res = await api.post<ReplyDraftItem>(`/inbox/drafts/${encodeURIComponent(draftId)}/dismiss`);
  return res.data;
}

export async function markDraftSent(draftId: string): Promise<ReplyDraftItem> {
  const res = await api.post<ReplyDraftItem>(`/inbox/drafts/${encodeURIComponent(draftId)}/sent`);
  return res.data;
}
