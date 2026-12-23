export const MODEL_PIPELINES = [
  { key: "chat", label: "Chat" },
  { key: "planner", label: "Planner & Tools" },
  { key: "vision", label: "Vision" },
  { key: "stt", label: "Speech-to-Text (STT)" },
  { key: "tts", label: "Text-to-Speech (TTS)" },
  { key: "embeddings", label: "Embeddings" },
] as const;

export type ModelPipelineKey = (typeof MODEL_PIPELINES)[number]["key"];

export const ENV_CATEGORIES = [
  "All",
  "LLM & Vision",
  "Ollama",
  "Speech",
  "RAG & Vector",
  "Database & Redis",
  "Security",
  "Email",
  "General",
  "Custom",
] as const;

export const KNOWN_MODEL_PROVIDERS = [
  "freeLLMModels",
  "ollama",
  "groq",
  "gemini",
  "openai",
  "openai_compatible",
  "qwen3_asr",
  "parakeet",
  "faster_whisper",
  "groq_whisper",
  "qwen3_tts",
  "supertonic",
  "fish_speech",
  "kokoro",
  "edge_tts",
  "deepgram",
  "elevenlabs",
  "bge_m3",
  "dummy",
] as const;

export const MASKED_SECRET_PLACEHOLDER = "•••••••• (configured)";

export interface ModelEntry {
  id?: string;
  provider: string;
  model: string;
  enabled: boolean;
  priority: number;
  timeout_seconds?: number;
  base_url?: string;
  api_key_env?: string;
  local?: boolean;
  capabilities?: string[];
  notes?: string;
}

export type ModelEntryInput = Omit<ModelEntry, "priority"> & { priority?: number };

export type ModelPipelinesConfig = Record<ModelPipelineKey, ModelEntry[]>;

export interface ModelsConfigPayload {
  pipelines: ModelPipelinesConfig;
  updated_at?: string;
  source?: string;
}

export interface DiscoveredModel {
  name: string;
  provider: string;
  size?: string | number;
  family?: string;
  parameter_size?: string;
  capabilities: string[];
  modified_at?: string;
}

export interface CloudProviderCatalogEntry {
  is_configured: boolean;
  is_local?: boolean;
  gateway_online?: boolean;
  base_url?: string;
  api_key_env?: string;
  error?: string;
  models: Record<string, string[]>;
}

export interface EngineWarmupItem {
  id: string;
  stage: string;
  title: string;
  provider: string;
  model: string;
  is_local?: boolean;
  status: "pending" | "warming" | "ready" | "skipped" | "failed" | "degraded";
  latency_ms?: number | null;
  detail?: string;
}

export interface EngineWarmupSnapshot {
  status: "idle" | "warming" | "ready" | "degraded";
  started_at?: string | null;
  finished_at?: string | null;
  current_engine_id?: string | null;
  progress_pct: number;
  summary: {
    total: number;
    ready: number;
    warming: number;
    pending: number;
    skipped: number;
    failed: number;
  };
  engines: EngineWarmupItem[];
}

export interface DiscoverModelsResponse {
  reachable: boolean;
  host?: string;
  models: DiscoveredModel[];
  error?: string;
  cloud_providers?: Record<string, CloudProviderCatalogEntry>;
  supported_providers?: Record<string, string[]>;
}

export interface ModelTestRequest {
  pipeline?: ModelPipelineKey;
  provider: string;
  model: string;
  base_url?: string;
  api_key_env?: string;
  timeout_seconds?: number;
}

export interface ModelTestResult {
  ok: boolean;
  latency_ms?: number | null;
  provider?: string;
  model?: string;
  reply_preview?: string;
  error?: string;
}

export interface EnvEntry {
  key: string;
  value: string;
  description?: string;
  category: string;
  is_secret: boolean;
  is_configured?: boolean;
  default_value?: string;
  requires_restart?: boolean;
}

export interface EnvConfigResponse {
  entries: EnvEntry[];
  env_path?: string;
  masked_placeholder?: string;
  localhost_only?: boolean;
}

