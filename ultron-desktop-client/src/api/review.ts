import { api } from "./client";

/** One thing waiting for the owner (BotBackend/app/services/review_items.py). */
export interface ReviewItem {
  id: string;
  kind: "run" | "draft";
  title: string;
  detail: string;
  status: string;
  when: string;
  link: string;
}

export interface ReviewPending {
  items: ReviewItem[];
  count: number;
  spoken: string;
}

export async function fetchReviewPending(): Promise<ReviewPending> {
  const res = await api.get<ReviewPending>("/review/pending");
  return res.data;
}

export async function markReviewSeen(ids: string[]): Promise<void> {
  await api.post("/review/seen", { ids });
}

/** Ask the backend to say "N cheezein review ke liye hain, dikhaun?" and listen for the answer. */
export async function remindReview(): Promise<{ asked: boolean; count: number }> {
  const res = await api.post<{ asked: boolean; count: number }>("/review/remind");
  return res.data;
}

/** Window events: open the bell's list, or re-read it now. */
export const REVIEW_OPEN_EVENT = "ultron:review-open";
export const REVIEW_REFRESH_EVENT = "ultron:review-refresh";
