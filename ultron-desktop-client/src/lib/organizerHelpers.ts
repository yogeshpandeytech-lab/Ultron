export type TaskRecurrence = "none" | "daily" | "weekdays" | "weekly";

export const RECURRENCE_OPTIONS: { value: TaskRecurrence; label: string }[] = [
  { value: "none", label: "One-time" },
  { value: "daily", label: "Daily" },
  { value: "weekdays", label: "Weekdays (Mon-Fri)" },
  { value: "weekly", label: "Weekly" },
];

export interface OrganizerTask {
  id: string;
  title: string;
  notes?: string;
  due_date: string;
  due_time?: string;
  recurrence: TaskRecurrence;
  completed: boolean;
  /** ULTRON does this task by itself at its time (backend scheduled_task_runner). */
  auto_run: boolean;
  /** What happened each time ULTRON ran it, newest last. */
  runs: TaskRun[];
  created_at?: string;
  updated_at?: string;
}

export interface TaskRun {
  date: string;
  started?: string;
  finished?: string;
  status: "running" | "done" | "waiting" | "failed";
  summary?: string;
}

export interface CreateTaskPayload {
  title: string;
  notes?: string;
  due_date: string;
  due_time?: string;
  recurrence: TaskRecurrence;
  auto_run?: boolean;
}

export interface UpdateTaskPayload {
  title?: string;
  notes?: string;
  due_date?: string;
  due_time?: string;
  recurrence?: TaskRecurrence;
  auto_run?: boolean;
  completed?: boolean;
  target_date?: string;
}

export function todayDateString(now: Date = new Date()): string {
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  const d = String(now.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

export function isValidRecurrence(value: unknown): value is TaskRecurrence {
  return value === "none" || value === "daily" || value === "weekdays" || value === "weekly";
}

export function normalizeOrganizerTask(raw: unknown): OrganizerTask | null {
  if (!raw || typeof raw !== "object") return null;
  const r = raw as Record<string, unknown>;
  const id = typeof r.id === "string" || typeof r.id === "number" ? String(r.id) : "";
  const title = typeof r.title === "string" ? r.title.trim() : "";
  if (!id || !title) return null;

  return {
    id,
    title,
    notes: typeof r.notes === "string" && r.notes.trim() ? r.notes.trim() : undefined,
    due_date: typeof r.due_date === "string" && r.due_date ? r.due_date : todayDateString(),
    due_time: typeof r.due_time === "string" && r.due_time.trim() ? r.due_time.trim() : undefined,
    recurrence: isValidRecurrence(r.recurrence) ? r.recurrence : "none",
    completed: Boolean(r.completed_for_date ?? r.completed),
    auto_run: Boolean(r.auto_run),
    runs: Array.isArray(r.runs) ? (r.runs as TaskRun[]).filter((x) => x && typeof x.date === "string") : [],
    created_at: typeof r.created_at === "string" ? r.created_at : undefined,
    updated_at: typeof r.updated_at === "string" ? r.updated_at : undefined,
  };
}

export function normalizeTasksResponse(body: unknown): OrganizerTask[] {
  const b = body as { data?: unknown } | undefined;
  const data = b && typeof b === "object" && "data" in b ? b.data : body;
  const rawList = Array.isArray(data)
    ? data
    : data && typeof data === "object" && Array.isArray((data as { tasks?: unknown[] }).tasks)
      ? (data as { tasks: unknown[] }).tasks
      : [];

  return rawList
    .map(normalizeOrganizerTask)
    .filter((t): t is OrganizerTask => t !== null);
}

/** Sorts incomplete tasks first, then by due_time ascending, then by title. */
export function sortOrganizerTasks(tasks: OrganizerTask[]): OrganizerTask[] {
  return [...tasks].sort((a, b) => {
    if (a.completed !== b.completed) return a.completed ? 1 : -1;
    const ta = a.due_time || "99:99";
    const tb = b.due_time || "99:99";
    if (ta !== tb) return ta.localeCompare(tb);
    return a.title.localeCompare(b.title);
  });
}
