/**
 * When ULTRON may say "N cheezein review ke liye hain, dikhaun?" on its own, and how a typed answer is read.
 * Same yes/no words as BotBackend/app/services/review_items.py (answer_to_reminder) for spoken answers.
 */

/** No mouse or keyboard for this long counts as idle. */
export const IDLE_MS = 10 * 60_000;
/** At most one spoken reminder in this time. */
export const REMIND_EVERY_MS = 45 * 60_000;

export function shouldRemindReview(s: {
  now: number;
  lastActivity: number;
  lastReminder: number;
  busy: boolean;
  silent: boolean;
}): boolean {
  if (s.busy || s.silent) return false;
  return s.now - s.lastActivity >= IDLE_MS && s.now - s.lastReminder >= REMIND_EVERY_MS;
}

const YES_RE =
  /^(?:haan|han|ha|haa|yes|ok|okay|ji|ji haan|dikhao|dikha do|dikhaiye|show|show me|theek hai|thik hai|हाँ|हां|जी|दिखाओ|दिखा दो|ठीक है)(?: (?:ji|please|dikhao|dikha do|haan|हाँ|दिखाओ))?$/;
const NO_RE = /^(?:nahi|nahin|no|baad mein|later|rehne do|abhi nahi|not now|नहीं|बाद में|रहने दो|अभी नहीं)(?: (?:ji|please))?$/;

/** true = show the list, false = not now, null = not an answer. */
export function parseReviewAnswer(text: string): boolean | null {
  const cleaned = text.toLowerCase().replace(/[.,!?।'’-]+/g, " ").split(/\s+/).filter(Boolean).join(" ");
  if (YES_RE.test(cleaned)) return true;
  if (NO_RE.test(cleaned)) return false;
  return null;
}