export interface EnvDraftItem {
  key: string;
  value: string;
  initial_value: string;
  is_secret: boolean;
  is_configured?: boolean;
  dirty?: boolean;
  allow_clear?: boolean;
  is_new?: boolean;
  /** Added by the user (not a built-in setting), so it can be deleted from .env. */
  is_custom?: boolean;
  description?: string;
  category: string;
  default_value?: string;
  requires_restart?: boolean;
}

export interface EnvSaveResponse {
  updated_keys: string[];
  reloaded?: boolean;
  requires_restart_keys?: string[];
  warnings?: string[];
  message?: string;
  entries?: EnvEntry[];
}

const LOCAL_PROVIDERS = new Set([
  "ollama",
  "faster_whisper",
  "kokoro",
  "supertonic",
  "bge_m3",
  "local",
  "huggingface_local",
]);

function isLoopbackUrl(url?: string): boolean {
  if (!url) return false;
  try {
    const parsed = new URL(url);
    return ["127.0.0.1", "localhost", "::1", "[::1]"].includes(parsed.hostname.toLowerCase());
  } catch {
    return /^https?:\/\/(127\.0\.0\.1|localhost|\[::1\])/i.test(url.trim());
  }
}

/** Determines whether a model entry runs locally (0 cloud egress) vs in the cloud. */
export function isLocalProvider(entry: Pick<ModelEntry, "provider" | "base_url" | "local">): boolean {
  if (typeof entry.local === "boolean") return entry.local;
  const provider = (entry.provider || "").trim().toLowerCase();
  if (LOCAL_PROVIDERS.has(provider)) return true;
  if (provider === "openai_compatible") return isLoopbackUrl(entry.base_url);
  return false;
}

function makeEntryKey(entry: Pick<ModelEntry, "provider" | "model" | "base_url">): string {
  return `${entry.provider.trim().toLowerCase()}::${entry.model.trim()}::${(entry.base_url ?? "").trim().toLowerCase()}`;
}

export function normalizeModelEntry(entry: Partial<ModelEntry> & { provider?: string; model?: string }, index: number): ModelEntry {
  const provider = String(entry.provider ?? "").trim();
  const model = String(entry.model ?? "").trim();
  const baseUrl = entry.base_url ? String(entry.base_url).trim() : undefined;
  const apiKeyEnv = entry.api_key_env ? String(entry.api_key_env).trim() : undefined;
  const timeout =
    typeof entry.timeout_seconds === "number" && Number.isFinite(entry.timeout_seconds) && entry.timeout_seconds > 0
      ? entry.timeout_seconds
      : undefined;

  return {
    id: entry.id || `${provider || "model"}-${model || index}-${index + 1}`,
    provider,
    model,
    enabled: entry.enabled ?? true,
    priority: index + 1,
    ...(timeout !== undefined ? { timeout_seconds: timeout } : {}),
    ...(baseUrl ? { base_url: baseUrl } : {}),
    ...(apiKeyEnv ? { api_key_env: apiKeyEnv } : {}),
    local: isLocalProvider({ provider, base_url: baseUrl, local: entry.local }),
    ...(Array.isArray(entry.capabilities) ? { capabilities: [...entry.capabilities] } : {}),
    ...(entry.notes ? { notes: entry.notes } : {}),
  };
}

/** Returns a fresh chain with 1-based sequential `priority` values (`1, 2, 3, ...`). */
export function normalizePriorityChain(chain: readonly Partial<ModelEntry>[]): ModelEntry[] {
  return chain.map((item, idx) => normalizeModelEntry(item, idx));
}

/** Moves an item one slot higher in priority (`index -> index - 1`). */
export function moveUp(chain: readonly ModelEntry[], index: number): ModelEntry[] {
  if (index <= 0 || index >= chain.length) return normalizePriorityChain(chain);
  const next = [...chain];
  [next[index - 1], next[index]] = [next[index], next[index - 1]];
  return normalizePriorityChain(next);
}

