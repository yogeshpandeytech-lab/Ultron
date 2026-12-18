export const MASKED_SECRET_PLACEHOLDER = "•••••••• (configured)";

export type McpTransport = "stdio" | "sse" | "streamable_http";
export type McpRiskLevel = "low" | "medium" | "high";

export interface McpServerConfig {
  id: string;
  name: string;
  transport: McpTransport;
  enabled: boolean;
  command?: string;
  args?: string[];
  env?: Record<string, string>;
  url?: string;
  headers?: Record<string, string>;
  timeout_seconds?: number;
  description?: string;
}

export interface McpToolInfo {
  server_id: string;
  name: string;
  description?: string;
  enabled: boolean;
  risk: McpRiskLevel;
  input_schema?: Record<string, unknown>;
}

export interface McpServerStatus {
  server_id: string;
  connected: boolean;
  status: "connected" | "disconnected" | "error" | "disabled" | "testing";
  latency_ms?: number | null;
  error?: string;
  tool_count?: number;
  last_checked?: string;
}

export interface McpOAuthChallenge {
  server_id: string;
  server_name: string;
  supported: boolean;
  auth_mode: "oauth" | "bearer_token" | "env_key";
  auth_url?: string;
  state?: string;
  auth_help_url?: string;
  hint?: string;
  env_key?: string;
}

export interface McpServersResponse {
  servers: McpServerConfig[];
  tools: McpToolInfo[];
  statuses: Record<string, McpServerStatus>;
  oauth?: McpOAuthChallenge;
}

export interface McpTestResponse {
  ok: boolean;
  server_id: string;
  latency_ms?: number | null;
  tools: McpToolInfo[];
  status?: McpServerStatus;
  error?: string;
}

export interface McpKeyValueRow {
  key: string;
  value: string;
  is_secret: boolean;
  dirty?: boolean;
  original_masked?: string;
}

export interface MacroStep {
  title?: string;
  action?: string;
  status?: string;
  strategy_used?: string;
  model_used?: string;
  reasoning?: string;
  parameters?: Record<string, unknown>;
}

export interface MacroRecord {
  id: string;
  name: string;
  goal: string;
  steps: MacroStep[];
  created_at?: string;
  updated_at?: string;
  run_count?: number;
}

export interface SaveMacroPayload {
  name: string;
  goal: string;
  steps: MacroStep[];
}

const SECRET_KEY_PATTERN = /(key|token|secret|password|passwd|auth|bearer|credential|private)/i;

export function isLikelySecretKey(key: string): boolean {
  return SECRET_KEY_PATTERN.test(key.trim());
}

export function isMaskedMcpSecret(value: string): boolean {
  const trimmed = value.trim();
  if (!trimmed) return false;
  if (trimmed === MASKED_SECRET_PLACEHOLDER) return true;
  if (trimmed === "[MASKED]" || trimmed === "***") return true;
  if (/^[•*]{4,}(\s*\(configured\))?$/i.test(trimmed)) return true;
  return trimmed.includes("••••") || trimmed.includes("****");
}

/**
 * Convert a server key/value map (env or headers) into editable UI rows,
 * preserving masked secret placeholders until the user explicitly edits them.
 */
export function createMcpKeyValueRows(map?: Record<string, string>): McpKeyValueRow[] {
  if (!map || typeof map !== "object") return [];
  return Object.entries(map).map(([key, rawVal]) => {
    const val = String(rawVal ?? "");
    const masked = isMaskedMcpSecret(val);
    return {
      key,
      value: masked ? "" : val,
      is_secret: masked || isLikelySecretKey(key),
      dirty: false,
      original_masked: masked ? val : undefined,
    };
  });
}

/**
 * Serialize UI key/value rows back into a record for PUT /api/v1/admin/mcp/servers.
 * Untouched masked secrets retain their original masked placeholder so the backend
 * preserves the stored secret without accidental overwrites.
 */
export function buildMcpSecretMap(rows: McpKeyValueRow[]): Record<string, string> {
  const out: Record<string, string> = {};
  for (const row of rows) {
    const k = row.key.trim();
    if (!k) continue;
    if (row.original_masked && !row.dirty) {
      out[k] = row.original_masked;
      continue;
    }
    if (row.original_masked && row.dirty && (!row.value.trim() || isMaskedMcpSecret(row.value))) {
      out[k] = row.original_masked;
      continue;
    }
    out[k] = row.value;
  }
  return out;
}

