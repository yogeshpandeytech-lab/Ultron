export type AgentExecutionMode = "local" | "cloud";
export type PrivacyMode = "balanced" | "local_only";

export interface SwarmAgent {
  id: string;
  name: string;
  role: string;
  enabled: boolean;
  execution_mode: AgentExecutionMode;
  model?: string;
  endpoint_url?: string;
  description?: string;
  capabilities: string[];
  is_custom?: boolean;
  model_pipeline?: string;
  api_key_env?: string;
  estimated_cost_usd?: number;
}

export interface AuditLedgerEntry {
  id: string;
  timestamp: string;
  goal: string;
  agent_id: string;
  execution_mode: AgentExecutionMode;
  cost_usd: number;
  verification_status: string;
  confidence?: number | null;
  duration_ms?: number | null;
}

export interface GovernorState {
  global_halted: boolean;
  halt_reason: string | null;
  halted_at: string | null;
  privacy_mode: PrivacyMode;
  daily_budget_usd: number;
  spent_today_usd: number;
  require_verifier: boolean;
  audit_ledger: AuditLedgerEntry[];
}

export interface SwarmStateResponse {
  agents: SwarmAgent[];
  governor: GovernorState;
}

export interface GovernorPolicyPatch {
  privacy_mode?: PrivacyMode;
  daily_budget_usd?: number;
  require_verifier?: boolean;
}

export interface SwarmSubtask {
  id: string;
  agent_id: string;
  title: string;
  status: string;
  execution_mode: AgentExecutionMode;
  output?: string;
  cost_usd: number;
  duration_ms?: number | null;
}

export interface SwarmVerification {
  verified: boolean;
  confidence: number;
  verifier_agent: string;
  summary: string;
  issues: string[];
}

export interface SwarmRunResult {
  goal: string;
  status: string;
  halted: boolean;
  subtasks: SwarmSubtask[];
  verification: SwarmVerification;
  total_cost_usd: number;
  final_output: string;
  error?: string;
}

export const DEFAULT_SWARM_AGENTS: SwarmAgent[] = [
  {
    id: "coder",
    name: "Coder",
    role: "coder",
    enabled: true,
    execution_mode: "local",
    model: "qwen2.5-coder",
    description: "Writes, refactors, and debugs code across local repositories.",
    capabilities: ["code_gen", "refactor", "test_authoring"],
    is_custom: false,
  },
  {
    id: "researcher",
    name: "Researcher",
    role: "researcher",
    enabled: true,
    execution_mode: "cloud",
    model: "gemini-2.5-flash",
    description: "Synthesizes docs, web intelligence, and multi-source citations.",
    capabilities: ["web_search", "synthesis", "rag"],
    is_custom: false,
  },
  {
    id: "vision_operator",
    name: "Vision Operator",
    role: "vision_operator",
    enabled: true,
    execution_mode: "local",
    model: "qwen2.5-vl",
    description: "Executes Set-of-Mark desktop/UI grounding and screen inspection.",
    capabilities: ["som_vision", "ui_automation", "ocr"],
    is_custom: false,
  },
  {
    id: "verifier",
    name: "Verifier",
    role: "verifier",
    enabled: true,
    execution_mode: "local",
    model: "qwen2.5-14b",
    description: "Cross-AI Verifier auditing outputs for factual, safety, and policy compliance.",
    capabilities: ["cross_verify", "policy_audit", "confidence_score"],
    is_custom: false,
  },
];

export const DEFAULT_GOVERNOR_STATE: GovernorState = {
  global_halted: false,
  halt_reason: null,
  halted_at: null,
  privacy_mode: "balanced",
  daily_budget_usd: 5.0,
  spent_today_usd: 0,
  require_verifier: true,
  audit_ledger: [],
};

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function asNonEmptyString(value: unknown, fallback = ""): string {
  if (typeof value !== "string") return fallback;
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : fallback;
}

function asFiniteNumber(value: unknown, fallback = 0): number {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (typeof value === "string") {
    const parsed = Number(value);
    if (Number.isFinite(parsed)) return parsed;
  }
  return fallback;
}

export function normalizeExecutionMode(value: unknown, localHint?: unknown): AgentExecutionMode {
  if (typeof localHint === "boolean") {
    return localHint ? "local" : "cloud";
  }
  const raw = typeof value === "string" ? value.trim().toLowerCase() : "";
  if (raw === "local" || raw === "ollama" || raw === "local_only") return "local";
  if (raw === "cloud" || raw === "remote" || raw === "api") return "cloud";
  return "local";
}