/** Moves an item one slot lower in priority (`index -> index + 1`). */
export function moveDown(chain: readonly ModelEntry[], index: number): ModelEntry[] {
  if (index < 0 || index >= chain.length - 1) return normalizePriorityChain(chain);
  const next = [...chain];
  [next[index], next[index + 1]] = [next[index + 1], next[index]];
  return normalizePriorityChain(next);
}

/** Toggles `enabled` for the entry at `index`. */
export function toggleEnabled(chain: readonly ModelEntry[], index: number): ModelEntry[] {
  if (index < 0 || index >= chain.length) return normalizePriorityChain(chain);
  const next = chain.map((item, i) => (i === index ? { ...item, enabled: !item.enabled } : item));
  return normalizePriorityChain(next);
}

/** Updates fields on a single entry without mutating the source array. */
export function updateEntry(chain: readonly ModelEntry[], index: number, patch: Partial<ModelEntry>): ModelEntry[] {
  if (index < 0 || index >= chain.length) return normalizePriorityChain(chain);
  const next = chain.map((item, i) => (i === index ? { ...item, ...patch } : item));
  return normalizePriorityChain(next);
}

/**
 * Adds a model or custom OpenAI-compatible endpoint into the priority chain.
 * If an identical `(provider, model, base_url)` entry already exists, updates it in place
 * (and moves it if `insertAtIndex` is specified).
 */
export function addCustomEntry(
  chain: readonly ModelEntry[],
  entry: ModelEntryInput,
  insertAtIndex?: number,
): ModelEntry[] {
  const provider = String(entry.provider ?? "").trim();
  const model = String(entry.model ?? "").trim();
  if (!provider) throw new Error("Provider is required");
  if (!model) throw new Error("Model identifier is required");

  const normalizedInput: ModelEntry = normalizeModelEntry(
    {
      ...entry,
      provider,
      model,
      enabled: entry.enabled ?? true,
    },
    chain.length,
  );

  const key = makeEntryKey(normalizedInput);
  const existingIdx = chain.findIndex((item) => makeEntryKey(item) === key);
  const next = [...chain];

  if (existingIdx >= 0) {
    const merged: ModelEntry = {
      ...next[existingIdx],
      ...normalizedInput,
      id: next[existingIdx].id || normalizedInput.id,
    };
    if (typeof insertAtIndex === "number") {
      next.splice(existingIdx, 1);
      const target = Math.max(0, Math.min(next.length, insertAtIndex));
      next.splice(target, 0, merged);
    } else {
      next[existingIdx] = merged;
    }
    return normalizePriorityChain(next);
  }

  const target =
    typeof insertAtIndex === "number" ? Math.max(0, Math.min(next.length, insertAtIndex)) : next.length;
  next.splice(target, 0, normalizedInput);
  return normalizePriorityChain(next);
}

/** Removes the entry at `index` and renumbers remaining priorities `1..N`. */
export function removeEntry(chain: readonly ModelEntry[], index: number): ModelEntry[] {
  if (index < 0 || index >= chain.length) return normalizePriorityChain(chain);
  const next = chain.filter((_, i) => i !== index);
  return normalizePriorityChain(next);
}

/** Returns true if a string looks like a server-masked secret placeholder rather than a real value. */
export function isMaskedSecretValue(value: string): boolean {
  const trimmed = value.trim();
  if (!trimmed) return false;
  if (trimmed === MASKED_SECRET_PLACEHOLDER || trimmed === "__MASKED__") return true;
  if (trimmed.includes("(configured)") && /^[•*●\s]+/.test(trimmed)) return true;
  return /^[•*●]{4,}$/.test(trimmed);
}

/** Creates UI draft items from `.env` entries while keeping configured secrets unpopulated. */
export function createEnvDrafts(entries: readonly EnvEntry[]): EnvDraftItem[] {
  return entries.map((entry) => {
    const configured =
      typeof entry.is_configured === "boolean"
        ? entry.is_configured
        : Boolean(entry.is_secret && entry.value && entry.value.trim().length > 0);
    return {
      key: entry.key,
      value: entry.is_secret ? "" : entry.value ?? "",
      initial_value: entry.is_secret ? "" : entry.value ?? "",
      is_secret: Boolean(entry.is_secret),
      is_configured: configured,
      dirty: false,
      allow_clear: false,
      is_new: false,
      is_custom: Boolean((entry as { is_custom?: boolean }).is_custom),
      description: entry.description,
      category: entry.category || "Other",
      default_value: entry.default_value,
      requires_restart: entry.requires_restart,
    };
  });
}