export function parseArgsString(raw: string): string[] {
  const trimmed = raw.trim();
  if (!trimmed) return [];
  const tokens: string[] = [];
  let current = "";
  let quote: '"' | "'" | null = null;
  for (let i = 0; i < trimmed.length; i += 1) {
    const ch = trimmed[i];
    if (quote) {
      if (ch === quote) {
        quote = null;
      } else {
        current += ch;
      }
    } else if (ch === '"' || ch === "'") {
      quote = ch;
    } else if (/\s/.test(ch)) {
      if (current) {
        tokens.push(current);
        current = "";
      }
    } else {
      current += ch;
    }
  }
  if (current) tokens.push(current);
  return tokens;
}

export function formatArgsString(args?: string[]): string {
  if (!Array.isArray(args) || args.length === 0) return "";
  return args.map((a) => (/\s/.test(a) ? `"${a}"` : a)).join(" ");
}

function normalizeRisk(raw: unknown): McpRiskLevel {
  const v = String(raw ?? "low").toLowerCase();
  if (v === "high" || v === "dangerous") return "high";
  if (v === "medium" || v === "sensitive") return "medium";
  return "low";
}

function normalizeTransport(raw: unknown): McpTransport {
  const v = String(raw ?? "stdio").toLowerCase();
  if (v === "sse") return "sse";
  if (v === "streamable_http" || v === "http") return "streamable_http";
  return "stdio";
}

export function normalizeMcpServer(raw: unknown): McpServerConfig {
  const obj = (raw ?? {}) as Record<string, unknown>;
  const id = String(obj.id ?? obj.server_id ?? obj.name ?? "").trim();
  const name = String(obj.name ?? id ?? "MCP Server").trim();
  const transport = normalizeTransport(obj.transport);
  const args = Array.isArray(obj.args) ? obj.args.map(String) : [];
  const env = obj.env && typeof obj.env === "object" ? (obj.env as Record<string, string>) : undefined;
  const headers = obj.headers && typeof obj.headers === "object" ? (obj.headers as Record<string, string>) : undefined;
  return {
    id: id || name.toLowerCase().replace(/[^a-z0-9_-]+/g, "-"),
    name,
    transport,
    enabled: obj.enabled !== false,
    command: typeof obj.command === "string" ? obj.command : undefined,
    args,
    env,
    url: typeof obj.url === "string" ? obj.url : undefined,
    headers,
    timeout_seconds: typeof obj.timeout_seconds === "number" ? obj.timeout_seconds : 30,
    description: typeof obj.description === "string" ? obj.description : undefined,
  };
}

export function normalizeMcpTool(raw: unknown, fallbackServerId = ""): McpToolInfo {
  const obj = (raw ?? {}) as Record<string, unknown>;
  return {
    server_id: String(obj.server_id ?? fallbackServerId),
    name: String(obj.name ?? obj.tool_name ?? ""),
    description: typeof obj.description === "string" ? obj.description : undefined,
    enabled: obj.enabled !== false,
    risk: normalizeRisk(obj.risk_tier ?? obj.risk ?? obj.risk_level),
    input_schema:
      obj.input_schema && typeof obj.input_schema === "object"
        ? (obj.input_schema as Record<string, unknown>)
        : undefined,
  };
}

export function normalizeMcpServersResponse(raw: unknown): McpServersResponse {
  const obj = (raw ?? {}) as Record<string, unknown>;
  const rawServers = Array.isArray(obj.servers) ? obj.servers : [];
  const servers = rawServers.map(normalizeMcpServer);

  const rawTools = Array.isArray(obj.tools) ? obj.tools : [];
  const tools = rawTools.map((t) => normalizeMcpTool(t)).filter((t) => t.name.length > 0);

  const statuses: Record<string, McpServerStatus> = {};
  if (Array.isArray(obj.statuses)) {
    for (const s of obj.statuses) {
      const rec = (s ?? {}) as Record<string, unknown>;
      const sid = String(rec.server_id ?? rec.id ?? "");
      if (!sid) continue;
      statuses[sid] = normalizeServerStatus(rec, sid);
    }
  } else if (obj.statuses && typeof obj.statuses === "object") {
    for (const [sid, val] of Object.entries(obj.statuses as Record<string, unknown>)) {
      statuses[sid] = normalizeServerStatus((val ?? {}) as Record<string, unknown>, sid);
    }
  }

  const rawOauth = obj.oauth && typeof obj.oauth === "object" ? (obj.oauth as McpOAuthChallenge) : undefined;
  return { servers, tools, statuses, oauth: rawOauth };
}

