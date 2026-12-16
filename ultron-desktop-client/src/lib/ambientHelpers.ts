export interface AmbientAction {
  id: string;
  label: string;
  route?: string;
  command?: string;
  tone?: "primary" | "ghost";
}

export type AmbientUrgency = "low" | "normal" | "high";

export interface AmbientBriefing {
  id: string;
  title: string;
  summary: string;
  urgency: AmbientUrgency;
  category: string;
  generated_at: string;
  tasks_due?: number;
  unread_count?: number;
  actions: AmbientAction[];
  dismissed?: boolean;
}

export interface AmbientConfig {
  enabled: boolean;
  morning_hour?: number;
  evening_hour?: number;
  push_enabled?: boolean;
  interval_minutes: number;
  quiet_hours_start?: string;
  quiet_hours_end?: string;
  include_tasks: boolean;
  include_inbox: boolean;
  include_contacts: boolean;
}

const DEFAULT_CONFIG: AmbientConfig = {
  enabled: true,
  morning_hour: 8,
  evening_hour: 19,
  push_enabled: true,
  interval_minutes: 60,
  quiet_hours_start: "22:00",
  quiet_hours_end: "07:00",
  include_tasks: true,
  include_inbox: true,
  include_contacts: true,
};

function asString(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : fallback;
}

function asOptionalCount(value: unknown): number | undefined {
  return typeof value === "number" && Number.isFinite(value) && value >= 0
    ? Math.floor(value)
    : undefined;
}

function normalizeUrgency(value: unknown): AmbientUrgency {
  const s = asString(value).trim().toLowerCase();
  if (s === "high" || s === "urgent" || s === "critical") return "high";
  if (s === "low") return "low";
  return "normal";
}

export function buildDefaultBriefingActions(
  briefing: Pick<AmbientBriefing, "category" | "tasks_due" | "unread_count">,
): AmbientAction[] {
  const actions: AmbientAction[] = [];
  if ((briefing.tasks_due ?? 0) > 0 || briefing.category === "tasks") {
    actions.push({ id: "open-tasks", label: "Open Tasks", route: "/tasks", tone: "primary" });
  }
  if ((briefing.unread_count ?? 0) > 0 || briefing.category === "inbox") {
    actions.push({ id: "open-inbox", label: "Check Inbox", route: "/inbox", tone: "ghost" });
  }
  actions.push({ id: "open-console", label: "Voice Console", route: "/console", tone: "ghost" });
  return actions;
}

function normalizeAction(raw: unknown, idx: number): AmbientAction | null {
  if (!raw || typeof raw !== "object") return null;
  const obj = raw as Record<string, unknown>;
  const label = asString(obj.action_label || obj.label || obj.title).trim();
  if (!label) return null;
  const rawRoute = asString(obj.action_route || obj.route || obj.path).trim();
  const route = rawRoute === "/organizer" ? "/tasks" : rawRoute || undefined;
  const command = asString(obj.command).trim() || undefined;
  const tone =
    obj.tone === "primary" || obj.priority === "high" ? "primary" : "ghost";
  return {
    id: asString(obj.id, `action-${idx}`),
    label,
    route,
    command,
    tone,
  };
}

export function normalizeAmbientBriefing(raw: unknown): AmbientBriefing | null {
  if (!raw || typeof raw !== "object") return null;
  const obj = raw as Record<string, unknown>;
  const inner =
    obj.briefing && typeof obj.briefing === "object"
      ? (obj.briefing as Record<string, unknown>)
      : obj;

  const title = asString(inner.title || inner.headline || inner.greeting).trim();
  const summary = asString(inner.summary || inner.message || inner.text).trim();
  if (!title && !summary) return null;

  const category =
    asString(inner.category || inner.window, "general").trim().toLowerCase() || "general";
  const tasks_due = asOptionalCount(inner.tasks_due);
  const unread_count = asOptionalCount(inner.unread_count);

  const rawActions = Array.isArray(inner.actions)
    ? inner.actions
    : Array.isArray(inner.cards)
      ? inner.cards
      : [];
  const parsedActions = rawActions
    .map((item, idx) => normalizeAction(item, idx))
    .filter((item): item is AmbientAction => item !== null);
  const hasHighCard =
    Array.isArray(inner.cards) &&
    inner.cards.some(
      (c) => c && typeof c === "object" && (c as Record<string, unknown>).priority === "high",
    );

  return {
    id: asString(inner.id, `briefing-${Date.now()}`),
    title: title || "ULTRON Ambient Briefing",
    summary: summary || title,
    urgency: normalizeUrgency(inner.urgency || inner.priority || (hasHighCard ? "high" : "")),
    category,
    generated_at: asString(inner.generated_at, new Date().toISOString()),
    tasks_due,
    unread_count,
    actions:
      parsedActions.length > 0
        ? parsedActions
        : buildDefaultBriefingActions({ category, tasks_due, unread_count }),
    dismissed: Boolean(inner.dismissed),
  };
}

export function normalizeAmbientConfig(raw: unknown): AmbientConfig {
  if (!raw || typeof raw !== "object") return { ...DEFAULT_CONFIG };
  const obj = raw as Record<string, unknown>;
  const inner =
    obj.config && typeof obj.config === "object"
      ? (obj.config as Record<string, unknown>)
      : obj;

  const rawInterval = Number(inner.interval_minutes);
  const interval_minutes =
    Number.isFinite(rawInterval) && rawInterval >= 5 && rawInterval <= 1440
      ? Math.round(rawInterval)
      : DEFAULT_CONFIG.interval_minutes;

  const morning_hour =
    typeof inner.morning_hour === "number" && Number.isFinite(inner.morning_hour)
      ? Math.max(0, Math.min(23, Math.floor(inner.morning_hour)))
      : DEFAULT_CONFIG.morning_hour;
  const evening_hour =
    typeof inner.evening_hour === "number" && Number.isFinite(inner.evening_hour)
      ? Math.max(0, Math.min(23, Math.floor(inner.evening_hour)))
      : DEFAULT_CONFIG.evening_hour;

  return {
    enabled: typeof inner.enabled === "boolean" ? inner.enabled : DEFAULT_CONFIG.enabled,
    morning_hour,
    evening_hour,
    push_enabled:
      typeof inner.push_enabled === "boolean"
        ? inner.push_enabled
        : DEFAULT_CONFIG.push_enabled,
    interval_minutes,
    quiet_hours_start:
      asString(inner.quiet_hours_start, DEFAULT_CONFIG.quiet_hours_start) || undefined,
    quiet_hours_end:
      asString(inner.quiet_hours_end, DEFAULT_CONFIG.quiet_hours_end) || undefined,
    include_tasks:
      typeof inner.include_tasks === "boolean"
        ? inner.include_tasks
        : DEFAULT_CONFIG.include_tasks,
    include_inbox:
      typeof inner.include_inbox === "boolean"
        ? inner.include_inbox
        : DEFAULT_CONFIG.include_inbox,
    include_contacts:
      typeof inner.include_contacts === "boolean"
        ? inner.include_contacts
        : DEFAULT_CONFIG.include_contacts,
  };
}