export interface EnvPatchCandidate {
  key: string;
  value: string;
  initial_value?: string;
  is_secret: boolean;
  is_configured?: boolean;
  dirty?: boolean;
  allow_clear?: boolean;
  is_new?: boolean;
}

/**
 * Sanitizes `.env` edits into a minimal patch map, strictly omitting untouched
 * or masked-placeholder secrets so existing credentials are never wiped.
 */
export function prepareEnvPatch(items: readonly EnvPatchCandidate[]): {
  updates: Record<string, string>;
  clear_keys: string[];
  omittedMaskedKeys: string[];
} {
  const updates: Record<string, string> = {};
  const clear_keys: string[] = [];
  const omittedMaskedKeys: string[] = [];

  for (const item of items) {
    const key = item.key.trim();
    if (!key) continue;

    if (item.is_secret) {
      const value = item.value ?? "";
      if (!item.dirty && !item.is_new) {
        omittedMaskedKeys.push(key);
        continue;
      }
      if (isMaskedSecretValue(value)) {
        omittedMaskedKeys.push(key);
        continue;
      }
      if (value === "" && item.allow_clear) {
        clear_keys.push(key);
        continue;
      }
      if (value === "" && item.is_configured && !item.allow_clear) {
        omittedMaskedKeys.push(key);
        continue;
      }
      if (value === "" && !item.is_configured && !item.allow_clear && !item.is_new) {
        omittedMaskedKeys.push(key);
        continue;
      }
      updates[key] = value;
      continue;
    }

    const initial = item.initial_value ?? "";
    if (item.dirty || item.is_new || item.value !== initial) {
      updates[key] = item.value;
    }
  }

  return { updates, clear_keys, omittedMaskedKeys };
}

/** Convenience wrapper returning only the sanitized `{ KEY: VALUE }` update dictionary. */
export function buildEnvPatchPayload(items: readonly EnvPatchCandidate[]): Record<string, string> {
  return prepareEnvPatch(items).updates;
}

/** Filters `.env` entries by search query and category pill. */
export function filterEnvEntries<T extends { key: string; description?: string; category: string }>(
  entries: readonly T[],
  query: string,
  category: string,
): T[] {
  const q = query.trim().toLowerCase();
  const cat = category.trim();
  return entries.filter((item) => {
    if (cat && cat !== "All" && item.category !== cat) return false;
    if (!q) return true;
    return (
      item.key.toLowerCase().includes(q) ||
      (item.description ?? "").toLowerCase().includes(q) ||
      item.category.toLowerCase().includes(q)
    );
  });
}

export function createEmptyPipelinesConfig(): ModelPipelinesConfig {
  return {
    chat: [],
    planner: [],
    vision: [],
    stt: [],
    tts: [],
    embeddings: [],
  };
}

export function normalizeModelsConfigResponse(raw: unknown): ModelsConfigPayload {
  const obj = (raw ?? {}) as Record<string, unknown>;
  const sourcePipelines = ((obj.pipelines && typeof obj.pipelines === "object" ? obj.pipelines : obj) ??
    {}) as Record<string, unknown>;

  const pipelines = createEmptyPipelinesConfig();
  for (const { key } of MODEL_PIPELINES) {
    const candidate =
      sourcePipelines[key] ??
      (key === "planner" ? sourcePipelines["planner_tools"] : undefined) ??
      [];
    pipelines[key] = Array.isArray(candidate) ? normalizePriorityChain(candidate as Partial<ModelEntry>[]) : [];
  }

  return {
    pipelines,
    updated_at: typeof obj.updated_at === "string" ? obj.updated_at : undefined,
    source: typeof obj.source === "string" ? obj.source : undefined,
  };
}