function normalizeServerStatus(rec: Record<string, unknown>, serverId: string): McpServerStatus {
  const connected = Boolean(rec.connected);
  const hasError = typeof rec.error === "string" && rec.error.trim().length > 0;
  const rawStatus = String(
    rec.status ?? (connected ? "connected" : hasError ? "error" : "disconnected"),
  ).toLowerCase();
  const status: McpServerStatus["status"] =
    rawStatus === "connected" ||
    rawStatus === "disconnected" ||
    rawStatus === "error" ||
    rawStatus === "disabled" ||
    rawStatus === "testing"
      ? rawStatus
      : connected
        ? "connected"
        : "disconnected";
  const lastChecked =
    typeof rec.last_checked === "string"
      ? rec.last_checked
      : typeof rec.last_checked_at === "number"
        ? new Date(rec.last_checked_at * 1000).toISOString()
        : undefined;
  return {
    server_id: serverId,
    connected,
    status,
    latency_ms: typeof rec.latency_ms === "number" ? rec.latency_ms : null,
    error: typeof rec.error === "string" ? rec.error : undefined,
    tool_count: typeof rec.tool_count === "number" ? rec.tool_count : undefined,
    last_checked: lastChecked,
  };
}

export function upsertMcpServer(servers: McpServerConfig[], server: McpServerConfig): McpServerConfig[] {
  const idx = servers.findIndex((s) => s.id === server.id);
  if (idx >= 0) {
    return servers.map((s, i) => (i === idx ? server : s));
  }
  return [...servers, server];
}

export function removeMcpServer(servers: McpServerConfig[], serverId: string): McpServerConfig[] {
  return servers.filter((s) => s.id !== serverId);
}

export function toggleMcpToolInList(
  tools: McpToolInfo[],
  serverId: string,
  toolName: string,
  enabled: boolean,
): McpToolInfo[] {
  return tools.map((t) => (t.server_id === serverId && t.name === toolName ? { ...t, enabled } : t));
}

export function normalizeMacroRecord(raw: unknown): MacroRecord {
  const outer = (raw ?? {}) as Record<string, unknown>;
  const obj =
    outer.macro && typeof outer.macro === "object"
      ? (outer.macro as Record<string, unknown>)
      : outer;
  return {
    id: String(obj.id ?? obj.macro_id ?? ""),
    // The backend stores a macro as a workflow: intent_trigger / description / segments_template.
    name: String(obj.name ?? obj.intent_trigger ?? "Untitled Macro"),
    goal: String(obj.goal ?? obj.description ?? ""),
    steps: (Array.isArray(obj.steps) ? obj.steps : Array.isArray(obj.segments_template) ? obj.segments_template : []) as MacroStep[],
    created_at: typeof obj.created_at === "string" ? obj.created_at : undefined,
    updated_at: typeof obj.updated_at === "string" ? obj.updated_at : undefined,
    run_count:
      typeof obj.run_count === "number" ? obj.run_count : typeof obj.execution_count === "number" ? obj.execution_count : undefined,
  };
}

export function normalizeMacrosResponse(raw: unknown): MacroRecord[] {
  if (Array.isArray(raw)) {
    return raw.map(normalizeMacroRecord).filter((m) => m.id.length > 0 || m.goal.length > 0);
  }
  const obj = (raw ?? {}) as Record<string, unknown>;
  const list = Array.isArray(obj.macros) ? obj.macros : Array.isArray(obj.items) ? obj.items : [];
  return list
    // Built-in workflows need a question to work on, so they cannot be replayed or deleted as saved macros.
    .filter((m) => (m as { owner_id?: unknown } | null)?.owner_id !== "system")
    .map(normalizeMacroRecord)
    .filter((m) => m.id.length > 0 || m.goal.length > 0);
}

export function canSaveTaskAsMacro(status: string, goal: string, steps: unknown[]): boolean {
  return status === "done" && goal.trim().length > 0 && Array.isArray(steps) && steps.length >= 2;
}

export function buildMacroPayloadFromTask(name: string, goal: string, steps: MacroStep[]): SaveMacroPayload {
  const cleanName = name.trim();
  const cleanGoal = goal.trim();
  if (!cleanName) throw new Error("Macro name is required.");
  if (!cleanGoal) throw new Error("Macro goal is required.");
  return {
    name: cleanName,
    goal: cleanGoal,
    steps: Array.isArray(steps) ? steps.map((s) => ({ ...s })) : [],
  };
}

export function defaultMacroNameFromGoal(goal: string): string {
  const clean = goal.trim().replace(/\s+/g, " ");
  if (!clean) return "New Macro";
  return clean.length > 42 ? `${clean.slice(0, 39)}...` : clean;
}