export function normalizePrivacyMode(value: unknown): PrivacyMode {
  const raw = typeof value === "string" ? value.trim().toLowerCase().replace(/[\s-]+/g, "_") : "";
  if (raw === "local_only" || raw === "local_only_lock" || raw === "local" || raw === "strict_local") {
    return "local_only";
  }
  return "balanced";
}

export function normalizeSwarmAgent(raw: unknown): SwarmAgent {
  const rec = asRecord(raw) ?? {};
  const id = asNonEmptyString(rec.id ?? rec.agent_id, asNonEmptyString(rec.role, "custom_agent"))
    .toLowerCase()
    .replace(/\s+/g, "_");
  const role = asNonEmptyString(rec.role, id);
  const name = asNonEmptyString(rec.name, role.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase()));
  const rawSkills = rec.capabilities ?? rec.skills;
  const capabilities = Array.isArray(rawSkills) ? rawSkills.map((c) => String(c).trim()).filter(Boolean) : [];
  const cloudFlag = typeof rec.is_cloud === "boolean" ? (rec.is_cloud ? "cloud" : "local") : undefined;

  return {
    id,
    name,
    role,
    enabled: typeof rec.enabled === "boolean" ? rec.enabled : true,
    execution_mode: normalizeExecutionMode(rec.execution_mode ?? rec.mode ?? rec.runtime ?? cloudFlag, rec.local),
    model: asNonEmptyString(rec.model) || undefined,
    endpoint_url: asNonEmptyString(rec.endpoint_url ?? rec.url) || undefined,
    description: asNonEmptyString(rec.description) || undefined,
    capabilities,
    is_custom:
      typeof rec.is_custom === "boolean"
        ? rec.is_custom
        : !["coder", "researcher", "vision_operator", "verifier"].includes(id),
    model_pipeline: asNonEmptyString(rec.model_pipeline) || undefined,
    api_key_env: asNonEmptyString(rec.api_key_env) || undefined,
    estimated_cost_usd: typeof rec.estimated_cost_usd === "number" ? rec.estimated_cost_usd : undefined,
  };
}

/** The backend's agent card: it names these fields agent_id, skills and is_cloud. */
export function toAgentCard(agent: SwarmAgent): Record<string, unknown> {
  return {
    agent_id: agent.id,
    name: agent.name,
    description: agent.description ?? "",
    skills: agent.capabilities,
    model_pipeline: agent.model_pipeline ?? "chat",
    is_cloud: agent.execution_mode === "cloud",
    enabled: agent.enabled,
    endpoint_url: agent.endpoint_url ?? null,
    api_key_env: agent.api_key_env ?? null,
    estimated_cost_usd: agent.estimated_cost_usd ?? 0,
  };
}

export function normalizeAuditEntry(raw: unknown, idx = 0): AuditLedgerEntry {
  const rec = asRecord(raw) ?? {};
  const confidenceRaw = rec.confidence ?? rec.verifier_confidence;
  const confidence =
    confidenceRaw == null ? null : Math.max(0, Math.min(1, asFiniteNumber(confidenceRaw, 0) > 1 ? asFiniteNumber(confidenceRaw, 0) / 100 : asFiniteNumber(confidenceRaw, 0)));

  return {
    id: asNonEmptyString(rec.id, `audit-${idx + 1}`),
    timestamp: asNonEmptyString(rec.timestamp ?? rec.created_at, new Date().toISOString()),
    goal: asNonEmptyString(rec.goal ?? rec.task ?? rec.prompt, "—"),
    agent_id: asNonEmptyString(rec.agent_id ?? rec.agent ?? rec.specialist, "swarm"),
    execution_mode: normalizeExecutionMode(rec.execution_mode ?? rec.mode, rec.local),
    cost_usd: Math.max(0, asFiniteNumber(rec.cost_usd ?? rec.cost, 0)),
    verification_status: asNonEmptyString(
      rec.verification_status ?? rec.status ?? rec.verdict,
      "pending",
    ),
    confidence,
    duration_ms: rec.duration_ms == null ? null : Math.max(0, asFiniteNumber(rec.duration_ms, 0)),
  };
}