export function normalizeDiscoverResponse(raw: unknown): DiscoverModelsResponse {
  if (Array.isArray(raw)) {
    return {
      reachable: true,
      models: raw.map(normalizeDiscoveredModel),
    };
  }
  const obj = (raw ?? {}) as Record<string, unknown>;
  const list = Array.isArray(obj.models)
    ? obj.models
    : Array.isArray(obj.ollama_models)
      ? obj.ollama_models
      : [];
  const reachable =
    typeof obj.reachable === "boolean"
      ? obj.reachable
      : typeof obj.ollama_reachable === "boolean"
        ? obj.ollama_reachable
        : list.length > 0 || !obj.error;

  const cloudProviders: Record<string, CloudProviderCatalogEntry> = {};
  if (obj.cloud_providers && typeof obj.cloud_providers === "object") {
    for (const [prov, info] of Object.entries(obj.cloud_providers as Record<string, unknown>)) {
      const rec = (info ?? {}) as Record<string, unknown>;
      const rawModels = (rec.models ?? {}) as Record<string, unknown>;
      const modelsByPipeline: Record<string, string[]> = {};
      for (const [pipe, arr] of Object.entries(rawModels)) {
        if (Array.isArray(arr)) {
          modelsByPipeline[pipe] = arr.map(String).filter(Boolean);
        }
      }
      cloudProviders[prov] = {
        is_configured: Boolean(rec.is_configured),
        is_local: typeof rec.is_local === "boolean" ? rec.is_local : undefined,
        gateway_online: typeof rec.gateway_online === "boolean" ? rec.gateway_online : undefined,
        base_url: typeof rec.base_url === "string" ? rec.base_url : undefined,
        api_key_env: typeof rec.api_key_env === "string" ? rec.api_key_env : undefined,
        error: typeof rec.error === "string" ? rec.error : undefined,
        models: modelsByPipeline,
      };
    }
  }

  const supportedProviders: Record<string, string[]> = {};
  if (obj.supported_providers && typeof obj.supported_providers === "object") {
    for (const [pipe, arr] of Object.entries(obj.supported_providers as Record<string, unknown>)) {
      if (Array.isArray(arr)) {
        supportedProviders[pipe] = arr.map(String).filter(Boolean);
      }
    }
  }

  return {
    reachable,
    host: typeof obj.host === "string" ? obj.host : undefined,
    models: list.map(normalizeDiscoveredModel),
    error: typeof obj.error === "string" ? obj.error : undefined,
    cloud_providers: cloudProviders,
    supported_providers: supportedProviders,
  };
}

const FALLBACK_PIPELINE_PROVIDERS: Record<ModelPipelineKey, string[]> = {
  chat: ["freeLLMModels", "ollama", "groq", "gemini", "openai", "openai_compatible", "dummy"],
  planner: ["freeLLMModels", "ollama", "groq", "gemini", "openai", "openai_compatible", "dummy"],
  vision: ["freeLLMModels", "ollama", "gemini", "groq", "openai", "openai_compatible"],
  stt: ["qwen3_asr", "parakeet", "faster_whisper", "groq_whisper", "deepgram", "elevenlabs", "gemini"],
  tts: ["supertonic", "qwen3_tts", "fish_speech", "kokoro", "edge_tts", "elevenlabs", "deepgram", "gemini"],
  embeddings: ["bge_m3"],
};

