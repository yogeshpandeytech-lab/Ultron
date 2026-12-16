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

export interface NotificationDeepAnalysis {
  notification_id: string | number;
  app: string;
  title: string;
  body: string;
  importance: "critical" | "high" | "medium" | "low";
  score: number;
  reason: string;
  summary: string;
  recommended_reply: string;
  draft: ReplyDraftItem;
}

export async function analyzeNotificationDeep(payload: {
  notification_id?: string | number;
  app?: string;
  title?: string;
  body?: string;
}): Promise<NotificationDeepAnalysis> {
  const res = await api.post<NotificationDeepAnalysis>("/inbox/analyze", {
    notification_id: payload.notification_id != null ? String(payload.notification_id) : undefined,
    app: payload.app ?? "",
    title: payload.title ?? "",
    body: payload.body ?? "",
  });
  return res.data;
}

export async function approveAndSendDraft(
  draftId: string,
  replyText?: string,
): Promise<{ status: string; draft: ReplyDraftItem; recommended_task: string }> {
  const res = await api.post<{ status: string; draft: ReplyDraftItem; recommended_task: string }>(
    `/inbox/drafts/${encodeURIComponent(draftId)}/approve-and-send`,
    { reply_text: replyText ?? null },
  );
  return res.data;
}