export function normalizeGovernorState(raw: unknown): GovernorState {
  const top = asRecord(raw) ?? {};
  const rec = asRecord(top.governor) ?? top;

  const ledgerRaw = Array.isArray(rec.audit_ledger)
    ? rec.audit_ledger
    : Array.isArray(rec.ledger)
      ? rec.ledger
      : Array.isArray(top.audit_ledger)
        ? top.audit_ledger
        : [];

  return {
    global_halted: Boolean(rec.global_halted ?? rec.halted ?? false),
    halt_reason: asNonEmptyString(rec.halt_reason ?? rec.reason) || null,
    halted_at: asNonEmptyString(rec.halted_at) || null,
    privacy_mode: normalizePrivacyMode(rec.privacy_mode ?? rec.mode),
    daily_budget_usd: Math.max(0.01, asFiniteNumber(rec.daily_budget_usd ?? rec.budget_usd, 5.0)),
    spent_today_usd: Math.max(0, asFiniteNumber(rec.spent_today_usd ?? rec.spent_usd, 0)),
    require_verifier: typeof rec.require_verifier === "boolean" ? rec.require_verifier : true,
    audit_ledger: ledgerRaw.map((entry, idx) => normalizeAuditEntry(entry, idx)),
  };
}

export function normalizeSwarmState(raw: unknown): SwarmStateResponse {
  const rec = asRecord(raw) ?? {};
  const rawAgents = Array.isArray(rec.agents) ? rec.agents : [];
  const agents = rawAgents.map((item) => normalizeSwarmAgent(item));

  const governorSource = rec.governor
    ? { ...(asRecord(rec.governor) ?? {}), audit_ledger: (asRecord(rec.governor)?.audit_ledger ?? rec.audit_ledger) }
    : rec;

  return {
    agents,
    governor: normalizeGovernorState(governorSource),
  };
}

export function normalizeSwarmRunResult(raw: unknown, fallbackGoal = ""): SwarmRunResult {
  const rec = asRecord(raw) ?? {};
  const rawSubtasks = Array.isArray(rec.subtasks)
    ? rec.subtasks
    : Array.isArray(rec.tasks)
      ? rec.tasks
      : Array.isArray(rec.steps)
        ? rec.steps
        : [];

  const subtasks: SwarmSubtask[] = rawSubtasks.map((item, idx) => {
    const sub = asRecord(item) ?? {};
    return {
      id: asNonEmptyString(sub.id, `subtask-${idx + 1}`),
      agent_id: asNonEmptyString(sub.agent_id ?? sub.agent ?? sub.role, "coder"),
      title: asNonEmptyString(sub.title ?? sub.goal ?? sub.description, `Subtask ${idx + 1}`),
      status: asNonEmptyString(sub.status, "completed"),
      execution_mode: normalizeExecutionMode(sub.execution_mode ?? sub.mode, sub.local),
      output: asNonEmptyString(sub.output ?? sub.result ?? sub.summary) || undefined,
      cost_usd: Math.max(0, asFiniteNumber(sub.cost_usd ?? sub.cost, 0)),
      duration_ms: sub.duration_ms == null ? null : Math.max(0, asFiniteNumber(sub.duration_ms, 0)),
    };
  });

  const verRec = asRecord(rec.verification) ?? asRecord(rec.verifier) ?? {};
  const rawConf = verRec.confidence ?? rec.confidence ?? 0;
  const confNum = asFiniteNumber(rawConf, 0);
  const normalizedConf = Math.max(0, Math.min(1, confNum > 1 ? confNum / 100 : confNum));

  const verification: SwarmVerification = {
    verified:
      typeof verRec.verified === "boolean"
        ? verRec.verified
        : typeof rec.verified === "boolean"
          ? rec.verified
          : normalizedConf >= 0.7,
    confidence: normalizedConf,
    verifier_agent: asNonEmptyString(verRec.verifier_agent ?? verRec.agent_id, "verifier"),
    summary: asNonEmptyString(verRec.summary ?? verRec.notes ?? rec.verification_summary, ""),
    issues: Array.isArray(verRec.issues) ? verRec.issues.map((x) => String(x)).filter(Boolean) : [],
  };

  return {
    goal: asNonEmptyString(rec.goal, fallbackGoal),
    status: asNonEmptyString(rec.status, rec.halted ? "halted" : "completed"),
    halted: Boolean(rec.halted ?? false),
    subtasks,
    verification,
    total_cost_usd: Math.max(0, asFiniteNumber(rec.total_cost_usd ?? rec.cost_usd, 0)),
    final_output: asNonEmptyString(rec.final_output ?? rec.output ?? rec.summary, ""),
    error: asNonEmptyString(rec.error ?? rec.detail) || undefined,
  };
}