const CURATED_PROVIDER_MODELS: Record<string, Partial<Record<ModelPipelineKey, string[]>>> = {
  freellmmodels: {
    chat: ["auto"],
    planner: ["auto"],
    vision: ["auto"],
  },
  groq: {
    chat: ["openai/gpt-oss-120b", "llama-3.3-70b-versatile", "llama-3.1-8b-instant"],
    planner: ["openai/gpt-oss-120b", "llama-3.3-70b-versatile"],
    vision: ["qwen/qwen3.8-27b", "meta-llama/llama-4-scout-17b-16e-instruct"],
    stt: ["whisper-large-v3-turbo", "whisper-large-v3", "distil-whisper-large-v3-en"],
  },
  groq_whisper: {
    stt: ["whisper-large-v3-turbo", "whisper-large-v3", "distil-whisper-large-v3-en"],
  },
  qwen3_asr: {
    stt: ["Qwen/Qwen3-ASR-1.7B", "Qwen/Qwen3-ASR-0.6B", "qwen3-asr-flash", "qwen3-asr-flash-realtime"],
  },
  parakeet: {
    stt: ["nvidia/parakeet-tdt-0.6b-v3", "nvidia/parakeet-tdt-0.6b-v2"],
  },
  supertonic: {
    tts: [
      "supertonic-3",
      "supertonic-3/M1",
      "supertonic-3/F1",
      "supertonic-3/M2",
      "supertonic-3/F2",
      "supertonic-3/M3",
      "supertonic-3/F3",
    ],
  },
  qwen3_tts: {
    tts: ["Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice", "Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice", "qwen3-tts-flash"],
  },
  fish_speech: {
    tts: ["fish-speech-1.5", "openaudio-s1"],
  },
  gemini: {
    chat: ["gemini-3-flash-preview", "gemini-2.5-flash", "gemini-2.5-pro"],
    planner: ["gemini-3-flash-preview", "gemini-2.5-flash", "gemini-2.5-pro"],
    vision: ["gemini-3-flash-preview", "gemini-2.5-flash"],
    stt: ["gemini-2.5-flash", "gemini-3-flash-preview", "gemini-2.5-pro"],
    tts: ["gemini-2.5-flash-preview-tts", "gemini-2.5-pro-preview-tts"],
  },
  openai: {
    chat: ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini", "gpt-3.5-turbo"],
    planner: ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini"],
    vision: ["gpt-4o-mini", "gpt-4o"],
  },
  deepgram: {
    stt: ["nova-3", "nova-2", "nova-2-general", "nova-2-meeting", "enhanced", "base"],
    tts: ["aura-2-thalia-en", "aura-2-apollo-en", "aura-asteria-en", "aura-luna-en", "aura-orion-en", "aura-zeus-en"],
  },
  elevenlabs: {
    stt: ["scribe_v1", "scribe_v2"],
    tts: ["eleven_multilingual_v2", "eleven_flash_v2_5", "eleven_turbo_v2_5", "eleven_monolingual_v1"],
  },
  faster_whisper: {
    stt: ["tiny", "base", "small", "medium", "large-v3", "large-v3-turbo"],
  },
  kokoro: {
    tts: ["kokoro-82m"],
  },
  edge_tts: {
    tts: ["en-IN-PrabhatNeural", "hi-IN-MadhurNeural", "en-US-JennyNeural", "hi-IN-SwaraNeural", "en-IN-NeerjaNeural", "en-US-GuyNeural", "en-GB-SoniaNeural"],
  },
  bge_m3: {
    embeddings: ["BAAI/bge-m3"],
  },
};

export function getProvidersForPipeline(
  pipeline: ModelPipelineKey,
  discovered?: DiscoverModelsResponse | null,
): string[] {
  const fromServer = discovered?.supported_providers?.[pipeline];
  if (Array.isArray(fromServer) && fromServer.length > 0) return fromServer;
  return FALLBACK_PIPELINE_PROVIDERS[pipeline] ?? [...KNOWN_MODEL_PROVIDERS];
}

export function getLiveModelOptions(
  discovered: DiscoverModelsResponse | null | undefined,
  provider: string,
  pipeline: ModelPipelineKey,
): string[] {
  const norm = provider.trim().toLowerCase();
  const seen = new Set<string>();
  const out: string[] = [];
  const push = (id: string) => {
    const clean = id.trim();
    if (clean && !seen.has(clean)) {
      seen.add(clean);
      out.push(clean);
    }
  };

  if (norm === "ollama" && discovered?.models) {
    for (const m of discovered.models) {
      if (pipeline === "vision" && m.capabilities.length > 0 && !m.capabilities.includes("vision")) {
        continue;
      }
      push(m.name);
    }
  }

  const cloudEntry =
    discovered?.cloud_providers?.[provider] ??
    Object.entries(discovered?.cloud_providers ?? {}).find(([k]) => k.toLowerCase() === norm)?.[1];
  if (cloudEntry?.models?.[pipeline]) {
    for (const id of cloudEntry.models[pipeline]) push(id);
  }
  const curated = CURATED_PROVIDER_MODELS[norm]?.[pipeline];
  if (curated) {
    for (const id of curated) push(id);
  }
  return out;
}

