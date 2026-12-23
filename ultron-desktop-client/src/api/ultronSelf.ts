// What ULTRON has learned about the owner (rules) and the coding jobs it handed to Claude Code.
// Backend: /nexus/rules (app/api/v1/nexus.py) and /claude/* (app/api/v1/claude_runs.py).

export type LearnedRule = {
  id: string;
  rule: string;
  category: string;
  learned_from: string;
  active: boolean;
};

export type ClaudeRun = {
  id: string;
  task: string;
  folder: string;
  status: "running" | "completed" | "failed" | "cancelled" | string;
  started_at: number; // unix seconds
  finished_at: number | null;
  events: string[];
  files_changed: string[];
  result_text: string;
  error: string;
};

export type ClaudeStatus = { cli_installed: boolean; allowed_folders: string[] };

// Lazy client loader keeps this module importable in Node tests.
async function getClient() {
  return import("./client");
}

export function normalizeRules(body: unknown): LearnedRule[] {
  const raw = (body as { rules?: unknown })?.rules;
  if (!Array.isArray(raw)) return [];
  return raw
    .filter((r): r is Record<string, unknown> => !!r && typeof r === "object" && !!String((r as { rule?: unknown }).rule ?? "").trim())
    .map((r) => ({
      id: String(r.id ?? ""),
      rule: String(r.rule ?? "").trim(),
      category: String(r.category ?? "general_intelligence"),
      learned_from: String(r.learned_from ?? "manual"),
      active: r.active !== false,
    }));
}

export async function getLearnedRules(): Promise<LearnedRule[]> {
  const { api, unwrap } = await getClient();
  const { data } = await api.get("/nexus/rules");
  return normalizeRules(unwrap(data));
}

export async function addLearnedRule(rule: string): Promise<void> {
  const { api } = await getClient();
  await api.post("/nexus/rules", { rule, learned_from: "manual" });
}

export async function setLearnedRuleActive(id: string, active: boolean): Promise<void> {
  const { api } = await getClient();
  await api.patch(`/nexus/rules/${encodeURIComponent(id)}`, { active });
}

export async function deleteLearnedRule(id: string): Promise<void> {
  const { api } = await getClient();
  await api.delete(`/nexus/rules/${encodeURIComponent(id)}`);
}

export async function getClaudeStatus(): Promise<ClaudeStatus> {
  const { api, unwrap } = await getClient();
  const { data } = await api.get("/claude/status");
  const s = unwrap<Partial<ClaudeStatus>>(data) ?? {};
  return { cli_installed: !!s.cli_installed, allowed_folders: Array.isArray(s.allowed_folders) ? s.allowed_folders : [] };
}

export async function getClaudeRuns(): Promise<ClaudeRun[]> {
  const { api, unwrap } = await getClient();
  const { data } = await api.get("/claude/runs");
  const runs = unwrap<unknown>(data);
  return Array.isArray(runs) ? (runs as ClaudeRun[]) : [];
}

export async function cancelClaudeRun(id: string): Promise<void> {
  const { api } = await getClient();
  await api.post(`/claude/runs/${encodeURIComponent(id)}/cancel`);
}