// -----------------------------------------------------------------------------
// Immutable State & Display Helpers
// -----------------------------------------------------------------------------

export function toggleSwarmAgent(
  agents: SwarmAgent[],
  agentId: string,
  enabled?: boolean,
): SwarmAgent[] {
  return agents.map((agent) =>
    agent.id === agentId
      ? { ...agent, enabled: typeof enabled === "boolean" ? enabled : !agent.enabled }
      : agent,
  );
}

export function upsertSwarmAgent(agents: SwarmAgent[], incoming: SwarmAgent): SwarmAgent[] {
  const normalized = normalizeSwarmAgent(incoming);
  const exists = agents.some((a) => a.id === normalized.id);
  if (!exists) {
    return [...agents, normalized];
  }
  return agents.map((a) => (a.id === normalized.id ? { ...a, ...normalized } : a));
}

export function formatAuditStatus(status: string | undefined | null): {
  label: string;
  tone: "ok" | "warn" | "bad" | "neutral";
} {
  const raw = (status ?? "").trim().toLowerCase();
  if (!raw) return { label: "Unknown", tone: "neutral" };
  if (raw === "verified" || raw === "passed" || raw === "approved" || raw === "completed") {
    return { label: "Verified", tone: "ok" };
  }
  if (raw === "pending" || raw === "running" || raw === "queued") {
    return { label: "Pending", tone: "warn" };
  }
  if (raw === "halted" || raw === "blocked" || raw === "rejected" || raw === "failed" || raw === "error") {
    return { label: raw === "halted" ? "Halted" : raw === "blocked" ? "Blocked" : "Failed", tone: "bad" };
  }
  return {
    label: raw.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase()),
    tone: "neutral",
  };
}

export function computeBudgetUsagePct(spentUsd: number, dailyBudgetUsd: number): number {
  if (!Number.isFinite(dailyBudgetUsd) || dailyBudgetUsd <= 0) return 0;
  if (!Number.isFinite(spentUsd) || spentUsd <= 0) return 0;
  return Math.min(100, Math.round((spentUsd / dailyBudgetUsd) * 100));
}

export function formatConfidencePct(confidence: number | null | undefined): string {
  if (typeof confidence !== "number" || !Number.isFinite(confidence)) return "—";
  const pct = confidence > 1 ? confidence : confidence * 100;
  return `${Math.round(Math.max(0, Math.min(100, pct)))}%`;
}

// Lazy client loader keeps pure helpers importable in Node `--experimental-strip-types`.
async function getClient() {
  return import("./client");
}

export async function getSwarmState(): Promise<SwarmStateResponse> {
  const { api, unwrap } = await getClient();
  const { data } = await api.get("/admin/swarm/agents");
  return normalizeSwarmState(unwrap(data));
}

export async function saveSwarmAgents(agents: SwarmAgent[]): Promise<SwarmStateResponse> {
  const { api, unwrap } = await getClient();
  const { data } = await api.put("/admin/swarm/agents", { agents: agents.map(toAgentCard) });
  return normalizeSwarmState(unwrap(data));
}

export async function runSwarmGoal(goal: string): Promise<SwarmRunResult> {
  const cleanGoal = goal.trim();
  const { api, unwrap } = await getClient();
  const { data } = await api.post("/admin/swarm/run", { goal: cleanGoal });
  return normalizeSwarmRunResult(unwrap(data), cleanGoal);
}

export async function updateGovernorPolicy(patch: GovernorPolicyPatch): Promise<GovernorState> {
  const { api, unwrap } = await getClient();
  const { data } = await api.put("/admin/governor/policy", patch);
  return normalizeGovernorState(unwrap(data));
}

export async function haltAllAi(reason?: string): Promise<GovernorState> {
  const { api, unwrap } = await getClient();
  const payload = reason && reason.trim() ? { reason: reason.trim() } : {};
  const { data } = await api.post("/admin/governor/halt", payload);
  return normalizeGovernorState(unwrap(data));
}

export async function resumeAllAi(): Promise<GovernorState> {
  const { api, unwrap } = await getClient();
  const { data } = await api.post("/admin/governor/resume", {});
  return normalizeGovernorState(unwrap(data));
}