export function defaultApiKeyEnvForProvider(provider: string): string {
  switch (provider.trim().toLowerCase()) {
    case "freellmmodels":
      return "FREE_LLM_MODELS_API_KEY";
    case "groq":
    case "groq_whisper":
      return "GROQ_API_KEY";
    case "gemini":
      return "GEMINI_API_KEY";
    case "openai":
      return "OPENAI_API_KEY";
    case "deepgram":
      return "DEEPGRAM_API_KEY";
    case "elevenlabs":
      return "ELEVENLABS_API_KEY";
    case "qwen3_asr":
    case "qwen3_tts":
      return "DASHSCOPE_API_KEY";
    case "parakeet":
      return "HF_TOKEN";
    case "fish_speech":
      return "FISH_AUDIO_API_KEY";
    default:
      return "";
  }
}

export function defaultBaseUrlForProvider(provider: string): string {
  if (provider.trim().toLowerCase() === "freellmmodels") {
    return "http://127.0.0.1:31415/v1";
  }
  return "";
}

function normalizeDiscoveredModel(item: unknown): DiscoveredModel {
  const m = (item ?? {}) as Record<string, unknown>;
  const caps = Array.isArray(m.capabilities) ? m.capabilities.map(String) : [];
  if (m.supports_vision && !caps.includes("vision")) caps.push("vision");
  if (m.supports_tools && !caps.includes("tools")) caps.push("tools");
  if (m.supports_thinking && !caps.includes("thinking")) caps.push("thinking");

  return {
    name: String(m.name ?? m.model ?? ""),
    provider: String(m.provider ?? "ollama"),
    size: typeof m.size === "string" || typeof m.size === "number" ? m.size : undefined,
    family: typeof m.family === "string" ? m.family : undefined,
    parameter_size: typeof m.parameter_size === "string" ? m.parameter_size : undefined,
    capabilities: caps,
    modified_at: typeof m.modified_at === "string" ? m.modified_at : undefined,
  };
}

export function normalizeEnvResponse(raw: unknown): EnvConfigResponse {
  if (Array.isArray(raw)) {
    return { entries: raw as EnvEntry[] };
  }
  const obj = (raw ?? {}) as Record<string, unknown>;
  const entries = Array.isArray(obj.entries)
    ? obj.entries
    : Array.isArray(obj.variables)
      ? obj.variables
      : Array.isArray(obj.items)
        ? obj.items
        : [];
  return {
    entries: entries as EnvEntry[],
    env_path: typeof obj.env_path === "string" ? obj.env_path : undefined,
    masked_placeholder: typeof obj.masked_placeholder === "string" ? obj.masked_placeholder : MASKED_SECRET_PLACEHOLDER,
    localhost_only: typeof obj.localhost_only === "boolean" ? obj.localhost_only : true,
  };
}

// Lazy client loader keeps pure helpers importable in Node `--experimental-strip-types`
// while still routing all HTTP calls through `api` (JWT Bearer + 401 refresh interceptor).
async function getClient() {
  return import("./client");
}

export async function getModelsConfig(): Promise<ModelsConfigPayload> {
  const { api, unwrap } = await getClient();
  const { data } = await api.get("/admin/models/config");
  return normalizeModelsConfigResponse(unwrap(data));
}

