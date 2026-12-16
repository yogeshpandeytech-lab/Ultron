export interface PresenceStatus {
  enabled: boolean;
  enrolled: boolean;
  enrolled_at: string | null;
  last_verified_at: string | null;
  poll_interval_seconds: number;
}

export interface PresenceConfigPatch {
  enabled?: boolean;
  poll_interval_seconds?: number;
}

export interface PresenceEnrollResult {
  enrolled: boolean;
  enrolled_at: string | null;
  message: string;
}

export interface PresenceVerifyResult {
  owner_verified: boolean;
  confidence: number | null;
  prompt_message: string;
  pending_sources: string[];
  pending_count: number;
  cooldown_active: boolean;
}

export interface PresenceGateViewModel {
  title: string;
  sources: string[];
  sourcesSummary: string;
  promptMessage: string;
  pendingCount: number;
}

export const DEFAULT_PRESENCE_STATUS: PresenceStatus = {
  enabled: false,
  enrolled: false,
  enrolled_at: null,
  last_verified_at: null,
  poll_interval_seconds: 20,
};

export const PRESENCE_CONFIG_CHANGED_EVENT = "ultron-presence-config-changed";

const SOURCE_LABELS: Record<string, string> = {
  teams: "Microsoft Teams",
  ms_teams: "Microsoft Teams",
  microsoft_teams: "Microsoft Teams",
  linkedin: "LinkedIn",
  gmail: "Gmail",
  outlook: "Outlook",
  slack: "Slack",
  whatsapp: "WhatsApp",
  discord: "Discord",
  telegram: "Telegram",
  calendar: "Calendar",
  inbox: "Inbox",
};

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function clampPollInterval(value: unknown, fallback = 20): number {
  if (typeof value !== "number" || !Number.isFinite(value)) return fallback;
  const rounded = Math.round(value);
  if (rounded < 5 || rounded > 300) return fallback;
  return rounded;
}

/** Normalizes GET/PUT /presence/status & /presence/config payloads. */
export function normalizePresenceStatus(raw: unknown): PresenceStatus {
  const rec = asRecord(raw);
  const inner = "status" in rec ? asRecord(rec.status) : rec;
  return {
    enabled: typeof inner.enabled === "boolean" ? inner.enabled : false,
    enrolled: typeof inner.enrolled === "boolean" ? inner.enrolled : false,
    enrolled_at: typeof inner.enrolled_at === "string" && inner.enrolled_at.trim() ? inner.enrolled_at : null,
    last_verified_at:
      typeof inner.last_verified_at === "string" && inner.last_verified_at.trim() ? inner.last_verified_at : null,
    poll_interval_seconds: clampPollInterval(inner.poll_interval_seconds, 20),
  };
}

/** Normalizes POST/DELETE /presence/enroll payloads. */
export function normalizePresenceEnrollResult(raw: unknown): PresenceEnrollResult {
  const rec = asRecord(raw);
  return {
    enrolled: typeof rec.enrolled === "boolean" ? rec.enrolled : false,
    enrolled_at: typeof rec.enrolled_at === "string" && rec.enrolled_at.trim() ? rec.enrolled_at : null,
    message: typeof rec.message === "string" ? rec.message : "",
  };
}

/** Normalizes POST /presence/verify payloads. */
export function normalizePresenceVerifyResult(raw: unknown): PresenceVerifyResult {
  const rec = asRecord(raw);
  const rawSources = Array.isArray(rec.pending_sources) ? rec.pending_sources : [];
  const pending_sources = rawSources
    .filter((s): s is string => typeof s === "string" && s.trim().length > 0)
    .map((s) => s.trim());

  const confidence =
    typeof rec.confidence === "number" && Number.isFinite(rec.confidence) ? rec.confidence : null;

  const pending_count =
    typeof rec.pending_count === "number" && Number.isFinite(rec.pending_count) && rec.pending_count >= 0
      ? Math.round(rec.pending_count)
      : pending_sources.length;

  return {
    owner_verified: Boolean(rec.owner_verified),
    confidence,
    prompt_message: typeof rec.prompt_message === "string" ? rec.prompt_message.trim() : "",
    pending_sources,
    pending_count,
    cooldown_active: Boolean(rec.cooldown_active),
  };
}

/** Formats a raw source key into a human-friendly label (e.g. "teams" -> "Microsoft Teams"). */
export function formatPresenceSourceName(source: string): string {
  const trimmed = source.trim();
  if (!trimmed) return "Inbox";
  const key = trimmed.toLowerCase().replace(/[\s-]+/g, "_");
  if (SOURCE_LABELS[key]) return SOURCE_LABELS[key];
  return trimmed
    .split(/[_-]+/)
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}

/** Formats a deduplicated list of source names into a readable phrase. */
export function formatPresenceSourcesSummary(sources: string[]): string {
  const formatted: string[] = [];
  for (const s of sources) {
    const label = formatPresenceSourceName(s);
    if (!formatted.includes(label)) {
      formatted.push(label);
    }
  }
  if (formatted.length === 0) return "";
  if (formatted.length === 1) return formatted[0];
  if (formatted.length === 2) return `${formatted[0]} & ${formatted[1]}`;
  return `${formatted.slice(0, -1).join(", ")} & ${formatted[formatted.length - 1]}`;
}

/** Returns true only when owner is verified AND there is a non-empty prompt + at least 1 pending source. */
export function shouldShowPresenceGate(result: PresenceVerifyResult | null | undefined): boolean {
  if (!result) return false;
  return Boolean(result.owner_verified && result.prompt_message.trim().length > 0 && result.pending_sources.length > 0);
}

/** Builds a display view-model for the 2050 Owner Presence Update Gate card, or null if not applicable. */
export function buildPresenceGateViewModel(
  result: PresenceVerifyResult | null | undefined,
): PresenceGateViewModel | null {
  if (!shouldShowPresenceGate(result) || !result) return null;
  const formattedSources: string[] = [];
  for (const src of result.pending_sources) {
    const label = formatPresenceSourceName(src);
    if (!formattedSources.includes(label)) {
      formattedSources.push(label);
    }
  }
  const sourcesSummary = formatPresenceSourcesSummary(result.pending_sources);
  return {
    title: `Owner Verified · ${sourcesSummary}`,
    sources: formattedSources,
    sourcesSummary,
    promptMessage: result.prompt_message.trim(),
    pendingCount: Math.max(result.pending_count, formattedSources.length),
  };
}