// Lazy client loader keeps pure helpers importable in Node `--experimental-strip-types`.
async function getClient() {
  return import("./client");
}

export async function getMcpServers(): Promise<McpServersResponse> {
  const { api, unwrap } = await getClient();
  const { data } = await api.get("/admin/mcp/servers");
  return normalizeMcpServersResponse(unwrap(data));
}

export async function saveMcpServers(servers: McpServerConfig[]): Promise<McpServersResponse> {
  const { api, unwrap } = await getClient();
  const { data } = await api.put("/admin/mcp/servers", { servers }, { timeout: 65_000 });
  return normalizeMcpServersResponse(unwrap(data));
}

export async function testMcpServer(serverId: string): Promise<McpTestResponse> {
  const { api, unwrap } = await getClient();
  const { data } = await api.post(`/admin/mcp/servers/${encodeURIComponent(serverId)}/test`, undefined, {
    timeout: 65_000,
  });
  const res = unwrap<Record<string, unknown>>(data) ?? {};
  const tools = Array.isArray(res.tools) ? res.tools.map((t) => normalizeMcpTool(t, serverId)) : [];
  return {
    ok: typeof res.ok === "boolean" ? res.ok : Boolean(res.connected ?? res.success),
    server_id: String(res.server_id ?? serverId),
    latency_ms: typeof res.latency_ms === "number" ? res.latency_ms : null,
    tools,
    status: res.status && typeof res.status === "object" ? normalizeServerStatus(res.status as Record<string, unknown>, serverId) : undefined,
    error: typeof res.error === "string" ? res.error : typeof res.detail === "string" ? res.detail : undefined,
  };
}

export async function toggleMcpTool(
  serverId: string,
  toolName: string,
  enabled: boolean,
): Promise<{ server_id: string; tool_name: string; enabled: boolean }> {
  const { api, unwrap } = await getClient();
  const { data } = await api.post(
    `/admin/mcp/servers/${encodeURIComponent(serverId)}/tools/${encodeURIComponent(toolName)}/toggle`,
    { enabled },
  );
  const res = unwrap<Record<string, unknown>>(data) ?? {};
  return {
    server_id: String(res.server_id ?? serverId),
    tool_name: String(res.tool_name ?? toolName),
    enabled: typeof res.enabled === "boolean" ? res.enabled : enabled,
  };
}

export interface McpPreset {
  id: string;
  label: string;
  scope: "local" | "global";
  transport: McpTransport;
  command?: string;
  args?: string[];
  url?: string;
  description: string;
}

export const MCP_PRESETS: McpPreset[] = [
  {
    id: "filesystem",
    label: "Local Filesystem",
    scope: "local",
    transport: "stdio",
    command: "npx",
    args: ["-y", "@modelcontextprotocol/server-filesystem", "c:\\Users\\hp\\Desktop\\ultron"],
    description: "Read/write/list workspace files locally",
  },
  {
    id: "memory",
    label: "Knowledge Graph Memory",
    scope: "local",
    transport: "stdio",
    command: "npx",
    args: ["-y", "@modelcontextprotocol/server-memory"],
    description: "Persistent local entity/relation memory",
  },
  {
    id: "sequential-thinking",
    label: "Sequential Thinking",
    scope: "local",
    transport: "stdio",
    command: "npx",
    args: ["-y", "@modelcontextprotocol/server-sequential-thinking"],
    description: "Structured multi-step reasoning tool",
  },
  {
    id: "fetch-web",
    label: "Web Fetch (Internet)",
    scope: "global",
    transport: "stdio",
    command: "uvx",
    args: ["mcp-server-fetch"],
    description: "Fetch & extract live webpages/APIs from the internet",
  },
  {
    id: "brave-search",
    label: "Brave Web Search (Internet)",
    scope: "global",
    transport: "stdio",
    command: "npx",
    args: ["-y", "@modelcontextprotocol/server-brave-search"],
    description: "Global internet search (requires BRAVE_API_KEY env)",
  },
  {
    id: "github-remote",
    label: "GitHub Remote MCP (Internet)",
    scope: "global",
    transport: "streamable_http",
    url: "https://api.githubcopilot.com/mcp/",
    description: "Remote GitHub MCP via Streamable HTTP (add Authorization Bearer header)",
  },
];

export interface McpMarketplaceItem {
  id: string;
  name: string;
  scope: "local" | "global";
  source: string;
  transport: McpTransport;
  command?: string;
  args?: string[];
  url?: string;
  website_url?: string;
  description: string;
  installed?: boolean;
}