export async function saveModelsConfig(pipelines: ModelPipelinesConfig): Promise<ModelsConfigPayload> {
  const { api, unwrap } = await getClient();
  const normalized = {} as ModelPipelinesConfig;
  for (const { key } of MODEL_PIPELINES) {
    normalized[key] = normalizePriorityChain(pipelines[key] ?? []);
  }
  const { data } = await api.put("/admin/models/config", { pipelines: normalized });
  return normalizeModelsConfigResponse(unwrap(data));
}

export async function discoverModels(refresh = true): Promise<DiscoverModelsResponse> {
  const { api, unwrap } = await getClient();
  const { data } = await api.get("/admin/models/discover", { params: { refresh } });
  return normalizeDiscoverResponse(unwrap(data));
}

export async function testModelLatency(payload: ModelTestRequest): Promise<ModelTestResult> {
  const { api, unwrap } = await getClient();
  const { data } = await api.post("/admin/models/test", payload);
  const res = unwrap<Record<string, unknown>>(data) ?? {};
  return {
    ok: typeof res.ok === "boolean" ? res.ok : Boolean(res.success),
    latency_ms:
      typeof res.latency_ms === "number"
        ? res.latency_ms
        : typeof res.ms === "number"
          ? res.ms
          : null,
    provider: typeof res.provider === "string" ? res.provider : payload.provider,
    model: typeof res.model === "string" ? res.model : payload.model,
    reply_preview: typeof res.reply_preview === "string" ? res.reply_preview : undefined,
    error: typeof res.error === "string" ? res.error : typeof res.detail === "string" ? res.detail : undefined,
  };
}

export async function getEnvConfig(): Promise<EnvConfigResponse> {
  const { api, unwrap } = await getClient();
  const { data } = await api.get("/admin/env");
  return normalizeEnvResponse(unwrap(data));
}

export async function updateEnvConfig(
  updates: Record<string, string>,
  clear_keys: string[] = [],
  delete_keys: string[] = [],
): Promise<EnvSaveResponse> {
  const { api, unwrap } = await getClient();
  const { data } = await api.put("/admin/env", { updates, clear_keys, delete_keys });
  const res = unwrap<Record<string, unknown>>(data) ?? {};
  return {
    updated_keys: Array.isArray(res.updated_keys) ? res.updated_keys.map(String) : Object.keys(updates),
    reloaded: typeof res.reloaded === "boolean" ? res.reloaded : true,
    requires_restart_keys: Array.isArray(res.requires_restart_keys) ? res.requires_restart_keys.map(String) : [],
    warnings: Array.isArray(res.warnings) ? res.warnings.map(String) : [],
    message: typeof res.message === "string" ? res.message : undefined,
    entries: Array.isArray(res.entries) ? (res.entries as EnvEntry[]) : undefined,
  };
}

export async function reloadEnvConfig(): Promise<EnvSaveResponse> {
  const { api, unwrap } = await getClient();
  const { data } = await api.post("/admin/env/reload");
  const res = unwrap<Record<string, unknown>>(data) ?? {};
  return {
    updated_keys: Array.isArray(res.updated_keys) ? res.updated_keys.map(String) : [],
    reloaded: typeof res.reloaded === "boolean" ? res.reloaded : true,
    requires_restart_keys: Array.isArray(res.requires_restart_keys) ? res.requires_restart_keys.map(String) : [],
    message: typeof res.message === "string" ? res.message : undefined,
    entries: Array.isArray(res.entries) ? (res.entries as EnvEntry[]) : undefined,
  };
}

export async function getEnginesWarmup(): Promise<EngineWarmupSnapshot> {
  const { api, unwrap } = await getClient();
  const { data } = await api.get("/health/engines");
  const snapshot = unwrap<EngineWarmupSnapshot | undefined>(data);
  // Home reads status and summary directly, so reject a partial reply instead of crashing the page.
  if (!snapshot?.status || !snapshot.summary) throw new Error("Invalid engine warmup response");
  return snapshot;
}

export async function triggerEnginesWarmup(): Promise<EngineWarmupSnapshot> {
  const { api, unwrap } = await getClient();
  const { data } = await api.post("/admin/models/warmup/trigger");
  return unwrap<EngineWarmupSnapshot>(data);
}