export async function searchMcpMarketplace(
  q = "",
  scope: "all" | "global" | "local" = "all",
): Promise<{ items: McpMarketplaceItem[]; registry_online: boolean }> {
  const { api, unwrap } = await getClient();
  const { data } = await api.get("/admin/mcp/marketplace", { params: { q, scope } });
  const res = unwrap<{ items?: McpMarketplaceItem[]; registry_online?: boolean }>(data) ?? {};
  return {
    items: Array.isArray(res.items) ? res.items : [],
    registry_online: Boolean(res.registry_online),
  };
}

export async function connectMarketplaceServer(item: McpMarketplaceItem): Promise<McpServersResponse> {
  const { api, unwrap } = await getClient();
  const payload: McpServerConfig = {
    id: item.id,
    name: item.name,
    transport: item.transport,
    enabled: true,
    command: item.command,
    args: item.args ?? [],
    url: item.url,
    timeout_seconds: 30,
  };
  const { data } = await api.post("/admin/mcp/marketplace/connect", payload, { timeout: 65_000 });
  return normalizeMcpServersResponse(unwrap(data));
}

export async function importClaudeMcpJson(configJson: string): Promise<McpServersResponse> {
  const { api, unwrap } = await getClient();
  const { data } = await api.post("/admin/mcp/import-json", { config_json: configJson }, { timeout: 65_000 });
  return normalizeMcpServersResponse(unwrap(data));
}

export async function startMcpOAuth(serverId: string): Promise<McpOAuthChallenge> {
  const { api, unwrap } = await getClient();
  const { data } = await api.post(`/admin/mcp/servers/${encodeURIComponent(serverId)}/oauth/start`, undefined, {
    timeout: 15_000,
  });
  return unwrap<McpOAuthChallenge>(data);
}

export async function authorizeMcpServer(
  serverId: string,
  payload: { token?: string; header_name?: string; prefix?: string; env?: Record<string, string> },
): Promise<McpServersResponse> {
  const { api, unwrap } = await getClient();
  const { data } = await api.post(`/admin/mcp/servers/${encodeURIComponent(serverId)}/authorize`, payload, {
    timeout: 65_000,
  });
  return normalizeMcpServersResponse(unwrap(data));
}

export async function getMacros(): Promise<MacroRecord[]> {
  const { api, unwrap } = await getClient();
  const { data } = await api.get("/nexus/macros");
  return normalizeMacrosResponse(unwrap(data));
}

export async function saveMacro(payload: SaveMacroPayload): Promise<MacroRecord> {
  const { api, unwrap } = await getClient();
  const { data } = await api.post("/nexus/macros", payload);
  return normalizeMacroRecord(unwrap(data));
}

export async function deleteMacro(macroId: string): Promise<void> {
  const { api } = await getClient();
  await api.delete(`/nexus/macros/${encodeURIComponent(macroId)}`);
}

export type AppNotesMap = Record<string, string[]>;

export function normalizeAppNotesResponse(raw: unknown): AppNotesMap {
  if (!raw || typeof raw !== "object") return {};
  const obj = raw as { apps?: unknown };
  const source = obj.apps && typeof obj.apps === "object" ? (obj.apps as Record<string, unknown>) : (raw as Record<string, unknown>);
  const out: AppNotesMap = {};
  for (const [k, v] of Object.entries(source)) {
    const key = String(k).trim();
    if (!key || !Array.isArray(v)) continue;
    const notes = v.map((item) => String(item).trim()).filter(Boolean);
    if (notes.length > 0) out[key] = notes;
  }
  return out;
}

export async function getAppNotes(): Promise<AppNotesMap> {
  const { api, unwrap } = await getClient();
  const { data } = await api.get("/nexus/app-notes");
  return normalizeAppNotesResponse(unwrap(data));
}

export async function addAppNote(
  app: string,
  note: string,
): Promise<{ app: string; key: string; notes: string[] }> {
  const { api, unwrap } = await getClient();
  const { data } = await api.post("/nexus/app-notes", { app, note });
  const u = unwrap<{ app?: string; key?: string; notes?: unknown }>(data);
  return {
    app: String(u?.app ?? app),
    key: String(u?.key ?? app).trim(),
    notes: Array.isArray(u?.notes) ? u.notes.map((x) => String(x)) : [],
  };
}

export async function deleteAppNote(appName: string): Promise<void> {
  const { api } = await getClient();
  await api.delete(`/nexus/app-notes/${encodeURIComponent(appName)}`);
}
