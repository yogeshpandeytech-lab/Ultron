import { useCallback, useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { useSearchParams } from "react-router-dom";
import { pingServer, changePassword } from "../api/auth";
import { CONFIG } from "../config";
import { useAuth } from "../AuthContext";
import { errorMessage } from "../api/client";
import { isTauri, openExternal, tauriInvoke } from "../lib/tauri";
import { BRAND } from "../lib/brand";
import { applyTheme, getTheme, type Theme } from "../lib/theme";
import {
  getVoicePreferences,
  saveVoicePreferences,
  type VoicePreferences,
} from "../lib/voicePreferences";
import { Icon } from "../components/Icon";
import { Modal } from "../components/Modal";
import { useToast } from "../components/Toast";
import { LearnedRulesCard } from "../components/LearnedRulesCard";
import { GoogleAccountCard } from "../components/GoogleAccountCard";
import { getPrivacySettings, type AllowlistEntry } from "../desktop/uiScan";
import { storePrivacyLists, syncPrivacyLists, type PrivacyLists } from "../api/privacy";
import {
  getPersonaSettings,
  updatePersonaSettings,
  resetPersonaTone,
  type PersonaSettings,
} from "../api/persona";
import {
  ENV_CATEGORIES,
  KNOWN_MODEL_PROVIDERS,
  MASKED_SECRET_PLACEHOLDER,
  MODEL_PIPELINES,
  addCustomEntry,
  createEmptyPipelinesConfig,
  createEnvDrafts,
  defaultApiKeyEnvForProvider,
  defaultBaseUrlForProvider,
  discoverModels,
  filterEnvEntries,
  getEnvConfig,
  getLiveModelOptions,
  getModelsConfig,
  getProvidersForPipeline,
  isLocalProvider,
  moveDown,
  moveUp,
  prepareEnvPatch,
  reloadEnvConfig,
  removeEntry,
  saveModelsConfig,
  testModelLatency,
  triggerEnginesWarmup,
  toggleEnabled,
  updateEntry,
  updateEnvConfig,
  type DiscoverModelsResponse,
  type DiscoveredModel,
  type EnvDraftItem,
  type ModelPipelineKey,
  type ModelPipelinesConfig,
  type ModelTestResult,
} from "../api/adminConfig";
import {
  addAppNote,
  authorizeMcpServer,
  deleteAppNote,
  getAppNotes,
  type AppNotesMap,
  buildMcpSecretMap,
  connectMarketplaceServer,
  createMcpKeyValueRows,
  formatArgsString,
  getMcpServers,
  importClaudeMcpJson,
  isLikelySecretKey,
  MCP_PRESETS,
  parseArgsString,
  removeMcpServer,
  saveMcpServers,
  searchMcpMarketplace,
  startMcpOAuth,
  testMcpServer,
  toggleMcpTool,
  toggleMcpToolInList,
  upsertMcpServer,
  type McpKeyValueRow,
  type McpMarketplaceItem,
  type McpOAuthChallenge,
  type McpServerConfig,
  type McpServerStatus,
  type McpToolInfo,
  type McpTransport,
} from "../api/mcp";
import {
  clearOwnerFace,
  DEFAULT_PRESENCE_STATUS,
  enrollOwnerFace,
  getPresenceStatus,
  PRESENCE_CONFIG_CHANGED_EVENT,
  updatePresenceConfig,
  type PresenceStatus,
} from "../api/presence";
import { captureSingleWebcamFrame } from "../lib/webcamCapture";
import {
  computeBudgetUsagePct,
  DEFAULT_GOVERNOR_STATE,
  DEFAULT_SWARM_AGENTS,
  formatAuditStatus,
  formatConfidencePct,
  getSwarmState,
  haltAllAi,
  resumeAllAi,
  runSwarmGoal,
  saveSwarmAgents,
  toggleSwarmAgent,
  updateGovernorPolicy,
  upsertSwarmAgent,
  type AgentExecutionMode,
  type GovernorState,
  type PrivacyMode,
  type SwarmAgent,
  type SwarmRunResult,
} from "../api/swarmGovernor";

type SettingsTab = "general" | "security" | "privacy" | "persona" | "models" | "env" | "mcp" | "google" | "swarm";

const NICKNAME_REGEX = /^[a-zA-Z0-9 ]{1,32}$/;

const ROAST_DESCRIPTIONS: Record<number, { name: string; desc: string }> = {
  0: { name: "Serious", desc: "Strictly factual, professional, polite, and zero banter." },
  1: { name: "Playful", desc: "Light banter, friendly teasing, and playful wit." },
  2: { name: "Witty (opt-in)", desc: "Clever sarcasm, sharper banter, and witty humor (requires opt-in)." },
  3: { name: "Savage but friendly (opt-in)", desc: "Bold, comedic, and sharp roasts while staying friendly (requires opt-in)." },
};

/** Settings Page: General preferences, password change, UI automation allow/deny lists, and roast persona. */
export function Settings() {
  const { user } = useAuth();
  const toast = useToast();
  const isAdmin = user?.role === "admin";
  // A clicked toast can open "/settings?tab=models".
  const [searchParams] = useSearchParams();
  const [tab, setTab] = useState<SettingsTab>("general");
  useEffect(() => {
    const wanted = searchParams.get("tab") as SettingsTab | null;
    if (wanted) setTab(wanted);
  }, [searchParams]);
  const tabRefs = useRef<Partial<Record<SettingsTab, HTMLButtonElement | null>>>({});

  // General settings state
  const [ping, setPing] = useState("");
  const [cleared, setCleared] = useState(false);
  const [theme, setTheme] = useState<Theme>(getTheme());
  const [voicePrefs, setVoicePrefs] = useState<VoicePreferences>(getVoicePreferences);

  // Password change state
  const [currentPwd, setCurrentPwd] = useState("");
  const [newPwd, setNewPwd] = useState("");
  const [confirmPwd, setConfirmPwd] = useState("");
  const [showCurrentPwd, setShowCurrentPwd] = useState(false);
  const [showNewPwd, setShowNewPwd] = useState(false);
  const [pwdMsg, setPwdMsg] = useState("");
  const [pwdError, setPwdError] = useState("");
  const [pwdBusy, setPwdBusy] = useState(false);

  // Privacy settings state
  const [privacy, setPrivacy] = useState(getPrivacySettings());
  const [privacyLoaded, setPrivacyLoaded] = useState(false);
  const [newDeny, setNewDeny] = useState("");
  const [newAllow, setNewAllow] = useState("");
  const [systemAppOptions, setSystemAppOptions] = useState<{ value: string; label: string }[]>([
    { value: "chrome", label: "Google Chrome (chrome)" },
    { value: "msedge", label: "Microsoft Edge (msedge)" },
    { value: "firefox", label: "Mozilla Firefox (firefox)" },
    { value: "code", label: "VS Code (code)" },
    { value: "whatsapp", label: "WhatsApp (whatsapp)" },
    { value: "telegram", label: "Telegram (telegram)" },
    { value: "slack", label: "Slack (slack)" },
    { value: "discord", label: "Discord (discord)" },
    { value: "ms-teams", label: "Microsoft Teams (ms-teams)" },
    { value: "outlook", label: "Outlook (outlook)" },
    { value: "bitwarden", label: "Bitwarden (bitwarden)" },
    { value: "1password", label: "1Password (1password)" },
    { value: "keepass", label: "KeePass (keepass)" },
    { value: "notepad", label: "Notepad (notepad)" },
    { value: "explorer", label: "File Explorer (explorer)" },
    { value: "spotify", label: "Spotify (spotify)" },
  ]);
  const [scanningApps, setScanningApps] = useState(false);

  const scanSystemApps = useCallback(async () => {
    setScanningApps(true);
    try {
      const defaults = [
        { value: "chrome", label: "Google Chrome (chrome)" },
        { value: "msedge", label: "Microsoft Edge (msedge)" },
        { value: "firefox", label: "Mozilla Firefox (firefox)" },
        { value: "code", label: "VS Code (code)" },
        { value: "whatsapp", label: "WhatsApp (whatsapp)" },
        { value: "telegram", label: "Telegram (telegram)" },
        { value: "slack", label: "Slack (slack)" },
        { value: "discord", label: "Discord (discord)" },
        { value: "ms-teams", label: "Microsoft Teams (ms-teams)" },
        { value: "outlook", label: "Outlook (outlook)" },
        { value: "bitwarden", label: "Bitwarden (bitwarden)" },
        { value: "1password", label: "1Password (1password)" },
        { value: "keepass", label: "KeePass (keepass)" },
        { value: "notepad", label: "Notepad (notepad)" },
        { value: "explorer", label: "File Explorer (explorer)" },
        { value: "spotify", label: "Spotify (spotify)" },
      ];
      if (!isTauri()) {
        setSystemAppOptions(defaults);
        return;
      }
      const raw = await tauriInvoke<string>("safe_shell_exec", {
        command: "Get-Process | Where-Object {$_.MainWindowTitle -ne ''} | Select-Object ProcessName,MainWindowTitle | ConvertTo-Json -Compress",
      });
      if (raw) {
        const parsed = JSON.parse(raw);
        const rows = Array.isArray(parsed) ? parsed : [parsed];
        const map = new Map<string, string>();
        for (const r of rows) {
          const proc = String(r?.ProcessName || "").trim();
          const title = String(r?.MainWindowTitle || "").trim();
          if (!proc) continue;
          const key = proc.toLowerCase();
          if (!map.has(key)) {
            map.set(key, title ? `${proc} — ${title.slice(0, 48)}` : proc);
          }
        }
        for (const d of defaults) {
          if (!map.has(d.value)) map.set(d.value, d.label);
        }
        setSystemAppOptions(Array.from(map.entries()).map(([value, label]) => ({ value, label })));
      }
    } catch {
      // Keep default options on scan failure
    } finally {
      setScanningApps(false);
    }
  }, []);
  const [presenceStatus, setPresenceStatus] = useState<PresenceStatus>(DEFAULT_PRESENCE_STATUS);
  const [presenceLoaded, setPresenceLoaded] = useState(false);
  const [presenceBusy, setPresenceBusy] = useState(false);
  const [presenceMsg, setPresenceMsg] = useState("");
  const [presenceError, setPresenceError] = useState("");

  // Per-App Contextual Notes state
  const [appNotes, setAppNotes] = useState<AppNotesMap>({});
  const [appNotesLoaded, setAppNotesLoaded] = useState(false);
  const [appNotesSaving, setAppNotesSaving] = useState(false);
  const [newNoteApp, setNewNoteApp] = useState("");
  const [newNoteText, setNewNoteText] = useState("");

  // Persona settings state
  const [personaLoaded, setPersonaLoaded] = useState(false);
  const [persona, setPersona] = useState<PersonaSettings>({
    enabled: true,
    roast_level: 1,
    opt_in_roast_2_3: false,
    primary_language: "hinglish",
    banter_while_working: true,
    owner_nickname: "Boss",
  });
  const [nicknameError, setNicknameError] = useState("");
  const [personaMsg, setPersonaMsg] = useState("");
  const [isSavingPersona, setIsSavingPersona] = useState(false);
  const [showOptInModal, setShowOptInModal] = useState(false);
  const [pendingRoastLevel, setPendingRoastLevel] = useState<number | null>(null);

  // Admin: Models & Priority state
  const [pipelines, setPipelines] = useState<ModelPipelinesConfig>(createEmptyPipelinesConfig);
  const [activePipeline, setActivePipeline] = useState<ModelPipelineKey>("chat");
  const [modelsLoaded, setModelsLoaded] = useState(false);
  const [modelsLoading, setModelsLoading] = useState(false);
  const [modelsSaving, setModelsSaving] = useState(false);
  const [modelsDirty, setModelsDirty] = useState(false);
  const [modelsError, setModelsError] = useState("");
  const [modelsMsg, setModelsMsg] = useState("");
  const [discovering, setDiscovering] = useState(false);
  const [discovered, setDiscovered] = useState<DiscoverModelsResponse | null>(null);
  const [testingRowKey, setTestingRowKey] = useState<string | null>(null);
  const [testResults, setTestResults] = useState<Record<string, ModelTestResult>>({});
  const [customProvider, setCustomProvider] = useState<string>("ollama");
  const [customModel, setCustomModel] = useState("");
  const [customModelManual, setCustomModelManual] = useState(false);
  const [customBaseUrl, setCustomBaseUrl] = useState("");
  const [customApiKeyEnv, setCustomApiKeyEnv] = useState("");
  const [customTimeout, setCustomTimeout] = useState("25");
  const [insertAsPrimary, setInsertAsPrimary] = useState(false);
  const [freeLlmUrl, setFreeLlmUrl] = useState("http://127.0.0.1:31415/v1");
  const [freeLlmKey, setFreeLlmKey] = useState("");
  const [freeLlmBusy, setFreeLlmBusy] = useState(false);

  // Admin: Environment (.env) state
  const [envDrafts, setEnvDrafts] = useState<EnvDraftItem[]>([]);
  const [envLoaded, setEnvLoaded] = useState(false);
  const [envLoading, setEnvLoading] = useState(false);
  const [envSaving, setEnvSaving] = useState(false);
  const [envReloading, setEnvReloading] = useState(false);
  const [envError, setEnvError] = useState("");
  const [envMsg, setEnvMsg] = useState("");
  const [envPath, setEnvPath] = useState("");
  const [envSearch, setEnvSearch] = useState("");
  const [envCategory, setEnvCategory] = useState<string>("All");
  const [revealedSecrets, setRevealedSecrets] = useState<Record<string, boolean>>({});
  const [newEnvKey, setNewEnvKey] = useState("");
  const [newEnvVal, setNewEnvVal] = useState("");
  const [newEnvCat, setNewEnvCat] = useState<string>("LLM & Vision");
  const [newEnvSecret, setNewEnvSecret] = useState(false);

  // Admin: MCP Hub state
  const [mcpServers, setMcpServers] = useState<McpServerConfig[]>([]);
  const [mcpTools, setMcpTools] = useState<McpToolInfo[]>([]);
  const [mcpStatuses, setMcpStatuses] = useState<Record<string, McpServerStatus>>({});
  const [mcpLoaded, setMcpLoaded] = useState(false);
  const [mcpLoading, setMcpLoading] = useState(false);
  const [mcpSaving, setMcpSaving] = useState(false);
  const [mcpError, setMcpError] = useState("");
  const [mcpMsg, setMcpMsg] = useState("");
  const [testingServerId, setTestingServerId] = useState<string | null>(null);
  const [togglingToolKey, setTogglingToolKey] = useState<string | null>(null);
  const [editingMcpId, setEditingMcpId] = useState<string | null>(null);
  const [mcpFormName, setMcpFormName] = useState("");
  const [mcpFormTransport, setMcpFormTransport] = useState<McpTransport>("stdio");
  const [mcpFormCommand, setMcpFormCommand] = useState("");
  const [mcpFormArgs, setMcpFormArgs] = useState("");
  const [mcpFormUrl, setMcpFormUrl] = useState("");
  const [mcpFormTimeout, setMcpFormTimeout] = useState("30");
  const [mcpFormEnvRows, setMcpFormEnvRows] = useState<McpKeyValueRow[]>([]);
  const [mcpFormHeaderRows, setMcpFormHeaderRows] = useState<McpKeyValueRow[]>([]);
  const [mcpClaudeJson, setMcpClaudeJson] = useState(
    '{\n  "mcpServers": {\n    "fetch": {\n      "command": "uvx",\n      "args": ["mcp-server-fetch"]\n    }\n  }\n}',
  );
  const [mktQuery, setMktQuery] = useState("");
  const [mktScope, setMktScope] = useState<"all" | "global" | "local">("all");
  const [mktItems, setMktItems] = useState<McpMarketplaceItem[]>([]);
  const [mktOnline, setMktOnline] = useState<boolean>(false);
  const [mktLoading, setMktLoading] = useState<boolean>(false);
  const [connectingMktId, setConnectingMktId] = useState<string | null>(null);
  const [oauthChallenge, setOauthChallenge] = useState<McpOAuthChallenge | null>(null);
  const [oauthWaitingId, setOauthWaitingId] = useState<string | null>(null);
  const [authTokenInput, setAuthTokenInput] = useState("");
  const [inspectedTool, setInspectedTool] = useState<{
    serverId: string;
    serverName: string;
    tool: McpToolInfo;
  } | null>(null);
  const [authorizingMcp, setAuthorizingMcp] = useState(false);

  // Admin: AI Swarm & Governor state
  const [swarmLoaded, setSwarmLoaded] = useState(false);
  const [swarmLoading, setSwarmLoading] = useState(false);
  const [swarmSaving, setSwarmSaving] = useState(false);
  const [swarmError, setSwarmError] = useState("");
  const [swarmAgents, setSwarmAgents] = useState<SwarmAgent[]>(DEFAULT_SWARM_AGENTS);
  const [governor, setGovernor] = useState<GovernorState>(DEFAULT_GOVERNOR_STATE);
  const [haltReasonInput, setHaltReasonInput] = useState("");
  const [budgetInput, setBudgetInput] = useState("5.00");
  const [showAddAgentForm, setShowAddAgentForm] = useState(false);
  const [customAgentName, setCustomAgentName] = useState("");
  const [customAgentRole, setCustomAgentRole] = useState("");
  const [customAgentMode, setCustomAgentMode] = useState<AgentExecutionMode>("local");
  const [customAgentModel, setCustomAgentModel] = useState("");
  const [customAgentEndpoint, setCustomAgentEndpoint] = useState("");
  const [swarmGoalInput, setSwarmGoalInput] = useState("");
  const [swarmRunning, setSwarmRunning] = useState(false);
  const [swarmRunResult, setSwarmRunResult] = useState<SwarmRunResult | null>(null);

  useEffect(() => {
    getPersonaSettings()
      .then((data) => {
        if (data) setPersona(data);
        setPersonaLoaded(true);
      })
      .catch((e) => {
        console.error("Failed to fetch persona settings:", e);
        setPersonaMsg("Persona settings failed to load. Reopen this page to try again.");
      });
    syncPrivacyLists()
      .then(setPrivacy)
      .catch((e) => console.error("Failed to sync privacy lists:", e))
      .finally(() => setPrivacyLoaded(true));
  }, []);

  const loadModels = useCallback(async () => {
    if (!isAdmin) return;
    setModelsLoading(true);
    setModelsError("");
    try {
      const cfg = await getModelsConfig();
      setPipelines(cfg.pipelines);
      setModelsLoaded(true);
      setModelsDirty(false);
    } catch (e) {
      setModelsError(errorMessage(e, "Failed to load model priority config"));
    } finally {
      setModelsLoading(false);
    }
  }, [isAdmin]);

  const loadEnv = useCallback(async () => {
    if (!isAdmin) return;
    setEnvLoading(true);
    setEnvError("");
    try {
      const res = await getEnvConfig();
      setEnvDrafts(createEnvDrafts(res.entries));
      setEnvPath(res.env_path ?? "");
      setEnvLoaded(true);
      setRevealedSecrets({});
    } catch (e) {
      setEnvError(errorMessage(e, "Failed to load environment variables"));
    } finally {
      setEnvLoading(false);
    }
  }, [isAdmin]);

  const loadMcp = useCallback(async () => {
    if (!isAdmin) return;
    setMcpLoading(true);
    setMcpError("");
    try {
      const res = await getMcpServers();
      setMcpServers(res.servers);
      setMcpTools(res.tools);
      setMcpStatuses(res.statuses);
      setMcpLoaded(true);
    } catch (e) {
      setMcpError(errorMessage(e, "Failed to load MCP servers"));
    } finally {
      setMcpLoading(false);
    }
  }, [isAdmin]);

  const loadSwarm = useCallback(async () => {
    if (!isAdmin) return;
    setSwarmLoading(true);
    setSwarmError("");
    try {
      const res = await getSwarmState();
      setSwarmAgents(res.agents.length > 0 ? res.agents : DEFAULT_SWARM_AGENTS);
      setGovernor(res.governor);
      setBudgetInput(res.governor.daily_budget_usd.toFixed(2));
      setSwarmLoaded(true);
    } catch (e) {
      setSwarmError(errorMessage(e, "Failed to load AI Swarm & Governor state"));
    } finally {
      setSwarmLoading(false);
    }
  }, [isAdmin]);

  useEffect(() => {
    if (!isAdmin && (tab === "models" || tab === "env" || tab === "mcp" || tab === "google" || tab === "swarm")) {
      setTab("general");
      return;
    }
    if (tab === "models" && isAdmin && !modelsLoaded && !modelsLoading) {
      void loadModels();
    }
    if (tab === "env" && isAdmin && !envLoaded && !envLoading) {
      void loadEnv();
    }
    if (tab === "mcp" && isAdmin && !mcpLoaded && !mcpLoading) {
      void loadMcp();
    }
    if (tab === "swarm" && isAdmin && !swarmLoaded && !swarmLoading) {
      void loadSwarm();
    }
    if (tab === "general" && !appNotesLoaded) {
      setAppNotesLoaded(true);
      void getAppNotes()
        .then((notes) => setAppNotes(notes))
        .catch(() => {
          /* keep empty map when backend offline */
        });
    }
    if (tab === "privacy" && !presenceLoaded) {
      setPresenceLoaded(true);
      void getPresenceStatus()
        .then((s) => setPresenceStatus(s))
        .catch(() => {
          // Keep safe OFF-by-default fallback if endpoint is unavailable
        });
    }
  }, [tab, isAdmin, appNotesLoaded, modelsLoaded, modelsLoading, envLoaded, envLoading, mcpLoaded, mcpLoading, swarmLoaded, swarmLoading, presenceLoaded, loadModels, loadEnv, loadMcp, loadSwarm]);

  const availableTabs: { id: SettingsTab; label: string }[] = [
    { id: "general", label: "General" },
    { id: "security", label: "Security & Password" },
    { id: "privacy", label: "Privacy & Shield" },
    { id: "persona", label: "Persona" },
    ...(isAdmin
      ? [
          { id: "models" as const, label: "Models & Priority" },
          { id: "env" as const, label: "Environment (.env)" },
          { id: "mcp" as const, label: "MCP Hub" },
          { id: "google" as const, label: "Google account" },
          { id: "swarm" as const, label: "AI Swarm & Governor" },
        ]
      : []),
  ];

  const onTabKeyDown = (e: KeyboardEvent<HTMLButtonElement>, currentIdx: number) => {
    let nextIdx = -1;
    if (e.key === "ArrowRight") nextIdx = (currentIdx + 1) % availableTabs.length;
    else if (e.key === "ArrowLeft") nextIdx = (currentIdx - 1 + availableTabs.length) % availableTabs.length;
    else if (e.key === "Home") nextIdx = 0;
    else if (e.key === "End") nextIdx = availableTabs.length - 1;
    if (nextIdx >= 0) {
      e.preventDefault();
      const target = availableTabs[nextIdx];
      setTab(target.id);
      tabRefs.current[target.id]?.focus();
    }
  };

  const storePrivacy = (next: PrivacyLists) => {
    setPrivacy(next);
    storePrivacyLists(next).catch((e) =>
      toast.push("error", errorMessage(e, "Saved on this PC only; the server did not take the list")),
    );
  };

  const addDeny = () => {
    const val = newDeny.trim().toLowerCase();
    if (!val || privacy.denylist.includes(val)) return;
    const updated = { ...privacy, denylist: [...privacy.denylist, val] };
    storePrivacy(updated);
    setNewDeny("");
  };

  const removeDeny = (item: string) => {
    const updated = { ...privacy, denylist: privacy.denylist.filter((x) => x !== item) };
    storePrivacy(updated);
  };

  const addAllow = () => {
    const val = newAllow.trim().toLowerCase();
    if (!val) return;
    const exists = privacy.allowlist.some((item) =>
      typeof item === "string" ? item === val : item.process === val
    );
    if (exists) return;
    const updated = { ...privacy, allowlist: [...privacy.allowlist, { process: val }] };
    storePrivacy(updated);
    setNewAllow("");
  };

  const removeAllow = (target: string | AllowlistEntry) => {
    const updated = {
      ...privacy,
      allowlist: privacy.allowlist.filter((x) =>
        typeof x === "string"
          ? (typeof target === "string" ? x !== target : x !== target.process)
          : (typeof target === "string" ? x.process !== target : x.process !== target.process)
      ),
    };
    storePrivacy(updated);
  };

  const broadcastPresenceStatus = (next: PresenceStatus) => {
    window.dispatchEvent(new CustomEvent(PRESENCE_CONFIG_CHANGED_EVENT, { detail: next }));
  };

  const handleTogglePresence = async (nextEnabled: boolean) => {
    setPresenceBusy(true);
    setPresenceError("");
    setPresenceMsg("");
    try {
      const updated = await updatePresenceConfig({ enabled: nextEnabled });
      setPresenceStatus(updated);
      broadcastPresenceStatus(updated);
      const msg = updated.enabled
        ? "Owner Vision Presence enabled."
        : "Owner Vision Presence disabled. Camera tracks stopped.";
      setPresenceMsg(msg);
      toast.push("ok", msg);
    } catch (err) {
      const msg = errorMessage(err, "Failed to update Owner Vision Presence setting");
      setPresenceError(msg);
      toast.push("error", msg);
    } finally {
      setPresenceBusy(false);
    }
  };

  const handleEnrollFace = async () => {
    setPresenceBusy(true);
    setPresenceError("");
    setPresenceMsg("");
    try {
      // Opens webcam briefly for 1 frame and immediately stops all MediaStreamTracks
      const imageBase64 = await captureSingleWebcamFrame();
      const res = await enrollOwnerFace(imageBase64);
      const next: PresenceStatus = {
        ...presenceStatus,
        enrolled: res.enrolled,
        enrolled_at: res.enrolled_at ?? new Date().toISOString(),
      };
      setPresenceStatus(next);
      broadcastPresenceStatus(next);
      const msg = res.message || "Owner face profile enrolled locally.";
      setPresenceMsg(msg);
      toast.push("ok", msg);
    } catch (err) {
      const msg = errorMessage(err, "Face enrollment failed");
      setPresenceError(msg);
      toast.push("error", msg);
    } finally {
      setPresenceBusy(false);
    }
  };

  const handleClearFace = async () => {
    setPresenceBusy(true);
    setPresenceError("");
    setPresenceMsg("");
    try {
      const res = await clearOwnerFace();
      const next: PresenceStatus = {
        ...presenceStatus,
        enrolled: res.enrolled,
        enrolled_at: res.enrolled_at,
        enabled: false,
      };
      setPresenceStatus(next);
      broadcastPresenceStatus(next);
      const msg = res.message || "Owner face profile cleared.";
      setPresenceMsg(msg);
      toast.push("ok", msg);
    } catch (err) {
      const msg = errorMessage(err, "Failed to clear face profile");
      setPresenceError(msg);
      toast.push("error", msg);
    } finally {
      setPresenceBusy(false);
    }
  };

  const test = async () => {
    setPing("Checking...");
    try {
      setPing(`Server reachable (${await pingServer()} ms)`);
    } catch (e) {
      setPing(errorMessage(e, "Server unreachable"));
    }
  };

  const pick = (t: Theme) => {
    applyTheme(t);
    setTheme(t);
  };

  const handleNicknameChange = (val: string) => {
    setPersona((prev) => ({ ...prev, owner_nickname: val }));
    if (!NICKNAME_REGEX.test(val)) {
      setNicknameError("Nickname must be 1-32 alphanumeric characters and spaces only.");
    } else {
      setNicknameError("");
    }
  };

  const handleRoastSliderChange = (newVal: number) => {
    if (newVal >= 2 && !persona.opt_in_roast_2_3) {
      setPendingRoastLevel(newVal);
      setShowOptInModal(true);
      return;
    }
    setPersona((prev) => ({ ...prev, roast_level: newVal }));
  };

  const handleConfirmOptIn = () => {
    const targetLvl = pendingRoastLevel !== null ? pendingRoastLevel : 2;
    setPersona((prev) => ({
      ...prev,
      opt_in_roast_2_3: true,
      roast_level: targetLvl,
    }));
    setShowOptInModal(false);
    setPendingRoastLevel(null);
  };

  const handleCancelOptIn = () => {
    setShowOptInModal(false);
    setPendingRoastLevel(null);
  };

  const handleResetTone = async () => {
    try {
      await resetPersonaTone();
      setPersona((prev) => ({ ...prev, roast_level: 0 }));
      setPersonaMsg("Tone reset to serious (roast 0).");
      setTimeout(() => setPersonaMsg(""), 4000);
    } catch (e) {
      setPersonaMsg(errorMessage(e, "Failed to reset tone"));
    }
  };

  const handleSavePersona = async () => {
    if (nicknameError || !NICKNAME_REGEX.test(persona.owner_nickname)) {
      setPersonaMsg("Please fix validation errors before saving.");
      return;
    }
    setIsSavingPersona(true);
    setPersonaMsg("");
    try {
      await updatePersonaSettings(persona);
      setPersonaMsg("Persona settings saved successfully.");
      setTimeout(() => setPersonaMsg(""), 4000);
    } catch (e) {
      setPersonaMsg(errorMessage(e, "Failed to save persona settings"));
    } finally {
      setIsSavingPersona(false);
    }
  };

  const handleChangePasswordSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setPwdError("");
    setPwdMsg("");
    if (!currentPwd) {
      setPwdError("Please enter your current password.");
      return;
    }
    if (newPwd.length < 8) {
      setPwdError("New password must be at least 8 characters long.");
      return;
    }
    if (newPwd !== confirmPwd) {
      setPwdError("New password and confirm password do not match.");
      return;
    }
    if (currentPwd === newPwd) {
      setPwdError("New password cannot be the same as your current password.");
      return;
    }
    setPwdBusy(true);
    try {
      const res = await changePassword(currentPwd, newPwd);
      setPwdMsg(res || "Password changed successfully.");
      setCurrentPwd("");
      setNewPwd("");
      setConfirmPwd("");
    } catch (err) {
      setPwdError(errorMessage(err, "Failed to update password"));
    } finally {
      setPwdBusy(false);
    }
  };

  // ---- Admin: Models & Priority handlers ----
  const activeChain = pipelines[activePipeline] ?? [];

  const updateActiveChain = (updater: (chain: typeof activeChain) => typeof activeChain) => {
    setPipelines((prev) => ({
      ...prev,
      [activePipeline]: updater(prev[activePipeline] ?? []),
    }));
    setModelsDirty(true);
    setModelsMsg("");
  };

  const handleSaveModels = async () => {
    setModelsSaving(true);
    setModelsError("");
    setModelsMsg("");
    try {
      const saved = await saveModelsConfig(pipelines);
      setPipelines(saved.pipelines);
      setModelsDirty(false);
      setModelsMsg("Model priority configuration saved and applied.");
      toast.push("ok", "Model priority saved");
    } catch (e) {
      const msg = errorMessage(e, "Failed to save model priority configuration");
      setModelsError(msg);
      toast.push("error", msg);
    } finally {
      setModelsSaving(false);
    }
  };

  const handleScanOllama = async () => {
    setDiscovering(true);
    setModelsError("");
    try {
      const res = await discoverModels();
      setDiscovered(res);
      if (res.reachable) {
        toast.push("ok", `Live model catalogs refreshed (${res.models.length} local Ollama + cloud STT/TTS/LLM)`);
      } else {
        toast.push("info", "Cloud STT/TTS/LLM catalogs refreshed (local Ollama offline)");
      }
    } catch (e) {
      setModelsError(errorMessage(e, "Failed to discover models"));
    } finally {
      setDiscovering(false);
    }
  };

  useEffect(() => {
    if (tab === "models" && isAdmin && !discovered && !discovering) {
      void discoverModels(false).then(setDiscovered).catch(() => {});
    }
  }, [tab, isAdmin, discovered, discovering]);

  useEffect(() => {
    const allowed = getProvidersForPipeline(activePipeline, discovered);
    const nextProv = allowed.includes(customProvider) ? customProvider : (allowed[0] ?? KNOWN_MODEL_PROVIDERS[0]);
    if (nextProv !== customProvider) {
      setCustomProvider(nextProv);
      const opts = getLiveModelOptions(discovered, nextProv, activePipeline);
      setCustomModel(opts[0] ?? "");
      setCustomModelManual(opts.length === 0);
      setCustomApiKeyEnv(defaultApiKeyEnvForProvider(nextProv));
      setCustomBaseUrl(defaultBaseUrlForProvider(nextProv));
    }
  }, [activePipeline, customProvider, discovered]);

  const handleConnectFreeLlm = async (e: FormEvent) => {
    e.preventDefault();
    setFreeLlmBusy(true);
    setModelsError("");
    try {
      const updates: Record<string, string> = {
        FREE_LLM_MODELS_BASE_URL: freeLlmUrl.trim() || "http://127.0.0.1:31415/v1",
      };
      if (freeLlmKey.trim()) {
        updates.FREE_LLM_MODELS_API_KEY = freeLlmKey.trim();
      }
      await updateEnvConfig(updates);
      const disc = await discoverModels();
      setDiscovered(disc);
      const freeInfo = disc.cloud_providers?.freeLLMModels;
      const freeModels = freeInfo?.models?.chat ?? [];
      setFreeLlmKey("");
      if (freeInfo?.gateway_online && freeModels.length > 0 && !freeInfo?.error) {
        toast.push("ok", `freeLLMModels connected (${freeModels.length} model option(s) synced)`);
        setModelsMsg(`freeLLMModels synced (${freeModels.join(", ")}) — choose any model below and click Save.`);
      } else {
        toast.push("info", freeInfo?.error || "Saved FreeLLMAPI settings. Paste your key if prompted.");
      }
      void triggerEnginesWarmup().catch(() => {});
    } catch (err) {
      const msg = errorMessage(err, "Failed to connect FreeLLMAPI gateway");
      setModelsError(msg);
      toast.push("error", msg);
    } finally {
      setFreeLlmBusy(false);
    }
  };

  const handleAddDiscoveredModel = (m: DiscoveredModel) => {
    try {
      updateActiveChain((chain) =>
        addCustomEntry(chain, {
          provider: m.provider || "ollama",
          model: m.name,
          enabled: true,
          local: true,
          capabilities: m.capabilities,
          timeout_seconds: 25,
        }),
      );
      toast.push("ok", `Added ${m.name} to ${activePipeline} chain`);
    } catch (e) {
      setModelsError(errorMessage(e, "Could not add model"));
    }
  };

  const handleAddCustomModel = (e: FormEvent) => {
    e.preventDefault();
    setModelsError("");
    const modelTrimmed = customModel.trim();
    if (!modelTrimmed) {
      setModelsError("Please enter a model identifier.");
      return;
    }
    const parsedTimeout = Number(customTimeout);
    try {
      updateActiveChain((chain) =>
        addCustomEntry(
          chain,
          {
            provider: customProvider,
            model: modelTrimmed,
            enabled: true,
            base_url: customBaseUrl.trim() || undefined,
            api_key_env: customApiKeyEnv.trim() || undefined,
            timeout_seconds: Number.isFinite(parsedTimeout) && parsedTimeout > 0 ? parsedTimeout : 25,
          },
          insertAsPrimary ? 0 : undefined,
        ),
      );
      setCustomModel("");
      setCustomBaseUrl("");
      setCustomApiKeyEnv("");
      setInsertAsPrimary(false);
    } catch (err) {
      setModelsError(errorMessage(err, "Failed to add model"));
    }
  };

  const handleTestModelRow = async (entry: (typeof activeChain)[number], idx: number) => {
    const key = `${activePipeline}:${idx}:${entry.provider}:${entry.model}`;
    setTestingRowKey(key);
    try {
      const res = await testModelLatency({
        pipeline: activePipeline,
        provider: entry.provider,
        model: entry.model,
        base_url: entry.base_url,
        api_key_env: entry.api_key_env,
        timeout_seconds: entry.timeout_seconds,
      });
      setTestResults((prev) => ({ ...prev, [key]: res }));
      if (res.ok) {
        toast.push("ok", `${entry.model}: ${res.latency_ms ?? "?"}ms`);
      } else {
        toast.push("error", res.error || `${entry.model} failed`);
      }
    } catch (e) {
      const msg = errorMessage(e, "Model test failed");
      setTestResults((prev) => ({ ...prev, [key]: { ok: false, error: msg } }));
      toast.push("error", msg);
    } finally {
      setTestingRowKey(null);
    }
  };

  // ---- Admin: Environment (.env) handlers ----
  const pendingEnvPatch = prepareEnvPatch(envDrafts);
  const pendingEnvCount = Object.keys(pendingEnvPatch.updates).length + pendingEnvPatch.clear_keys.length;
  const filteredEnvDrafts = filterEnvEntries(envDrafts, envSearch, envCategory);

  const handleEnvValueChange = (key: string, value: string) => {
    setEnvDrafts((prev) =>
      prev.map((item) => (item.key === key ? { ...item, value, dirty: true, allow_clear: false } : item)),
    );
    setEnvMsg("");
  };

  const handleEnvMarkClear = (key: string) => {
    setEnvDrafts((prev) =>
      prev.map((item) => (item.key === key ? { ...item, value: "", dirty: true, allow_clear: true } : item)),
    );
    setEnvMsg("");
  };

  const handleDeleteEnv = async (key: string, isNew: boolean) => {
    if (isNew) {
      // Not saved yet: just drop it from the list.
      setEnvDrafts((prev) => prev.filter((item) => item.key !== key));
      return;
    }
    if (!window.confirm(`Delete ${key} from .env? A backup is kept in .env.bak.`)) return;
    setEnvSaving(true);
    setEnvError("");
    try {
      const res = await updateEnvConfig({}, [], [key]);
      if (res.entries) setEnvDrafts(createEnvDrafts(res.entries));
      else await loadEnv();
      const msg = `Deleted ${key} from .env.`;
      setEnvMsg(msg);
      toast.push("ok", msg);
    } catch (e) {
      const msg = errorMessage(e, `Failed to delete ${key}`);
      setEnvError(msg);
      toast.push("error", msg);
    } finally {
      setEnvSaving(false);
    }
  };

  const handleSaveEnv = async () => {
    const { updates, clear_keys } = prepareEnvPatch(envDrafts);
    if (Object.keys(updates).length === 0 && clear_keys.length === 0) return;
    setEnvSaving(true);
    setEnvError("");
    setEnvMsg("");
    try {
      const res = await updateEnvConfig(updates, clear_keys);
      if (res.entries) {
        setEnvDrafts(createEnvDrafts(res.entries));
      } else {
        await loadEnv();
      }
      const msg = res.message || `Updated ${res.updated_keys.length} variable(s) and hot-reloaded.`;
      setEnvMsg(msg);
      toast.push("ok", msg);
    } catch (e) {
      const msg = errorMessage(e, "Failed to update .env");
      setEnvError(msg);
      toast.push("error", msg);
    } finally {
      setEnvSaving(false);
    }
  };

  const handleReloadEnvFromDisk = async () => {
    setEnvReloading(true);
    setEnvError("");
    try {
      const res = await reloadEnvConfig();
      if (res.entries) setEnvDrafts(createEnvDrafts(res.entries));
      else await loadEnv();
      const msg = res.message || "Reloaded .env from disk.";
      setEnvMsg(msg);
      toast.push("ok", msg);
    } catch (e) {
      setEnvError(errorMessage(e, "Failed to reload .env"));
    } finally {
      setEnvReloading(false);
    }
  };

  const handleAddCustomEnv = (e: FormEvent) => {
    e.preventDefault();
    const key = newEnvKey.trim().toUpperCase();
    if (!key) {
      setEnvError("Variable key is required.");
      return;
    }
    if (!/^[A-Z0-9_]+$/.test(key)) {
      setEnvError("Key must contain only A-Z, 0-9, and underscores.");
      return;
    }
    setEnvError("");
    setEnvDrafts((prev) => {
      const existing = prev.find((d) => d.key === key);
      if (existing) {
        return prev.map((d) =>
          d.key === key ? { ...d, value: newEnvVal, dirty: true, is_secret: newEnvSecret, category: newEnvCat } : d,
        );
      }
      return [
        ...prev,
        {
          key,
          value: newEnvVal,
          initial_value: "",
          is_secret: newEnvSecret,
          dirty: true,
          is_new: true,
          category: newEnvCat,
          description: "Custom environment variable",
        },
      ];
    });
    setNewEnvKey("");
    setNewEnvVal("");
    setNewEnvSecret(false);
    setEnvCategory("All");
    setEnvSearch("");
  };

  // ---- Admin: MCP Hub handlers ----
  const resetMcpForm = () => {
    setEditingMcpId(null);
    setMcpFormName("");
    setMcpFormTransport("stdio");
    setMcpFormCommand("");
    setMcpFormArgs("");
    setMcpFormUrl("");
    setMcpFormTimeout("30");
    setMcpFormEnvRows([]);
    setMcpFormHeaderRows([]);
  };

  const loadMarketplace = useCallback(async (q = mktQuery, scope = mktScope) => {
    setMktLoading(true);
    try {
      const res = await searchMcpMarketplace(q, scope);
      setMktItems(res.items);
      setMktOnline(res.registry_online);
    } catch {
      // ignore marketplace fetch errors
    } finally {
      setMktLoading(false);
    }
  }, [mktQuery, mktScope]);

  const triggerMcpOAuthFlow = async (challenge: McpOAuthChallenge) => {
    if (challenge.auth_mode === "oauth" && challenge.auth_url) {
      setOauthChallenge(challenge);
      setOauthWaitingId(challenge.server_id);
      setMcpMsg(`Opening browser sign-in for ${challenge.server_name}... Approve access to connect live.`);
      toast.push("info", `Authorize ${challenge.server_name} in browser...`);
      if (isTauri()) {
        await openExternal(challenge.auth_url);
      } else {
        window.open(challenge.auth_url, "_blank", "noopener,noreferrer,width=560,height=720");
      }
      return;
    }
    setOauthChallenge(challenge);
    setAuthTokenInput("");
  };

  const handleConnectMarketplace = async (item: McpMarketplaceItem) => {
    setConnectingMktId(item.id);
    setMcpError("");
    try {
      const res = await connectMarketplaceServer(item);
      setMcpServers(res.servers);
      setMcpTools(res.tools);
      setMcpStatuses(res.statuses);
      setMktItems((prev) => prev.map((x) => (x.id === item.id ? { ...x, installed: true } : x)));
      const st = res.statuses[item.id];
      if (res.oauth) {
        await triggerMcpOAuthFlow(res.oauth);
      } else if (st?.connected) {
        toast.push("ok", `Connected ${item.name} (${st.tool_count ?? 0} live tools)`);
      } else {
        toast.push("info", `${item.name} added (${st?.error || "check configuration"})`);
      }
    } catch (e) {
      const msg = errorMessage(e, `Failed to connect ${item.name}`);
      setMcpError(msg);
      toast.push("error", msg);
    } finally {
      setConnectingMktId(null);
    }
  };

  const handleStartServerAuth = async (srv: McpServerConfig) => {
    setMcpError("");
    try {
      const challenge = await startMcpOAuth(srv.id);
      await triggerMcpOAuthFlow(challenge);
    } catch (e) {
      const msg = errorMessage(e, `Could not start authorization for ${srv.name}`);
      setMcpError(msg);
      toast.push("error", msg);
    }
  };

  const handleSubmitTokenAuth = async (e: FormEvent) => {
    e.preventDefault();
    if (!oauthChallenge) return;
    const raw = authTokenInput.trim();
    if (!raw) return;
    setAuthorizingMcp(true);
    setMcpError("");
    try {
      const payload =
        oauthChallenge.auth_mode === "env_key" && oauthChallenge.env_key
          ? { env: { [oauthChallenge.env_key]: raw } }
          : { token: raw };
      const res = await authorizeMcpServer(oauthChallenge.server_id, payload);
      setMcpServers(res.servers);
      setMcpTools(res.tools);
      setMcpStatuses(res.statuses);
      const st = res.statuses[oauthChallenge.server_id];
      if (st?.connected) {
        toast.push("ok", `${oauthChallenge.server_name} authorized & connected (${st.tool_count ?? 0} tools)`);
        setOauthChallenge(null);
        setAuthTokenInput("");
      } else {
        setMcpError(st?.error || "Authorization saved, but server connection failed.");
      }
    } catch (err) {
      const msg = errorMessage(err, "Failed to authorize server");
      setMcpError(msg);
      toast.push("error", msg);
    } finally {
      setAuthorizingMcp(false);
    }
  };

  useEffect(() => {
    if (!oauthWaitingId) return;
    let active = true;
    const finishOAuth = async (serverId: string) => {
      try {
        const res = await getMcpServers();
        if (!active) return false;
        setMcpServers(res.servers);
        setMcpTools(res.tools);
        setMcpStatuses(res.statuses);
        const st = res.statuses[serverId];
        if (st?.connected) {
          setOauthWaitingId(null);
          setOauthChallenge(null);
          setMcpMsg(`Connected ${serverId} (${st.tool_count ?? 0} live tools)!`);
          toast.push("ok", `Connected ${serverId} (${st.tool_count ?? 0} live tools)`);
          return true;
        }
      } catch {
        // ignore transient poll error
      }
      return false;
    };

    const onMsg = (ev: MessageEvent) => {
      const d = ev.data as { type?: string; server_id?: string; ok?: boolean } | null;
      if (d?.type === "ultron-mcp-oauth-complete" && d.server_id === oauthWaitingId) {
        void finishOAuth(d.server_id);
      }
    };
    window.addEventListener("message", onMsg);
    const poll = window.setInterval(() => {
      void finishOAuth(oauthWaitingId);
    }, 2000);
    const stopTimeout = window.setTimeout(() => {
      if (active) setOauthWaitingId(null);
    }, 90_000);

    return () => {
      active = false;
      window.removeEventListener("message", onMsg);
      window.clearInterval(poll);
      window.clearTimeout(stopTimeout);
    };
  }, [oauthWaitingId, toast]);

  useEffect(() => {
    if (tab === "mcp" && isAdmin && mktItems.length === 0 && !mktLoading) {
      void loadMarketplace("", "all");
    }
  }, [tab, isAdmin, mktItems.length, mktLoading, loadMarketplace]);

  const handleImportClaudeJson = async () => {
    const clean = mcpClaudeJson.trim();
    if (!clean) return;
    setMcpSaving(true);
    setMcpError("");
    setMcpMsg("");
    try {
      const res = await importClaudeMcpJson(clean);
      setMcpServers(res.servers);
      setMcpTools(res.tools);
      setMcpStatuses(res.statuses);
      setMcpMsg("Imported Claude mcpServers JSON and connected enabled servers.");
      toast.push("ok", "Imported Claude MCP JSON");
    } catch (e) {
      const msg = errorMessage(e, "Invalid Claude mcpServers JSON");
      setMcpError(msg);
      toast.push("error", msg);
    } finally {
      setMcpSaving(false);
    }
  };

  const applyMcpPreset = (presetId: string) => {
    const preset = MCP_PRESETS.find((p) => p.id === presetId);
    if (!preset) return;
    setEditingMcpId(null);
    setMcpFormName(preset.label);
    setMcpFormTransport(preset.transport);
    setMcpFormCommand(preset.command ?? "");
    setMcpFormArgs(formatArgsString(preset.args));
    setMcpFormUrl(preset.url ?? "");
    setMcpFormTimeout("30");
    setMcpFormEnvRows([]);
    setMcpFormHeaderRows([]);
    toast.push("info", `Loaded preset: ${preset.label}`);
  };

  const startEditMcpServer = (srv: McpServerConfig) => {
    setEditingMcpId(srv.id);
    setMcpFormName(srv.name);
    setMcpFormTransport(srv.transport);
    setMcpFormCommand(srv.command ?? "");
    setMcpFormArgs(formatArgsString(srv.args));
    setMcpFormUrl(srv.url ?? "");
    setMcpFormTimeout(String(srv.timeout_seconds ?? 30));
    setMcpFormEnvRows(createMcpKeyValueRows(srv.env));
    setMcpFormHeaderRows(createMcpKeyValueRows(srv.headers));
    setMcpError("");
    setMcpMsg("");
  };

  const persistMcpServers = async (nextServers: McpServerConfig[], successText: string) => {
    setMcpSaving(true);
    setMcpError("");
    setMcpMsg("");
    try {
      const res = await saveMcpServers(nextServers);
      setMcpServers(res.servers);
      if (res.tools.length > 0 || Object.keys(res.statuses).length > 0) {
        setMcpTools(res.tools);
        setMcpStatuses(res.statuses);
      }
      setMcpMsg(successText);
      toast.push("ok", successText);
    } catch (e) {
      const msg = errorMessage(e, "Failed to save MCP servers");
      setMcpError(msg);
      toast.push("error", msg);
    } finally {
      setMcpSaving(false);
    }
  };

  const handleSaveMcpForm = async (e: FormEvent) => {
    e.preventDefault();
    setMcpError("");
    const name = mcpFormName.trim();
    if (!name) {
      setMcpError("Server name is required.");
      return;
    }
    if (mcpFormTransport === "stdio" && !mcpFormCommand.trim()) {
      setMcpError("Command is required for stdio MCP servers.");
      return;
    }
    if (mcpFormTransport !== "stdio" && !mcpFormUrl.trim()) {
      setMcpError("URL is required for SSE / Streamable HTTP MCP servers.");
      return;
    }
    const id = editingMcpId ?? name.toLowerCase().replace(/[^a-z0-9_-]+/g, "-");
    const existing = mcpServers.find((s) => s.id === id);
    const parsedTimeout = Number(mcpFormTimeout);
    const serverConfig: McpServerConfig = {
      id,
      name,
      transport: mcpFormTransport,
      enabled: existing ? existing.enabled : true,
      timeout_seconds: Number.isFinite(parsedTimeout) && parsedTimeout > 0 ? parsedTimeout : 30,
      ...(mcpFormTransport === "stdio"
        ? {
            command: mcpFormCommand.trim(),
            args: parseArgsString(mcpFormArgs),
            env: buildMcpSecretMap(mcpFormEnvRows),
          }
        : {
            url: mcpFormUrl.trim(),
            headers: buildMcpSecretMap(mcpFormHeaderRows),
          }),
    };
    const nextServers = upsertMcpServer(mcpServers, serverConfig);
    await persistMcpServers(nextServers, editingMcpId ? `Updated MCP server "${name}"` : `Added MCP server "${name}"`);
    resetMcpForm();
  };

  const handleToggleMcpServer = async (srv: McpServerConfig) => {
    const next = upsertMcpServer(mcpServers, { ...srv, enabled: !srv.enabled });
    await persistMcpServers(next, `${srv.name} ${!srv.enabled ? "enabled" : "disabled"}`);
  };

  const handleDeleteMcpServer = async (srv: McpServerConfig) => {
    const next = removeMcpServer(mcpServers, srv.id);
    await persistMcpServers(next, `Removed MCP server "${srv.name}"`);
    if (editingMcpId === srv.id) resetMcpForm();
  };

  const handleTestMcpServer = async (srv: McpServerConfig) => {
    setTestingServerId(srv.id);
    setMcpError("");
    setMcpStatuses((prev) => ({
      ...prev,
      [srv.id]: {
        ...(prev[srv.id] ?? { server_id: srv.id, connected: false }),
        status: "testing",
      },
    }));
    try {
      const res = await testMcpServer(srv.id);
      setMcpStatuses((prev) => ({
        ...prev,
        [srv.id]: res.status ?? {
          server_id: srv.id,
          connected: res.ok,
          status: res.ok ? "connected" : "error",
          latency_ms: res.latency_ms,
          error: res.error,
          tool_count: res.tools.length,
        },
      }));
      if (res.tools.length > 0) {
        setMcpTools((prev) => [...prev.filter((t) => t.server_id !== srv.id), ...res.tools]);
      }
      if (res.ok) {
        toast.push(
          "ok",
          `${srv.name}: connected (${res.tools.length} tools${res.latency_ms != null ? `, ${Math.round(res.latency_ms)}ms` : ""})`,
        );
      } else {
        toast.push("error", res.error || `${srv.name}: connection test failed`);
      }
    } catch (e) {
      const msg = errorMessage(e, `Failed to test ${srv.name}`);
      setMcpStatuses((prev) => ({
        ...prev,
        [srv.id]: {
          server_id: srv.id,
          connected: false,
          status: "error",
          error: msg,
        },
      }));
      toast.push("error", msg);
    } finally {
      setTestingServerId(null);
    }
  };

  const handleToggleMcpTool = async (serverId: string, tool: McpToolInfo) => {
    const key = `${serverId}:${tool.name}`;
    const nextEnabled = !tool.enabled;
    setTogglingToolKey(key);
    try {
      const res = await toggleMcpTool(serverId, tool.name, nextEnabled);
      setMcpTools((prev) => toggleMcpToolInList(prev, serverId, tool.name, res.enabled));
      toast.push("ok", `${tool.name} ${res.enabled ? "enabled" : "disabled"}`);
    } catch (e) {
      toast.push("error", errorMessage(e, `Failed to toggle ${tool.name}`));
    } finally {
      setTogglingToolKey(null);
    }
  };

  const handleHaltOrResume = async () => {
    setSwarmSaving(true);
    setSwarmError("");
    try {
      const nextGov = governor.global_halted
        ? await resumeAllAi()
        : await haltAllAi(haltReasonInput.trim() || "Manual admin kill-switch");
      setGovernor(nextGov);
      toast.push("ok", nextGov.global_halted ? "Global AI Kill-Switch ENGAGED" : "AI Swarm resumed");
      if (!nextGov.global_halted) setHaltReasonInput("");
    } catch (e) {
      const msg = errorMessage(e, "Failed to update Global AI Kill-Switch");
      setSwarmError(msg);
      toast.push("error", msg);
    } finally {
      setSwarmSaving(false);
    }
  };

  const handlePrivacyModeChange = async (mode: PrivacyMode) => {
    if (governor.privacy_mode === mode) return;
    setSwarmSaving(true);
    setSwarmError("");
    try {
      const nextGov = await updateGovernorPolicy({ privacy_mode: mode });
      setGovernor(nextGov);
      toast.push("ok", mode === "local_only" ? "Local-Only Lock enabled" : "Balanced privacy mode enabled");
    } catch (e) {
      const msg = errorMessage(e, "Failed to update privacy mode");
      setSwarmError(msg);
      toast.push("error", msg);
    } finally {
      setSwarmSaving(false);
    }
  };

  const handleBudgetSave = async (e: FormEvent) => {
    e.preventDefault();
    const parsed = Number(budgetInput);
    if (!Number.isFinite(parsed) || parsed <= 0) {
      setSwarmError("Daily budget must be a positive USD amount.");
      return;
    }
    setSwarmSaving(true);
    setSwarmError("");
    try {
      const nextGov = await updateGovernorPolicy({ daily_budget_usd: parsed });
      setGovernor(nextGov);
      setBudgetInput(nextGov.daily_budget_usd.toFixed(2));
      toast.push("ok", `Daily AI budget set to $${nextGov.daily_budget_usd.toFixed(2)}`);
    } catch (e) {
      const msg = errorMessage(e, "Failed to update daily budget");
      setSwarmError(msg);
      toast.push("error", msg);
    } finally {
      setSwarmSaving(false);
    }
  };

  const handleToggleSwarmAgent = async (agent: SwarmAgent) => {
    const updated = toggleSwarmAgent(swarmAgents, agent.id);
    setSwarmAgents(updated);
    setSwarmSaving(true);
    setSwarmError("");
    try {
      const res = await saveSwarmAgents(updated);
      if (res.agents.length > 0) setSwarmAgents(res.agents);
      setGovernor(res.governor);
      toast.push("ok", `${agent.name} ${!agent.enabled ? "enabled" : "disabled"}`);
    } catch (e) {
      setSwarmAgents(swarmAgents);
      const msg = errorMessage(e, `Failed to update ${agent.name}`);
      setSwarmError(msg);
      toast.push("error", msg);
    } finally {
      setSwarmSaving(false);
    }
  };

  const handleAddCustomAgent = async (e: FormEvent) => {
    e.preventDefault();
    const cleanName = customAgentName.trim();
    if (!cleanName) {
      setSwarmError("Custom agent name is required.");
      return;
    }
    const roleSlug = (customAgentRole.trim() || cleanName).toLowerCase().replace(/\s+/g, "_");
    const nextAgent: SwarmAgent = {
      id: roleSlug,
      name: cleanName,
      role: roleSlug,
      enabled: true,
      execution_mode: customAgentMode,
      model: customAgentModel.trim() || undefined,
      endpoint_url: customAgentEndpoint.trim() || undefined,
      capabilities: ["custom_a2a"],
      is_custom: true,
    };
    const updated = upsertSwarmAgent(swarmAgents, nextAgent);
    setSwarmSaving(true);
    setSwarmError("");
    try {
      const res = await saveSwarmAgents(updated);
      setSwarmAgents(res.agents.length > 0 ? res.agents : updated);
      setGovernor(res.governor);
      setCustomAgentName("");
      setCustomAgentRole("");
      setCustomAgentModel("");
      setCustomAgentEndpoint("");
      setShowAddAgentForm(false);
      toast.push("ok", `Added custom A2A agent "${cleanName}"`);
    } catch (e) {
      const msg = errorMessage(e, "Failed to save custom A2A agent");
      setSwarmError(msg);
      toast.push("error", msg);
    } finally {
      setSwarmSaving(false);
    }
  };

  const handleRemoveSwarmAgent = async (agent: SwarmAgent) => {
    if (!window.confirm(`Remove custom agent "${agent.name}"?`)) return;
    setSwarmSaving(true);
    setSwarmError("");
    try {
      const updated = swarmAgents.filter((a) => a.id !== agent.id);
      const res = await saveSwarmAgents(updated);
      setSwarmAgents(res.agents.length > 0 ? res.agents : updated);
      setGovernor(res.governor);
      toast.push("ok", `Removed ${agent.name}`);
    } catch (e) {
      const msg = errorMessage(e, `Failed to remove ${agent.name}`);
      setSwarmError(msg);
      toast.push("error", msg);
    } finally {
      setSwarmSaving(false);
    }
  };

  const handleRunSwarmGoal = async (e: FormEvent) => {
    e.preventDefault();
    const goal = swarmGoalInput.trim();
    if (!goal) return;
    setSwarmRunning(true);
    setSwarmError("");
    try {
      const res = await runSwarmGoal(goal);
      setSwarmRunResult(res);
      toast.push(
        res.halted ? "error" : "ok",
        res.halted ? "Swarm run blocked by Global Governor" : `Swarm completed (${formatConfidencePct(res.verification.confidence)} confidence)`,
      );
      void loadSwarm();
    } catch (e) {
      const msg = errorMessage(e, "Swarm delegation failed");
      setSwarmError(msg);
      toast.push("error", msg);
    } finally {
      setSwarmRunning(false);
    }
  };

  return (
    <section className="page">
      <header className="page-head">
        <h2>Settings</h2>
      </header>

      <div className="tabs" role="tablist" aria-label="Settings sections">
        {availableTabs.map((item, idx) => (
          <button title="Open this settings section"
            key={item.id}
            ref={(el) => {
              tabRefs.current[item.id] = el;
            }}
            id={`settings-tab-${item.id}`}
            type="button"
            role="tab"
            aria-selected={tab === item.id}
            tabIndex={tab === item.id ? 0 : -1}
            className={tab === item.id ? "active" : ""}
            onClick={() => setTab(item.id)}
            onKeyDown={(e) => onTabKeyDown(e, idx)}
          >
            {item.label}
          </button>
        ))}
      </div>

      <div role="tabpanel" aria-labelledby={`settings-tab-${tab}`}>

      {tab === "general" && (
        <>
          <div className="card">
            <h3>Appearance</h3>
            <div className="row">
              <button title="Use dark colours" className={theme === "dark" ? "primary" : "ghost"} onClick={() => pick("dark")}>
                <Icon name="moon" /> Dark
              </button>
              <button title="Use light colours" className={theme === "light" ? "primary" : "ghost"} onClick={() => pick("light")}>
                <Icon name="sun" /> Light
              </button>
            </div>
          </div>

          <div className="card">
            <h3>&ldquo;Hey Ultron&rdquo; Wake Word &amp; Neural VAD</h3>
            <p className="muted small" style={{ marginBottom: 12 }}>
              Hands-free wake word detection and neural Voice Activity Detection (persisted locally on this device).
            </p>
            <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <label className="row between" style={{ cursor: "pointer" }}>
                <span>Enable &ldquo;Hey Ultron&rdquo; Wake Word</span>
                <input
                  type="checkbox"
                  checked={voicePrefs.wakeWordEnabled}
                  onChange={(e) => {
                    const updated = saveVoicePreferences({ wakeWordEnabled: e.target.checked });
                    setVoicePrefs(updated);
                    window.dispatchEvent(new CustomEvent("ultron:voice-prefs-changed", { detail: updated }));
                    toast.push("info", updated.wakeWordEnabled ? "Wake word enabled" : "Wake word disabled");
                  }}
                />
              </label>
              <label className="row between" style={{ cursor: "pointer" }}>
                <span>Enable Neural VAD (auto end-of-speech)</span>
                <input
                  type="checkbox"
                  checked={voicePrefs.neuralVadEnabled}
                  onChange={(e) => {
                    const updated = saveVoicePreferences({ neuralVadEnabled: e.target.checked });
                    setVoicePrefs(updated);
                  }}
                />
              </label>
              <label className="row between">
                <span>VAD Sensitivity ({Math.round(voicePrefs.vadSensitivity * 100)}%)</span>
                <input
                  type="range"
                  min={0.1}
                  max={1}
                  step={0.05}
                  value={voicePrefs.vadSensitivity}
                  onChange={(e) => {
                    const updated = saveVoicePreferences({ vadSensitivity: Number(e.target.value) });
                    setVoicePrefs(updated);
                  }}
                  style={{ width: 180 }}
                />
              </label>
            </div>
          </div>

          <div className="card">
            <div className="row between" style={{ marginBottom: 8 }}>
              <div>
                <h3 style={{ margin: 0 }}>Per-App Contextual Notes</h3>
                <p className="muted small" style={{ margin: "4px 0 0" }}>
                  Attach custom workflow rules per app (e.g. Outlook, Chrome, VS Code). Only matching app notes are injected when ULTRON plans a task.
                </p>
              </div>
              <button title="Load the app rules again"
                type="button"
                className="ghost"
                onClick={() => {
                  void getAppNotes().then((n) => setAppNotes(n)).catch(() => {});
                }}
              >
                Refresh
              </button>
            </div>

            <div className="row wrap" style={{ gap: 8, marginBottom: 12 }}>
              <input
                type="text"
                value={newNoteApp}
                onChange={(e) => setNewNoteApp(e.target.value)}
                placeholder="App name (e.g. chrome, outlook, excel)"
                style={{ width: 220 }}
              />
              <input
                type="text"
                value={newNoteText}
                onChange={(e) => setNewNoteText(e.target.value)}
                placeholder="Rule / hint (e.g. Always press Ctrl+K before searching)"
                style={{ flex: 1, minWidth: 240 }}
              />
              <button title="Save this rule: ULTRON follows it when it works in that app"
                type="button"
                className="primary"
                disabled={appNotesSaving || !newNoteApp.trim() || !newNoteText.trim()}
                onClick={() => {
                  const app = newNoteApp.trim();
                  const note = newNoteText.trim();
                  if (!app || !note) return;
                  setAppNotesSaving(true);
                  void addAppNote(app, note)
                    .then((res) => {
                      const key = res.key || app.toLowerCase();
                      setAppNotes((prev) => ({ ...prev, [key]: res.notes }));
                      setNewNoteText("");
                      toast.push("info", `Saved note for ${key}`);
                    })
                    .catch((err) => {
                      toast.push("error", errorMessage(err));
                    })
                    .finally(() => setAppNotesSaving(false));
                }}
              >
                {appNotesSaving ? "Saving..." : "Add Rule"}
              </button>
            </div>

            {Object.keys(appNotes).length === 0 ? (
              <p className="muted small">No per-app rules saved yet.</p>
            ) : (
              <div className="stack" style={{ gap: 8 }}>
                {Object.entries(appNotes).map(([appKey, items]) => (
                  <div
                    key={appKey}
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "flex-start",
                      gap: 12,
                      padding: "8px 10px",
                      borderRadius: 8,
                      border: "1px solid var(--border)",
                      background: "rgba(255,255,255,0.02)",
                    }}
                  >
                    <div>
                      <strong style={{ fontSize: "0.85rem" }}>{appKey}</strong>
                      <ul style={{ margin: "4px 0 0", paddingLeft: 18 }}>
                        {items.map((txt, idx) => (
                          <li key={idx} className="muted small">
                            {txt}
                          </li>
                        ))}
                      </ul>
                    </div>
                    <button title="Delete the rule for this app"
                      type="button"
                      className="ghost danger-btn"
                      style={{ fontSize: "0.75rem", padding: "3px 8px" }}
                      onClick={() => {
                        void deleteAppNote(appKey)
                          .then(() => {
                            setAppNotes((prev) => {
                              const copy = { ...prev };
                              delete copy[appKey];
                              return copy;
                            });
                            toast.push("info", `Removed notes for ${appKey}`);
                          })
                          .catch((err) => toast.push("error", errorMessage(err)));
                      }}
                    >
                      Clear
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>

          <LearnedRulesCard />

          <div className="card">
            <h3>Account</h3>
            <dl>
              <dt>Name</dt>
              <dd>{user?.name}</dd>
              <dt>Email</dt>
              <dd>{user?.email}</dd>
              <dt>Role</dt>
              <dd>{user?.role}</dd>
            </dl>
          </div>

          <div className="card">
            <h3>Connection</h3>
            <dl>
              <dt>API</dt>
              <dd>{CONFIG.API_BASE_URL}</dd>
              <dt>WebSocket</dt>
              <dd>{CONFIG.WS_BASE_URL}</dd>
              <dt>Runtime</dt>
              <dd>{isTauri() ? "Desktop (Tauri)" : "Browser"}</dd>
            </dl>
            <div className="row">
              <button title="Test whether the ULTRON backend answers" className="ghost" onClick={() => void test()}>
                Test connection
              </button>
              <span className="muted">{ping}</span>
            </div>
          </div>

          <div className="card">
            <h3>Local data</h3>
            <p className="muted small">Starts a fresh conversation id. You stay signed in.</p>
            <div className="row">
              <button title="Forget the current chat and start a new one"
                className="ghost"
                onClick={() => {
                  localStorage.removeItem("nexus_conversation_id");
                  setCleared(true);
                }}
              >
                Reset conversation
              </button>
              {cleared && <span className="ok">Done. Open Chat and press New chat.</span>}
            </div>
          </div>
        </>
      )}

      {tab === "security" && (
        <div className="card">
          <h3>Security & Password</h3>
          <p className="muted small">
            Update your account password. Passwords must be at least 8 characters long and contain uppercase, lowercase, a number, and a special character.
          </p>

          <form onSubmit={handleChangePasswordSubmit} style={{ maxWidth: 420, marginTop: "1rem" }}>
            <div style={{ marginBottom: "1rem" }}>
              <label style={{ display: "block", marginBottom: 4, fontSize: "0.875rem" }}>
                Current password
              </label>
              <div style={{ position: "relative", display: "flex", alignItems: "center" }}>
                <input
                  type={showCurrentPwd ? "text" : "password"}
                  value={currentPwd}
                  onChange={(e) => setCurrentPwd(e.target.value)}
                  placeholder="Enter current password"
                  required
                  style={{ width: "100%", paddingRight: "2.5rem" }}
                />
                <button title="Show or hide the password"
                  type="button"
                  className="ghost"
                  onClick={() => setShowCurrentPwd(!showCurrentPwd)}
                  style={{ position: "absolute", right: 6, padding: "4px 8px", fontSize: "0.75rem" }}
                >
                  {showCurrentPwd ? "Hide" : "Show"}
                </button>
              </div>
            </div>

            <div style={{ marginBottom: "1rem" }}>
              <label style={{ display: "block", marginBottom: 4, fontSize: "0.875rem" }}>
                New password
              </label>
              <div style={{ position: "relative", display: "flex", alignItems: "center" }}>
                <input
                  type={showNewPwd ? "text" : "password"}
                  value={newPwd}
                  onChange={(e) => setNewPwd(e.target.value)}
                  placeholder="Enter at least 8 characters"
                  minLength={8}
                  required
                  style={{ width: "100%", paddingRight: "2.5rem" }}
                />
                <button title="Show or hide the password"
                  type="button"
                  className="ghost"
                  onClick={() => setShowNewPwd(!showNewPwd)}
                  style={{ position: "absolute", right: 6, padding: "4px 8px", fontSize: "0.75rem" }}
                >
                  {showNewPwd ? "Hide" : "Show"}
                </button>
              </div>
            </div>

            <div style={{ marginBottom: "1rem" }}>
              <label style={{ display: "block", marginBottom: 4, fontSize: "0.875rem" }}>
                Confirm new password
              </label>
              <input
                type="password"
                value={confirmPwd}
                onChange={(e) => setConfirmPwd(e.target.value)}
                placeholder="Repeat new password"
                minLength={8}
                required
                style={{ width: "100%" }}
              />
            </div>

            {pwdMsg && <div className="ok" style={{ marginBottom: "1rem" }}>{pwdMsg}</div>}
            {pwdError && <div className="alert" style={{ marginBottom: "1rem" }}>{pwdError}</div>}

            <button title="Change your password" type="submit" className="primary" disabled={pwdBusy}>
              {pwdBusy ? "Updating password..." : "Update password"}
            </button>
          </form>

          <div style={{ marginTop: "1.5rem", borderTop: "1px solid var(--line-solid)", paddingTop: "1rem" }}>
            <h4>Memory Vault</h4>
            <p className="muted small">
              The Memory Vault protects your encrypted personal memory: contacts and notes.
              The key lives in server RAM and is wiped after 30 minutes idle. It does not store client-side data or API keys.
            </p>
          </div>
        </div>
      )}

      {tab === "privacy" && (
        <>
        <div className="card presence-settings-card">
          <div className="row between" style={{ alignItems: "flex-start", gap: "1rem" }}>
            <div>
              <h3 style={{ display: "flex", alignItems: "center", gap: "8px", marginBottom: "4px" }}>
                <Icon name="camera" size={18} />
                <span>Owner Vision Presence (Opt-In)</span>
              </h3>
              <p className="muted small" style={{ margin: 0 }}>
                Camera only activates when enabled; 100% local matching.
              </p>
            </div>
            <label
              className="presence-toggle-label"
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: "8px",
                cursor: presenceBusy ? "not-allowed" : "pointer",
                fontWeight: 600,
              }}
            >
              <input
                type="checkbox"
                checked={presenceStatus.enabled}
                disabled={presenceBusy}
                onChange={(e) => void handleTogglePresence(e.target.checked)}
                aria-label="Enable Owner Vision Presence"
              />
              <span>{presenceStatus.enabled ? "ON" : "OFF"}</span>
            </label>
          </div>

          <div className="row wrap" style={{ gap: "0.75rem", marginTop: "1rem", alignItems: "center" }}>
            <span className={`pill ${presenceStatus.enrolled ? "pill-ok" : "pill-muted"}`}>
              {presenceStatus.enrolled ? "Face Profile Enrolled" : "No Face Profile"}
            </span>
            {presenceStatus.enrolled_at && (
              <span className="muted small">
                Enrolled: {new Date(presenceStatus.enrolled_at).toLocaleString()}
              </span>
            )}
          </div>

          <div className="row wrap" style={{ gap: "0.75rem", marginTop: "1rem" }}>
            <button title="Take one webcam picture so ULTRON can recognise you"
              type="button"
              className="primary"
              disabled={presenceBusy}
              onClick={() => void handleEnrollFace()}
            >
              <Icon name="camera" size={15} />
              <span>{presenceBusy ? "Capturing..." : "Enroll My Face (Webcam)"}</span>
            </button>
            <button title="Delete your saved face"
              type="button"
              className="ghost danger"
              disabled={presenceBusy || !presenceStatus.enrolled}
              onClick={() => void handleClearFace()}
            >
              <Icon name="trash" size={15} />
              <span>Clear Face Profile</span>
            </button>
          </div>

          {presenceError && (
            <div className="alert" style={{ marginTop: "0.75rem", marginBottom: 0 }}>
              {presenceError}
            </div>
          )}
          {presenceMsg && !presenceError && (
            <p className="ok small" style={{ marginTop: "0.75rem", marginBottom: 0 }}>
              {presenceMsg}
            </p>
          )}
        </div>

        <div className="card">
          <div className="row wrap" style={{ justifyContent: "space-between", alignItems: "center", gap: "0.5rem" }}>
            <div>
              <h3>Privacy & Shield</h3>
              <p className="muted small">
                Configure per-application allow-list and deny-list for desktop screen capture.
                Deny-listed apps are immediately scrubbed (0 cloud vision calls). Allow-listed apps bypass default sensitive checks.
              </p>
            </div>
            <button title="List the apps that are running now" type="button" className="ghost" onClick={() => void scanSystemApps()} disabled={scanningApps}>
              <Icon name="refresh" size={14} /> {scanningApps ? "Scanning..." : "Scan Running Apps"}
            </button>
          </div>

          <div style={{ marginTop: "1rem" }}>
            <h4>Deny-List (Always Block & Scrub)</h4>
            <div className="row wrap" style={{ gap: "0.5rem", marginBottom: "0.5rem" }}>
              <select
                aria-label="Select running app or website for Deny-List"
                value=""
                onChange={(e) => {
                  if (e.target.value) setNewDeny(e.target.value);
                }}
              >
                <option value="">-- Select running app / browser / service --</option>
                {systemAppOptions.map((opt) => (
                  <option key={`deny-${opt.value}`} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
              <input
                type="text"
                placeholder="App name or title keyword (e.g. signal, slack)"
                value={newDeny}
                onChange={(e) => setNewDeny(e.target.value)}
              />
              <button title="Block this app: ULTRON will not look at it" className="primary" onClick={addDeny} disabled={!privacyLoaded}>
                Add
              </button>
            </div>
            <div className="row wrap" style={{ gap: "0.5rem" }}>
              {privacy.denylist.map((item) => (
                <span
                  key={item}
                  className="tag"
                  style={{
                    display: "inline-flex",
                    alignItems: "center",
                    gap: "4px",
                    background: "rgba(239, 68, 68, 0.15)",
                    color: "#ef4444",
                    padding: "2px 8px",
                    borderRadius: "4px",
                  }}
                >
                  {item}
                  <button title="Remove this app from the blocked list"
                    style={{ border: "none", background: "none", cursor: "pointer", color: "inherit" }}
                    onClick={() => removeDeny(item)}
                  >
                    ×
                  </button>
                </span>
              ))}
              {privacy.denylist.length === 0 && <span className="muted small">No custom blocked apps</span>}
            </div>
          </div>

          <div style={{ marginTop: "1.5rem" }}>
            <h4>Allow-List (Exempt from Sensitive Shield)</h4>
            <div className="row wrap" style={{ gap: "0.5rem", marginBottom: "0.5rem" }}>
              <select
                aria-label="Select running app or website for Allow-List"
                value=""
                onChange={(e) => {
                  if (e.target.value) setNewAllow(e.target.value);
                }}
              >
                <option value="">-- Select running app / browser / service --</option>
                {systemAppOptions.map((opt) => (
                  <option key={`allow-${opt.value}`} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
              <input
                type="text"
                placeholder="App name or title keyword"
                value={newAllow}
                onChange={(e) => setNewAllow(e.target.value)}
              />
              <button title="Allow ULTRON to look at this app" className="primary" onClick={addAllow} disabled={!privacyLoaded}>
                Add
              </button>
            </div>
            <div className="row wrap" style={{ gap: "0.5rem" }}>
              {privacy.allowlist.map((item, idx) => {
                const label =
                  typeof item === "string"
                    ? item
                    : item.title_regex
                    ? `${item.process} (${item.title_regex})`
                    : item.process;
                return (
                  <span
                    key={idx}
                    className="tag"
                    style={{
                      display: "inline-flex",
                      alignItems: "center",
                      gap: "4px",
                      background: "rgba(34, 197, 94, 0.15)",
                      color: "#22c55e",
                      padding: "2px 8px",
                      borderRadius: "4px",
                    }}
                  >
                    {label}
                    <button title="Remove this app from the allowed list"
                      style={{ border: "none", background: "none", cursor: "pointer", color: "inherit" }}
                      onClick={() => removeAllow(item)}
                    >
                      ×
                    </button>
                  </span>
                );
              })}
              {privacy.allowlist.length === 0 && <span className="muted small">No custom allowed apps</span>}
            </div>
          </div>
        </div>
        </>
      )}

      {tab === "persona" && (
        <div className="card">
          <div className="row between" style={{ alignItems: "flex-start", marginBottom: "1rem" }}>
            <div>
              <h3>{BRAND.appName} Persona & Tone</h3>
              <p className="muted small">
                Customize {BRAND.appName}'s personality, humor level, language preference, and working banter.
              </p>
            </div>
            <button className="ghost danger" onClick={handleResetTone} disabled={!personaLoaded} title="Emergency reset to roast 0">
              Reset Tone
            </button>
          </div>

          {/* Safe Word Callout */}
          <div
            className="callout"
            style={{
              padding: "10px 14px",
              borderRadius: "8px",
              background: "rgba(99, 102, 241, 0.1)",
              border: "1px solid rgba(99, 102, 241, 0.3)",
              marginBottom: "1.5rem",
            }}
          >
            <strong>Emergency Safe Words:</strong> Say <code>bas kar</code> or <code>serious ho ja</code> at
            any time during chat or live voice to immediately lock {BRAND.appName} into serious mode (roast level 0).
          </div>

          {/* Locked until the stored settings arrive, so a quick click is not overwritten by them */}
          <fieldset disabled={!personaLoaded} style={{ border: "none", margin: 0, padding: 0, minWidth: 0 }}>
          {/* Quick Character Mode Presets */}
          <div style={{ marginBottom: "1.25rem" }}>
            <label style={{ display: "block", fontWeight: 600, marginBottom: "0.45rem" }}>
              Character Mode Presets
            </label>
            <div className="row wrap" style={{ gap: "8px" }}>
              {[
                { label: "Executive Assistant", roast: 0, opt23: false, banter: false, lang: "english" as const },
                { label: "Technical Mentor", roast: 1, opt23: false, banter: true, lang: "english" as const },
                { label: "Friendly Companion", roast: 1, opt23: false, banter: true, lang: "hinglish" as const },
                { label: "ULTRON Sovereign", roast: 2, opt23: true, banter: true, lang: "hinglish" as const },
              ].map((preset) => (
                <button title="Use this ready-made personality"
                  key={preset.label}
                  type="button"
                  className="chip"
                  onClick={() =>
                    setPersona((prev) => ({
                      ...prev,
                      enabled: true,
                      roast_level: preset.roast,
                      opt_in_roast_2_3: preset.opt23 || prev.opt_in_roast_2_3,
                      banter_while_working: preset.banter,
                      primary_language: preset.lang,
                    }))
                  }
                >
                  {preset.label}
                </button>
              ))}
            </div>
          </div>

          {/* Roast Level Slider */}
          <div style={{ marginBottom: "1.5rem" }}>
            <div className="row between" style={{ marginBottom: "0.5rem" }}>
              <label style={{ fontWeight: 600 }}>
                Roast Level: {persona.roast_level} — {ROAST_DESCRIPTIONS[persona.roast_level]?.name}
              </label>
              {persona.roast_level >= 2 && <span className="pill-ok">Spicy Unlocked</span>}
            </div>
            <input
              type="range"
              min="0"
              max="3"
              step="1"
              value={persona.roast_level}
              onChange={(e) => handleRoastSliderChange(parseInt(e.target.value, 10))}
              style={{ width: "100%", accentColor: "var(--accent)", cursor: "pointer" }}
            />
            <div className="row between muted small" style={{ marginTop: "4px" }}>
              <span>0: Serious</span>
              <span>1: Playful</span>
              <span>2: Witty {persona.opt_in_roast_2_3 ? "" : "🔒"}</span>
              <span>3: Savage but friendly {persona.opt_in_roast_2_3 ? "" : "🔒"}</span>
            </div>
            <p className="muted small" style={{ marginTop: "8px" }}>
              {ROAST_DESCRIPTIONS[persona.roast_level]?.desc}
            </p>
          </div>

          {/* Primary Language */}
          <div style={{ marginBottom: "1.5rem" }}>
            <label style={{ display: "block", fontWeight: 600, marginBottom: "0.4rem" }}>
              Primary Language
            </label>
            <select
              value={persona.primary_language}
              onChange={(e) =>
                setPersona((prev) => ({
                  ...prev,
                  primary_language: e.target.value as PersonaSettings["primary_language"],
                }))
              }
              style={{ width: "100%", padding: "8px 12px", borderRadius: "8px" }}
            >
              <option value="hinglish">Hinglish (Conversational)</option>
              <option value="english">English (Standard)</option>
              <option value="hindi">Hindi (Devanagari)</option>
            </select>
            <p className="muted small" style={{ marginTop: "4px" }}>
              Controls greetings, acknowledgment lines, and template responses.
            </p>
          </div>

          {/* Owner Nickname */}
          <div style={{ marginBottom: "1.5rem" }}>
            <label style={{ display: "block", fontWeight: 600, marginBottom: "0.4rem" }}>
              Owner Nickname
            </label>
            <input
              type="text"
              value={persona.owner_nickname}
              maxLength={32}
              onChange={(e) => handleNicknameChange(e.target.value)}
              placeholder="e.g. Boss, Master, Tony"
              style={{ width: "100%", borderColor: nicknameError ? "var(--bad)" : undefined }}
            />
            {nicknameError ? (
              <span className="error small" style={{ color: "var(--bad)", display: "block", marginTop: "4px" }}>
                {nicknameError}
              </span>
            ) : (
              <span className="muted small" style={{ display: "block", marginTop: "4px" }}>
                Must be 1-32 alphanumeric characters and spaces only (pattern: ^[a-zA-Z0-9 ]&#123;1,32&#125;$).
              </span>
            )}
          </div>

          {/* Banter While Working */}
          <div style={{ marginBottom: "1.5rem" }}>
            <label className="check" style={{ cursor: "pointer", fontWeight: 500 }}>
              <input
                type="checkbox"
                checked={persona.banter_while_working}
                onChange={(e) =>
                  setPersona((prev) => ({ ...prev, banter_while_working: e.target.checked }))
                }
              />
              Banter while working
            </label>
            <p className="muted small" style={{ marginTop: "4px", paddingLeft: "24px" }}>
              When enabled, {BRAND.appName} provides witty commentary during step execution. When disabled, progress updates remain silent.
            </p>
          </div>

          {/* Save Persona Button & Status */}
          <div className="row" style={{ gap: "1rem", alignItems: "center" }}>
            <button title="Save how ULTRON talks to you"
              className="primary"
              onClick={handleSavePersona}
              disabled={isSavingPersona || !!nicknameError}
            >
              {isSavingPersona ? "Saving..." : "Save Persona"}
            </button>
            {personaMsg && (
              <span
                style={{
                  color: personaMsg.includes("fail") || personaMsg.includes("error") ? "var(--bad)" : "var(--ok)",
                  fontSize: "14px",
                }}
              >
                {personaMsg}
              </span>
            )}
          </div>
          </fieldset>
        </div>
      )}

      {tab === "models" && isAdmin && (
        <div className="admin-config-stack">
          <div className="card">
            <div className="row between wrap" style={{ gap: "12px", marginBottom: "10px" }}>
              <div>
                <h3>Dynamic Model Priority Ordering</h3>
                <p className="muted small">
                  Configure fallback priority per pipeline. #1 is Primary; if it fails or times out, ULTRON cascades down the chain.
                </p>
              </div>
              <div className="row wrap">
                <button title="Search again for AI models: local ones and those of your cloud accounts" type="button" className="ghost" onClick={() => void handleScanOllama()} disabled={discovering}>
                  <Icon name="refresh" size={15} /> {discovering ? "Refreshing..." : "Refresh Live Models & Ollama"}
                </button>
                <button title="Save which model is tried first, second and so on"
                  type="button"
                  className="primary"
                  onClick={() => void handleSaveModels()}
                  disabled={modelsSaving || modelsLoading || !modelsDirty}
                >
                  {modelsSaving ? "Saving..." : modelsDirty ? "Save Priority Order *" : "Saved"}
                </button>
              </div>
            </div>

            {modelsError && <div className="alert" role="alert">{modelsError}</div>}
            {modelsMsg && <div className="ok" role="status">{modelsMsg}</div>}

            <div className="pipeline-pills" role="group" aria-label="Model pipelines">
              {MODEL_PIPELINES.map((p) => {
                const count = (pipelines[p.key] ?? []).length;
                return (
                  <button title="Show the models for this job"
                    key={p.key}
                    type="button"
                    className={`pipeline-pill ${activePipeline === p.key ? "active" : ""}`}
                    aria-pressed={activePipeline === p.key}
                    onClick={() => setActivePipeline(p.key)}
                  >
                    {p.label} <span className="pill-count">{count}</span>
                  </button>
                );
              })}
            </div>

            {discovered && (
              <div className="discovery-panel">
                <div className="row between wrap" style={{ marginBottom: "8px" }}>
                  <strong>
                    Local Ollama ({discovered.host || "127.0.0.1:11434"}):{" "}
                    {discovered.reachable ? `${discovered.models.length} model(s) found` : "Not reachable"}
                    {" · "}
                    freeLLMModels:{" "}
                    {discovered.cloud_providers?.freeLLMModels?.gateway_online
                      ? (discovered.cloud_providers.freeLLMModels.is_configured ? "Connected" : "Online (Key Needed)")
                      : "Offline"}
                  </strong>
                  <button title="Close the list of found models" type="button" className="ghost" style={{ padding: "2px 8px", fontSize: "12px" }} onClick={() => setDiscovered(null)}>
                    Dismiss
                  </button>
                </div>
                {discovered.error && <p className="bad-text small">{discovered.error}</p>}
                {discovered.cloud_providers?.freeLLMModels?.error && (
                  <p className="muted small" style={{ color: "var(--warn)" }}>
                    freeLLMModels: {discovered.cloud_providers.freeLLMModels.error}
                  </p>
                )}
                {discovered.models.length > 0 && (
                  <div className="discovery-grid">
                    {discovered.models.map((m) => (
                      <div key={m.name} className="discovery-item">
                        <div className="discovery-meta">
                          <div className="mono-model">{m.name}</div>
                          <div className="row wrap" style={{ gap: "4px", marginTop: "4px" }}>
                            {m.capabilities.map((c) => (
                              <span key={c} className={`cap-pill cap-${c}`}>{c}</span>
                            ))}
                          </div>
                        </div>
                        <button title="Add this model to the list" type="button" className="ghost" onClick={() => handleAddDiscoveredModel(m)}>
                          + Add
                        </button>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}

            {modelsLoading && !modelsLoaded ? (
              <p className="muted">Loading model chains...</p>
            ) : activeChain.length === 0 ? (
              <p className="muted">No models configured for this pipeline yet. Add one below or scan local Ollama.</p>
            ) : (
              <ol className="priority-list">
                {activeChain.map((entry, idx) => {
                  const local = isLocalProvider(entry);
                  const testKey = `${activePipeline}:${idx}:${entry.provider}:${entry.model}`;
                  const testRes = testResults[testKey];
                  const isTesting = testingRowKey === testKey;
                  return (
                    <li key={`${entry.provider}:${entry.model}:${idx}`} className={`priority-row ${!entry.enabled ? "disabled" : ""}`}>
                      <div className="priority-row-main">
                        <span className={`rank-badge ${idx === 0 ? "primary-rank" : ""}`}>
                          #{entry.priority} {idx === 0 ? "Primary" : `Fallback ${idx}`}
                        </span>
                        <span className={`locality-badge ${local ? "local" : "cloud"}`}>{local ? "Local" : "Cloud"}</span>
                        <span className="provider-tag">{entry.provider}</span>
                        <div className="priority-model-info">
                          {(() => {
                            const opts = getLiveModelOptions(discovered, entry.provider, activePipeline);
                            const allOpts = opts.includes(entry.model) ? opts : [entry.model, ...opts];
                            return allOpts.length > 0 ? (
                              <select
                                aria-label={`Select model for ${entry.provider}`}
                                value={entry.model}
                                onChange={(e) => {
                                  const nextModel = e.target.value;
                                  updateActiveChain((c) => updateEntry(c, idx, { model: nextModel }));
                                }}
                                style={{ padding: "4px 8px", fontSize: "0.85rem", minWidth: "190px" }}
                              >
                                {allOpts.map((mId) => (
                                  <option key={mId} value={mId}>{mId}</option>
                                ))}
                              </select>
                            ) : (
                              <span className="mono-model">{entry.model}</span>
                            );
                          })()}
                          {entry.base_url && <span className="muted small">{entry.base_url}</span>}
                        </div>
                      </div>
                      <div className="priority-row-controls">
                        <label className="timeout-field small muted">
                          <span>Timeout</span>
                          <input
                            // Not bound to the saved value, so the box can be emptied while typing a new number.
                            key={`${activePipeline}-${entry.provider}-${entry.model}-${idx}`}
                            type="number"
                            min={1}
                            max={300}
                            defaultValue={entry.timeout_seconds ?? 25}
                            onChange={(e) => {
                              const val = Number(e.target.value);
                              if (!e.target.value || !Number.isFinite(val) || val < 1 || val > 300) return;
                              updateActiveChain((c) => updateEntry(c, idx, { timeout_seconds: val }));
                            }}
                            onBlur={(e) => {
                              e.target.value = String(entry.timeout_seconds ?? 25);
                            }}
                          />
                          <span>s</span>
                        </label>
                        <label className="check" style={{ cursor: "pointer" }}>
                          <input
                            type="checkbox"
                            checked={entry.enabled}
                            onChange={() => updateActiveChain((c) => toggleEnabled(c, idx))}
                          />
                          <span className="small">Enabled</span>
                        </label>
                        <button type="button" className="ghost" disabled={idx === 0} onClick={() => updateActiveChain((c) => moveUp(c, idx))} title="Move Up">↑</button>
                        <button type="button" className="ghost" disabled={idx === activeChain.length - 1} onClick={() => updateActiveChain((c) => moveDown(c, idx))} title="Move Down">↓</button>
                        <button title="Send a short test to this model" type="button" className="ghost" disabled={isTesting} onClick={() => void handleTestModelRow(entry, idx)}>
                          {isTesting ? "Testing..." : "Test"}
                        </button>
                        {testRes && (
                          <span className={`test-result-pill ${testRes.ok ? "ok" : "bad"}`} title={testRes.error || testRes.reply_preview}>
                            {testRes.ok ? `OK (${testRes.latency_ms ?? "?"}ms)` : testRes.error || "Failed"}
                          </span>
                        )}
                        <button type="button" className="ghost danger-btn" onClick={() => updateActiveChain((c) => removeEntry(c, idx))} title="Remove">
                          <Icon name="trash" size={14} />
                        </button>
                      </div>
                    </li>
                  );
                })}
              </ol>
            )}
          </div>

          <div className="card">
            <div className="row between wrap" style={{ gap: "8px", marginBottom: "8px" }}>
              <div>
                <h3>freeLLMModels Centralized Gateway (FreeLLMAPI.exe)</h3>
                <p className="muted small">
                  Route ULTRON through your local centralized FreeLLMAPI token gateway so all free models appear live in the dropdowns above.
                </p>
              </div>
              <span
                className={`pill ${
                  discovered?.cloud_providers?.freeLLMModels?.gateway_online && discovered?.cloud_providers?.freeLLMModels?.is_configured
                    ? "pill-ok"
                    : discovered?.cloud_providers?.freeLLMModels?.gateway_online
                      ? "pill-warn"
                      : ""
                }`}
              >
                <i />
                {discovered?.cloud_providers?.freeLLMModels?.gateway_online
                  ? discovered?.cloud_providers?.freeLLMModels?.is_configured
                    ? "Gateway Connected"
                    : "Gateway Online · Set Key"
                  : "Gateway Check Pending"}
              </span>
            </div>
            <form onSubmit={(e) => void handleConnectFreeLlm(e)} className="row wrap" style={{ gap: "10px", alignItems: "flex-end" }}>
              <label className="field" style={{ flex: "1 1 240px" }}>
                Gateway Base URL
                <input
                  value={freeLlmUrl}
                  onChange={(e) => setFreeLlmUrl(e.target.value)}
                  placeholder="http://127.0.0.1:31415/v1"
                />
              </label>
              <label className="field" style={{ flex: "1 1 240px" }}>
                FreeLLMAPI Key (saved to FREE_LLM_MODELS_API_KEY)
                <input
                  type="password"
                  value={freeLlmKey}
                  onChange={(e) => setFreeLlmKey(e.target.value)}
                  placeholder={discovered?.cloud_providers?.freeLLMModels?.is_configured ? "Configured (enter new key to rotate)" : "Paste API key from FreeLLMAPI app..."}
                />
              </label>
              <button title="Connect to the free model gateway and load its models" type="submit" className="primary" disabled={freeLlmBusy}>
                {freeLlmBusy ? "Connecting..." : "Connect & Sync Free Models"}
              </button>
            </form>
          </div>

          <div className="card">
            <h3>Add Custom Model / Endpoint</h3>
            <form onSubmit={handleAddCustomModel} className="custom-model-form">
              <div className="custom-model-grid">
                <div className="field">
                  <label htmlFor="custom-provider">Provider</label>
                  <select
                    id="custom-provider"
                    value={customProvider}
                    onChange={(e) => {
                      const nextProv = e.target.value;
                      setCustomProvider(nextProv);
                      const opts = getLiveModelOptions(discovered, nextProv, activePipeline);
                      setCustomModel(opts[0] ?? "");
                      setCustomModelManual(opts.length === 0);
                      setCustomApiKeyEnv(defaultApiKeyEnvForProvider(nextProv));
                      setCustomBaseUrl(defaultBaseUrlForProvider(nextProv));
                    }}
                  >
                    {getProvidersForPipeline(activePipeline, discovered).map((p) => (
                      <option key={p} value={p}>{p}</option>
                    ))}
                  </select>
                </div>
                <div className="field">
                  <label htmlFor="custom-model-id">Model ID (Live Catalog)</label>
                  {(() => {
                    const liveOpts = getLiveModelOptions(discovered, customProvider, activePipeline);
                    return (
                      <>
                        {liveOpts.length > 0 && (
                          <select
                            id="custom-model-select"
                            value={customModelManual ? "__custom__" : (liveOpts.includes(customModel) ? customModel : liveOpts[0])}
                            onChange={(e) => {
                              if (e.target.value === "__custom__") {
                                setCustomModelManual(true);
                                setCustomModel("");
                              } else {
                                setCustomModelManual(false);
                                setCustomModel(e.target.value);
                              }
                            }}
                          >
                            {liveOpts.map((mId) => (
                              <option key={mId} value={mId}>{mId}</option>
                            ))}
                            <option value="__custom__">Other / Custom Model ID...</option>
                          </select>
                        )}
                        {(customModelManual || liveOpts.length === 0) && (
                          <input
                            id="custom-model-id"
                            value={customModel}
                            onChange={(e) => setCustomModel(e.target.value)}
                            placeholder="e.g. llama3.2:latest or eleven_multilingual_v2"
                            style={{ marginTop: liveOpts.length > 0 ? "6px" : 0 }}
                            required
                          />
                        )}
                      </>
                    );
                  })()}
                </div>
                <div className="field">
                  <label htmlFor="custom-base-url">Base URL (optional)</label>
                  <input id="custom-base-url" value={customBaseUrl} onChange={(e) => setCustomBaseUrl(e.target.value)} placeholder="http://127.0.0.1:8080/v1" />
                </div>
                <div className="field">
                  <label htmlFor="custom-api-key-env">API Key Env Var (optional)</label>
                  <input id="custom-api-key-env" value={customApiKeyEnv} onChange={(e) => setCustomApiKeyEnv(e.target.value)} placeholder="e.g. GROQ_API_KEY" />
                </div>
                <div className="field">
                  <label htmlFor="custom-timeout">Timeout (sec)</label>
                  <input id="custom-timeout" type="number" min={1} max={300} value={customTimeout} onChange={(e) => setCustomTimeout(e.target.value)} />
                </div>
              </div>
              <div className="row between wrap" style={{ marginTop: "12px" }}>
                <label className="check" style={{ cursor: "pointer" }}>
                  <input type="checkbox" checked={insertAsPrimary} onChange={(e) => setInsertAsPrimary(e.target.checked)} />
                  <span className="small">Insert as #1 Primary</span>
                </label>
                <button title="Add this model to the list" type="submit" className="primary">+ Add to {activePipeline}</button>
              </div>
            </form>
          </div>
        </div>
      )}

      {tab === "env" && isAdmin && (
        <div className="admin-config-stack">
          <div className="card">
            <div className="row between wrap" style={{ gap: "12px", marginBottom: "12px" }}>
              <div>
                <h3>Environment (.env) Manager</h3>
                <p className="muted small">
                  Inspect and update runtime backend settings without restarting your desktop workflow.
                  {envPath && <> Source: <code>{envPath}</code></>}
                </p>
              </div>
              <div className="row wrap">
                <button title="Read the .env settings file again" type="button" className="ghost" onClick={() => void handleReloadEnvFromDisk()} disabled={envReloading || envLoading}>
                  <Icon name="refresh" size={15} /> {envReloading ? "Reloading..." : "Reload from Disk"}
                </button>
                <button title="Save the changed settings to the .env file and use them" type="button" className="primary" onClick={() => void handleSaveEnv()} disabled={envSaving || envLoading || pendingEnvCount === 0}>
                  {envSaving ? "Saving & Reloading..." : pendingEnvCount > 0 ? `Save & Hot-Reload .env (${pendingEnvCount})` : "Save & Hot-Reload .env"}
                </button>
              </div>
            </div>

            <div className="callout env-security-notice">
              <Icon name="shield" size={16} />
              <div>
                <strong>Security Notice:</strong> Secret keys stay permanently masked on the server (<code>{MASKED_SECRET_PLACEHOLDER}</code>) and are never sent to the client. Untouched secret fields are automatically omitted from save requests so existing keys are never overwritten.
              </div>
            </div>

            {envError && <div className="alert" role="alert">{envError}</div>}
            {envMsg && <div className="ok" role="status">{envMsg}</div>}

            <div className="env-toolbar">
              <search className="env-search-wrap">
                <label htmlFor="env-search-input" className="visually-hidden">Search environment variables</label>
                <input
                  id="env-search-input"
                  type="search"
                  value={envSearch}
                  onChange={(e) => setEnvSearch(e.target.value)}
                  placeholder="Filter variables by key or description..."
                  autoCorrect="off"
                  autoCapitalize="none"
                  spellCheck={false}
                />
              </search>
              <div className="pipeline-pills" role="group" aria-label="Environment categories">
                {ENV_CATEGORIES.map((cat) => (
                  <button title="Show only this group of settings"
                    key={cat}
                    type="button"
                    className={`pipeline-pill ${envCategory === cat ? "active" : ""}`}
                    aria-pressed={envCategory === cat}
                    onClick={() => setEnvCategory(cat)}
                  >
                    {cat}
                  </button>
                ))}
              </div>
            </div>

            {envLoading && !envLoaded ? (
              <p className="muted">Loading environment variables...</p>
            ) : filteredEnvDrafts.length === 0 ? (
              <p className="muted">No environment variables match the current filter.</p>
            ) : (
              <div className="env-list">
                {filteredEnvDrafts.map((entry) => {
                  const revealed = Boolean(revealedSecrets[entry.key]);
                  return (
                    <div key={entry.key} className={`env-row ${entry.dirty ? "modified" : ""}`}>
                      <div className="env-row-meta">
                        <div className="row wrap" style={{ gap: "6px" }}>
                          <span className="mono-env-key">{entry.key}</span>
                          <span className="cap-pill">{entry.category}</span>
                          {entry.is_secret && (
                            <span className="cap-pill cap-secret">
                              {entry.is_configured ? "configured" : "secret"}
                            </span>
                          )}
                          {entry.requires_restart && <span className="cap-pill cap-warn">restart</span>}
                        </div>
                        {entry.description && <p className="muted small">{entry.description}</p>}
                      </div>
                      <div className="row" style={{ gap: "6px" }}>
                        <input
                          type={entry.is_secret && !revealed ? "password" : "text"}
                          value={entry.value}
                          placeholder={entry.is_secret && entry.is_configured ? MASKED_SECRET_PLACEHOLDER : entry.default_value || ""}
                          onChange={(e) => handleEnvValueChange(entry.key, e.target.value)}
                          style={{ flex: 1 }}
                          autoComplete="off"
                          spellCheck={false}
                        />
                        {entry.is_secret && (
                          <button
                            type="button"
                            className="ghost"
                            onClick={() => setRevealedSecrets((p) => ({ ...p, [entry.key]: !p[entry.key] }))}
                            title={revealed ? "Hide" : "Show"}
                          >
                            <Icon name="eye" size={14} />
                          </button>
                        )}
                        {entry.is_secret && entry.is_configured && !entry.allow_clear && (
                          <button type="button" className="ghost danger-btn" onClick={() => handleEnvMarkClear(entry.key)} title="Clear stored secret">
                            Clear
                          </button>
                        )}
                        {(entry.is_custom || entry.is_new) && (
                          <button
                            type="button"
                            className="ghost danger-btn"
                            disabled={envSaving}
                            onClick={() => void handleDeleteEnv(entry.key, Boolean(entry.is_new))}
                            title="Remove this variable from .env"
                          >
                            Delete
                          </button>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          <div className="card">
            <h3>Add Custom Environment Variable</h3>
            <form onSubmit={handleAddCustomEnv} className="custom-env-form">
              <div className="custom-model-grid">
                <div className="field">
                  <label htmlFor="new-env-key">Variable Key</label>
                  <input id="new-env-key" value={newEnvKey} onChange={(e) => setNewEnvKey(e.target.value)} placeholder="CUSTOM_KEY" spellCheck={false} />
                </div>
                <div className="field">
                  <label htmlFor="new-env-val">Value</label>
                  <input id="new-env-val" type={newEnvSecret ? "password" : "text"} value={newEnvVal} onChange={(e) => setNewEnvVal(e.target.value)} placeholder="Value" spellCheck={false} />
                </div>
                <div className="field">
                  <label htmlFor="new-env-cat">Category</label>
                  <select id="new-env-cat" value={newEnvCat} onChange={(e) => setNewEnvCat(e.target.value)}>
                    {ENV_CATEGORIES.filter((c) => c !== "All").map((c) => (
                      <option key={c} value={c}>{c}</option>
                    ))}
                  </select>
                </div>
              </div>
              <div className="row between wrap" style={{ marginTop: "12px" }}>
                <label className="check" style={{ cursor: "pointer" }}>
                  <input type="checkbox" checked={newEnvSecret} onChange={(e) => setNewEnvSecret(e.target.checked)} />
                  <span className="small">Treat as masked secret</span>
                </label>
                <button title="Add a new setting to the .env file" type="submit" className="primary" disabled={!envLoaded}>+ Add Variable</button>
              </div>
            </form>
          </div>
        </div>
      )}

      {tab === "mcp" && isAdmin && (
        <div className="admin-config-stack">
          <div className="card">
            <div className="row between wrap" style={{ gap: "12px", marginBottom: "12px" }}>
              <div>
                <h3>MCP Hub &amp; External Tool Servers</h3>
                <p className="muted small">
                  Connect Model Context Protocol servers via <code>stdio</code>, <code>SSE</code>, or{" "}
                  <code>Streamable HTTP</code>, probe connections, and govern per-tool execution access.
                </p>
              </div>
              <button title="Load the MCP servers and their tools again"
                type="button"
                className="ghost"
                onClick={() => void loadMcp()}
                disabled={mcpLoading || mcpSaving}
              >
                <Icon name="refresh" size={15} /> {mcpLoading ? "Refreshing..." : "Refresh"}
              </button>
            </div>

            {mcpError && (
              <div className="alert" role="alert">
                {mcpError}
              </div>
            )}
            {mcpMsg && (
              <div className="ok" role="status">
                {mcpMsg}
              </div>
            )}

            <Modal
              open={Boolean(oauthChallenge)}
              title={`🔑 Authorize ${oauthChallenge?.server_name ?? ""}`}
              subtitle={oauthChallenge?.auth_mode === "oauth" ? "1-Click OAuth Sign-In" : "API Key / Personal Access Token"}
              onClose={() => {
                setOauthChallenge(null);
                setOauthWaitingId(null);
              }}
              maxWidth={540}
            >
              {oauthChallenge && (
                oauthChallenge.auth_mode === "oauth" ? (
                  <div className="col" style={{ gap: "12px" }}>
                    <p className="small muted" style={{ margin: 0 }}>
                      {oauthWaitingId
                        ? "Waiting for sign-in in browser... tools will connect live once approved."
                        : "Click below to open the provider's official OAuth sign-in page."}
                    </p>
                    {oauthChallenge.auth_url && (
                      <div className="row wrap" style={{ gap: "8px" }}>
                        <button title="Open the sign-in page of this service"
                          type="button"
                          className="primary"
                          onClick={() => void triggerMcpOAuthFlow(oauthChallenge)}
                        >
                          Open Sign-In Window ↗
                        </button>
                      </div>
                    )}
                  </div>
                ) : (
                  <form onSubmit={(e) => void handleSubmitTokenAuth(e)} className="col" style={{ gap: "12px" }}>
                    <p className="small muted" style={{ margin: 0 }}>
                      {oauthChallenge.hint || "Paste your access token or API key to connect immediately."}
                    </p>
                    <input
                      type="password"
                      value={authTokenInput}
                      onChange={(e) => setAuthTokenInput(e.target.value)}
                      placeholder={oauthChallenge.env_key ? `Enter ${oauthChallenge.env_key}` : "Paste Bearer token / PAT..."}
                      style={{ width: "100%" }}
                      required
                    />
                    <div className="row wrap" style={{ justifyContent: "space-between", gap: "8px" }}>
                      {oauthChallenge.auth_help_url ? (
                        <button title="Open the page where you get the access key"
                          type="button"
                          className="ghost"
                          onClick={() => void openExternal(oauthChallenge.auth_help_url!)}
                        >
                          Get Token / Open Provider Site ↗
                        </button>
                      ) : <span />}
                      <button title="Connect this service with the key you entered" type="submit" className="primary" disabled={authorizingMcp || !authTokenInput.trim()}>
                        {authorizingMcp ? "Connecting..." : "Authorize & Connect Live"}
                      </button>
                    </div>
                  </form>
                )
              )}
            </Modal>

            <Modal
              open={Boolean(inspectedTool)}
              title={inspectedTool ? `🔧 ${inspectedTool.tool.name}` : "Tool Details"}
              subtitle={inspectedTool ? `Server: ${inspectedTool.serverName} · Risk: ${inspectedTool.tool.risk.toUpperCase()}` : ""}
              onClose={() => setInspectedTool(null)}
              maxWidth={620}
              footer={
                inspectedTool && (
                  <>
                    <button title="Allow or forbid ULTRON to use this tool"
                      type="button"
                      className="ghost"
                      onClick={() => {
                        const target = inspectedTool;
                        void handleToggleMcpTool(target.serverId, target.tool);
                        setInspectedTool((prev) =>
                          prev ? { ...prev, tool: { ...prev.tool, enabled: !prev.tool.enabled } } : null,
                        );
                      }}
                    >
                      {inspectedTool.tool.enabled ? "Disable Tool" : "Enable Tool"}
                    </button>
                    <button title="Close the tool details" type="button" className="primary" onClick={() => setInspectedTool(null)}>
                      Close
                    </button>
                  </>
                )
              }
            >
              {inspectedTool && (
                <div className="col" style={{ gap: "10px" }}>
                  <p style={{ margin: 0, whiteSpace: "pre-wrap", lineHeight: 1.55 }}>
                    {inspectedTool.tool.description || "No description provided by this MCP server."}
                  </p>
                  {inspectedTool.tool.input_schema && (
                    <div>
                      <span className="small muted">Parameters Schema:</span>
                      <pre
                        style={{
                          margin: "6px 0 0",
                          padding: "10px",
                          borderRadius: "8px",
                          background: "var(--bg2)",
                          fontSize: "0.78rem",
                          overflowX: "auto",
                          maxHeight: "220px",
                        }}
                      >
                        {JSON.stringify(inspectedTool.tool.input_schema, null, 2)}
                      </pre>
                    </div>
                  )}
                </div>
              )}
            </Modal>

            {mcpLoading && !mcpLoaded ? (
              <p className="muted">Loading MCP servers...</p>
            ) : mcpServers.length === 0 ? (
              <p className="muted">No MCP servers configured yet. Add one below to extend ULTRON with external tools.</p>
            ) : (
              <div className="mcp-server-list">
                {mcpServers.map((srv) => {
                  const st = mcpStatuses[srv.id];
                  const srvTools = mcpTools.filter((t) => t.server_id === srv.id);
                  const isTesting = testingServerId === srv.id;
                  const statusLabel = isTesting
                    ? "testing..."
                    : !srv.enabled
                      ? "disabled"
                      : st?.status === "connected"
                        ? `connected${st.latency_ms != null ? ` (${Math.round(st.latency_ms)}ms)` : ""}`
                        : st?.status === "error"
                          ? "error"
                          : "disconnected";

                  return (
                    <div key={srv.id} className={`mcp-server-card ${!srv.enabled ? "disabled" : ""}`}>
                      <div className="row between wrap" style={{ gap: "10px" }}>
                        <div className="col" style={{ gap: "4px" }}>
                          <div className="row wrap" style={{ gap: "8px" }}>
                            <strong>{srv.name}</strong>
                            <span className="cap-pill">{srv.transport}</span>
                            <span
                              className={`test-result-pill ${
                                st?.status === "connected"
                                  ? "ok"
                                  : st?.status === "error"
                                    ? "bad"
                                    : ""
                              }`}
                            >
                              {statusLabel}
                            </span>
                          </div>
                          <span className="muted small mono-model">
                            {srv.transport === "stdio"
                              ? `${srv.command ?? ""} ${formatArgsString(srv.args)}`.trim()
                              : srv.url ?? ""}
                          </span>
                          {st?.error && <span className="bad-text small">{st.error}</span>}
                        </div>

                        <div className="row wrap" style={{ gap: "8px" }}>
                          <label className="check" style={{ cursor: "pointer" }}>
                            <input
                              type="checkbox"
                              checked={srv.enabled}
                              disabled={mcpSaving}
                              onChange={() => void handleToggleMcpServer(srv)}
                            />
                            <span className="small">{srv.enabled ? "Enabled" : "Disabled"}</span>
                          </label>
                          <button title="Test whether this MCP server answers"
                            type="button"
                            className="ghost"
                            onClick={() => void handleTestMcpServer(srv)}
                            disabled={isTesting || mcpSaving}
                          >
                            <Icon name="bolt" size={14} /> {isTesting ? "Testing..." : "Test Connection"}
                          </button>
                          {(srv.transport !== "stdio" || /brave/i.test(srv.id)) && (!st?.connected || st?.status === "error") && (
                            <button title="Sign in to the service behind this MCP server"
                              type="button"
                              className="primary"
                              onClick={() => void handleStartServerAuth(srv)}
                              disabled={mcpSaving}
                            >
                              🔑 Sign in / Authorize
                            </button>
                          )}
                          <button title="Change the settings of this MCP server"
                            type="button"
                            className="ghost"
                            onClick={() => startEditMcpServer(srv)}
                            disabled={mcpSaving}
                          >
                            Edit
                          </button>
                          <button
                            type="button"
                            className="ghost danger-btn"
                            onClick={() => void handleDeleteMcpServer(srv)}
                            disabled={mcpSaving}
                            title={`Remove ${srv.name}`}
                          >
                            <Icon name="trash" size={14} />
                          </button>
                        </div>
                      </div>

                      {srvTools.length > 0 && (
                        <div className="mcp-tools-grid">
                          {srvTools.map((tool) => {
                            const toolKey = `${srv.id}:${tool.name}`;
                            const busy = togglingToolKey === toolKey;
                            return (
                              <div
                                key={toolKey}
                                className="mcp-tool-chip"
                                role="button"
                                tabIndex={0}
                                title="Click to inspect full tool documentation & parameters"
                                onClick={() => setInspectedTool({ serverId: srv.id, serverName: srv.name, tool })}
                                onKeyDown={(e) => {
                                  if (e.key === "Enter" || e.key === " ") {
                                    e.preventDefault();
                                    setInspectedTool({ serverId: srv.id, serverName: srv.name, tool });
                                  }
                                }}
                              >
                                <div className="row" style={{ gap: "6px", minWidth: 0, flex: 1 }}>
                                  <span style={{ fontSize: "13px" }}>🔧</span>
                                  <span className="mcp-tool-chip-title">{tool.name}</span>
                                </div>
                                <div className="row" style={{ gap: "6px", flex: "none" }} onClick={(e) => e.stopPropagation()}>
                                  <span className={`risk-badge risk-${tool.risk}`}>{tool.risk}</span>
                                  <input
                                    type="checkbox"
                                    aria-label={`Toggle ${tool.name}`}
                                    checked={tool.enabled}
                                    disabled={busy}
                                    onChange={() => void handleToggleMcpTool(srv.id, tool)}
                                  />
                                </div>
                              </div>
                            );
                          })}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          <div className="card">
            <div className="row between wrap" style={{ marginBottom: "10px", gap: "8px" }}>
              <div>
                <h3>Internet MCP Plugins &amp; Connectors Marketplace</h3>
                <p className="muted small">
                  Live from <code>registry.modelcontextprotocol.io</code> {mktOnline ? "🟢 Online" : "🟡 Curated"} — 1-click connect global internet or local plugins.
                </p>
              </div>
              <div className="row" style={{ gap: "6px" }}>
                {(["all", "global", "local"] as const).map((s) => (
                  <button title="Search in this place"
                    key={s}
                    type="button"
                    className={mktScope === s ? "primary" : "ghost"}
                    onClick={() => {
                      setMktScope(s);
                      void loadMarketplace(mktQuery, s);
                    }}
                  >
                    {s === "all" ? "All" : s === "global" ? "🌐 Global Internet" : "💻 Local"}
                  </button>
                ))}
              </div>
            </div>
            <div className="row" style={{ gap: "8px", marginBottom: "12px" }}>
              <input
                type="text"
                placeholder="Search plugins on internet (e.g. notion, github, slack, postgres, weather)..."
                value={mktQuery}
                onChange={(e) => setMktQuery(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    void loadMarketplace(mktQuery, mktScope);
                  }
                }}
              />
              <button title="Search for MCP servers and plugins" type="button" className="primary" onClick={() => void loadMarketplace(mktQuery, mktScope)} disabled={mktLoading}>
                {mktLoading ? "Searching..." : "Search"}
              </button>
            </div>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(260px, 1fr))", gap: "10px", maxHeight: "340px", overflowY: "auto" }}>
              {mktItems.map((item) => {
                const isInstalled = item.installed || mcpServers.some((s) => s.id === item.id);
                return (
                  <div key={item.id} className="card" style={{ padding: "10px", margin: 0 }}>
                    <div className="row between" style={{ gap: "8px", alignItems: "flex-start" }}>
                      <div>
                        <strong>{item.scope === "global" ? "🌐" : "💻"} {item.name}</strong>
                        <div className="muted small" style={{ fontSize: "11px" }}>
                          {item.transport} · {item.source}
                        </div>
                      </div>
                      <button title="Add this MCP server to ULTRON and connect it"
                        type="button"
                        className={isInstalled ? "ghost" : "primary"}
                        disabled={connectingMktId === item.id}
                        onClick={() => void handleConnectMarketplace(item)}
                      >
                        {connectingMktId === item.id ? "Connecting..." : isInstalled ? "Reconnect" : "+ Connect"}
                      </button>
                    </div>
                    {item.description && (
                      <p className="muted small" style={{ margin: "6px 0 0", fontSize: "12px" }}>
                        {item.description}
                      </p>
                    )}
                  </div>
                );
              })}
            </div>
          </div>

          <div className="card">
            <div className="row between wrap" style={{ marginBottom: "10px" }}>
              <div>
                <h3>Claude-Style Quick Presets &amp; JSON Import</h3>
                <p className="muted small">
                  Connect local desktop tools or global internet MCP servers in one click, or paste a Claude Desktop <code>mcpServers</code> JSON config.
                </p>
              </div>
            </div>
            <div className="row wrap" style={{ gap: "8px", marginBottom: "12px" }}>
              {MCP_PRESETS.map((p) => (
                <button
                  key={p.id}
                  type="button"
                  className="ghost"
                  onClick={() => applyMcpPreset(p.id)}
                  title={p.description}
                >
                  {p.scope === "global" ? "🌐" : "💻"} {p.label}
                </button>
              ))}
            </div>
            <textarea
              rows={5}
              value={mcpClaudeJson}
              onChange={(e) => setMcpClaudeJson(e.target.value)}
              placeholder='{"mcpServers": {"server-name": {"command": "npx", "args": [...]}}}'
              style={{ width: "100%", fontFamily: "monospace", fontSize: "12px", marginBottom: "8px" }}
            />
            <button title="Add the MCP servers from the pasted Claude JSON"
              type="button"
              className="primary"
              onClick={() => void handleImportClaudeJson()}
              disabled={mcpSaving || !mcpClaudeJson.trim()}
            >
              {mcpSaving ? "Importing..." : "Import Claude mcpServers JSON & Connect"}
            </button>
          </div>

          <div className="card">
            <div className="row between wrap" style={{ marginBottom: "10px" }}>
              <h3>{editingMcpId ? `Edit MCP Server (${mcpFormName})` : "Add MCP Server"}</h3>
              {editingMcpId && (
                <button title="Stop editing without saving" type="button" className="ghost" onClick={resetMcpForm}>
                  Cancel Edit
                </button>
              )}
            </div>

            <form onSubmit={(e) => void handleSaveMcpForm(e)} className="col" style={{ gap: "12px" }}>
              <div className="custom-model-grid">
                <div className="field">
                  <label htmlFor="mcp-srv-name">Server Name</label>
                  <input
                    id="mcp-srv-name"
                    value={mcpFormName}
                    onChange={(e) => setMcpFormName(e.target.value)}
                    placeholder="e.g. GitHub MCP"
                    required
                  />
                </div>
                <div className="field">
                  <label htmlFor="mcp-srv-transport">Transport</label>
                  <select
                    id="mcp-srv-transport"
                    value={mcpFormTransport}
                    onChange={(e) => setMcpFormTransport(e.target.value as McpTransport)}
                  >
                    <option value="stdio">stdio (Local Process)</option>
                    <option value="sse">SSE (Server-Sent Events)</option>
                    <option value="streamable_http">Streamable HTTP</option>
                  </select>
                </div>
                <div className="field">
                  <label htmlFor="mcp-srv-timeout">Timeout (sec)</label>
                  <input
                    id="mcp-srv-timeout"
                    type="number"
                    min={1}
                    max={300}
                    value={mcpFormTimeout}
                    onChange={(e) => setMcpFormTimeout(e.target.value)}
                  />
                </div>
              </div>

              {mcpFormTransport === "stdio" ? (
                <>
                  <div className="custom-model-grid">
                    <div className="field">
                      <label htmlFor="mcp-srv-cmd">Command</label>
                      <input
                        id="mcp-srv-cmd"
                        value={mcpFormCommand}
                        onChange={(e) => setMcpFormCommand(e.target.value)}
                        placeholder="e.g. npx"
                        required
                      />
                    </div>
                    <div className="field">
                      <label htmlFor="mcp-srv-args">Arguments (space-separated)</label>
                      <input
                        id="mcp-srv-args"
                        value={mcpFormArgs}
                        onChange={(e) => setMcpFormArgs(e.target.value)}
                        placeholder="e.g. -y @modelcontextprotocol/server-github"
                      />
                    </div>
                  </div>

                  <div className="col" style={{ gap: "8px" }}>
                    <div className="row between">
                      <span className="small muted">Environment Variables (secret values stay masked)</span>
                      <button title="Add an environment variable for this server"
                        type="button"
                        className="ghost"
                        style={{ padding: "3px 8px", fontSize: "12px" }}
                        onClick={() =>
                          setMcpFormEnvRows((prev) => [...prev, { key: "", value: "", is_secret: false, dirty: true }])
                        }
                      >
                        + Add Env Var
                      </button>
                    </div>
                    {mcpFormEnvRows.map((row, idx) => (
                      <div key={idx} className="row wrap" style={{ gap: "8px" }}>
                        <input
                          value={row.key}
                          placeholder="ENV_KEY"
                          onChange={(e) => {
                            const k = e.target.value;
                            setMcpFormEnvRows((prev) =>
                              prev.map((r, i) =>
                                i === idx ? { ...r, key: k, is_secret: r.is_secret || isLikelySecretKey(k), dirty: true } : r,
                              ),
                            );
                          }}
                          style={{ flex: "1 1 160px" }}
                        />
                        <input
                          type={row.is_secret ? "password" : "text"}
                          value={row.value}
                          placeholder={row.original_masked ? MASKED_SECRET_PLACEHOLDER : "Value"}
                          onChange={(e) => {
                            const v = e.target.value;
                            setMcpFormEnvRows((prev) =>
                              prev.map((r, i) => (i === idx ? { ...r, value: v, dirty: true } : r)),
                            );
                          }}
                          style={{ flex: "1 1 200px" }}
                        />
                        <label className="check" style={{ cursor: "pointer" }}>
                          <input
                            type="checkbox"
                            checked={row.is_secret}
                            onChange={(e) => {
                              const checked = e.target.checked;
                              setMcpFormEnvRows((prev) =>
                                prev.map((r, i) => (i === idx ? { ...r, is_secret: checked } : r)),
                              );
                            }}
                          />
                          <span className="small">Secret</span>
                        </label>
                        <button title="Remove this environment variable"
                          type="button"
                          className="ghost danger-btn"
                          onClick={() => setMcpFormEnvRows((prev) => prev.filter((_, i) => i !== idx))}
                        >
                          <Icon name="trash" size={14} />
                        </button>
                      </div>
                    ))}
                  </div>
                </>
              ) : (
                <>
                  <div className="field">
                    <label htmlFor="mcp-srv-url">Endpoint URL</label>
                    <input
                      id="mcp-srv-url"
                      type="url"
                      value={mcpFormUrl}
                      onChange={(e) => setMcpFormUrl(e.target.value)}
                      placeholder="https://mcp.example.com/sse"
                      required
                    />
                  </div>

                  <div className="col" style={{ gap: "8px" }}>
                    <div className="row between">
                      <span className="small muted">HTTP Headers (auth tokens stay masked)</span>
                      <button title="Add an HTTP header for this server"
                        type="button"
                        className="ghost"
                        style={{ padding: "3px 8px", fontSize: "12px" }}
                        onClick={() =>
                          setMcpFormHeaderRows((prev) => [...prev, { key: "", value: "", is_secret: true, dirty: true }])
                        }
                      >
                        + Add Header
                      </button>
                    </div>
                    {mcpFormHeaderRows.map((row, idx) => (
                      <div key={idx} className="row wrap" style={{ gap: "8px" }}>
                        <input
                          value={row.key}
                          placeholder="Authorization"
                          onChange={(e) => {
                            const k = e.target.value;
                            setMcpFormHeaderRows((prev) =>
                              prev.map((r, i) =>
                                i === idx ? { ...r, key: k, is_secret: r.is_secret || isLikelySecretKey(k), dirty: true } : r,
                              ),
                            );
                          }}
                          style={{ flex: "1 1 160px" }}
                        />
                        <input
                          type={row.is_secret ? "password" : "text"}
                          value={row.value}
                          placeholder={row.original_masked ? MASKED_SECRET_PLACEHOLDER : "Bearer ..."}
                          onChange={(e) => {
                            const v = e.target.value;
                            setMcpFormHeaderRows((prev) =>
                              prev.map((r, i) => (i === idx ? { ...r, value: v, dirty: true } : r)),
                            );
                          }}
                          style={{ flex: "1 1 200px" }}
                        />
                        <label className="check" style={{ cursor: "pointer" }}>
                          <input
                            type="checkbox"
                            checked={row.is_secret}
                            onChange={(e) => {
                              const checked = e.target.checked;
                              setMcpFormHeaderRows((prev) =>
                                prev.map((r, i) => (i === idx ? { ...r, is_secret: checked } : r)),
                              );
                            }}
                          />
                          <span className="small">Secret</span>
                        </label>
                        <button title="Remove this HTTP header"
                          type="button"
                          className="ghost danger-btn"
                          onClick={() => setMcpFormHeaderRows((prev) => prev.filter((_, i) => i !== idx))}
                        >
                          <Icon name="trash" size={14} />
                        </button>
                      </div>
                    ))}
                  </div>
                </>
              )}

              <div className="row">
                <button title="Save this MCP server" type="submit" className="primary" disabled={mcpSaving}>
                  {mcpSaving ? "Saving..." : editingMcpId ? "Save Server Changes" : "+ Add MCP Server"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {tab === "google" && isAdmin && (
        <div className="admin-config-stack">
          <GoogleAccountCard />
        </div>
      )}

      {tab === "swarm" && isAdmin && (
        <div className="admin-config-stack">
          {/* Global AI Kill-Switch & Governor Banner */}
          <div className={`swarm-kill-banner ${governor.global_halted ? "halted" : ""}`}>
            <div className="row between wrap" style={{ gap: "12px", alignItems: "center" }}>
              <div>
                <div className="row wrap" style={{ gap: "8px", alignItems: "center" }}>
                  <Icon name={governor.global_halted ? "alert" : "shield"} size={18} />
                  <h3 style={{ margin: 0 }}>Global AI Kill-Switch &amp; Governor</h3>
                  <span className={`test-result-pill ${governor.global_halted ? "bad" : "ok"}`}>
                    {governor.global_halted ? "GLOBAL_HALTED" : "ACTIVE"}
                  </span>
                </div>
                <p className="muted small" style={{ marginTop: "4px" }}>
                  {governor.global_halted
                    ? `All AI swarm delegations are halted${governor.halt_reason ? `: ${governor.halt_reason}` : "."}`
                    : "Emergency circuit-breaker, daily spend cap, and local-only privacy lock for all A2A agents."}
                </p>
              </div>

              <div className="row wrap" style={{ gap: "8px" }}>
                {!governor.global_halted && (
                  <input
                    value={haltReasonInput}
                    onChange={(e) => setHaltReasonInput(e.target.value)}
                    placeholder="Optional halt reason..."
                    aria-label="Halt reason"
                    style={{ width: "200px" }}
                  />
                )}
                <button title="Stop all AI agents at once, or let them work again"
                  type="button"
                  className={governor.global_halted ? "swarm-resume-btn" : "swarm-kill-btn"}
                  onClick={() => void handleHaltOrResume()}
                  disabled={swarmSaving || !swarmLoaded}
                >
                  <Icon name={governor.global_halted ? "play" : "stop"} size={15} />{" "}
                  {governor.global_halted ? "RESUME AIs" : "HALT ALL AIs"}
                </button>
                <button title="Load the agent status again"
                  type="button"
                  className="ghost"
                  onClick={() => void loadSwarm()}
                  disabled={swarmLoading || swarmSaving}
                >
                  <Icon name="refresh" size={14} /> {swarmLoading ? "Syncing..." : "Refresh"}
                </button>
              </div>
            </div>

            {swarmError && (
              <div className="alert" role="alert">
                {swarmError}
              </div>
            )}

            <div className="swarm-governor-controls">
              <div>
                <div className="row between" style={{ fontSize: "12.5px" }}>
                  <span>
                    <strong>Daily Spend:</strong> ${governor.spent_today_usd.toFixed(4)} / $
                    {governor.daily_budget_usd.toFixed(2)}
                  </span>
                  <span className="muted">
                    {computeBudgetUsagePct(governor.spent_today_usd, governor.daily_budget_usd)}%
                  </span>
                </div>
                <div className="swarm-budget-track" role="progressbar" aria-valuenow={computeBudgetUsagePct(governor.spent_today_usd, governor.daily_budget_usd)} aria-valuemin={0} aria-valuemax={100}>
                  <div
                    className={`swarm-budget-fill ${
                      computeBudgetUsagePct(governor.spent_today_usd, governor.daily_budget_usd) >= 85 ? "warn" : ""
                    }`}
                    style={{
                      width: `${computeBudgetUsagePct(governor.spent_today_usd, governor.daily_budget_usd)}%`,
                    }}
                  />
                </div>
                <form className="row wrap" onSubmit={handleBudgetSave} style={{ gap: "8px", marginTop: "8px" }}>
                  <input
                    type="number"
                    min="0.1"
                    step="0.1"
                    value={budgetInput}
                    onChange={(e) => setBudgetInput(e.target.value)}
                    aria-label="Daily budget USD"
                    style={{ width: "96px" }}
                  />
                  <button title="Save the daily limits for AI use" type="submit" className="ghost" disabled={swarmSaving || !swarmLoaded}>
                    Update Budget
                  </button>
                </form>
              </div>

              <div>
                <div style={{ fontSize: "12.5px", marginBottom: "6px" }}>
                  <strong>Privacy Mode</strong>
                </div>
                <div className="row wrap" style={{ gap: "8px" }}>
                  <button title="Allow both local and cloud models"
                    type="button"
                    className={governor.privacy_mode === "balanced" ? "primary" : "ghost"}
                    onClick={() => void handlePrivacyModeChange("balanced")}
                    disabled={swarmSaving || !swarmLoaded}
                  >
                    Balanced
                  </button>
                  <button title="Use only models on this PC, nothing in the cloud"
                    type="button"
                    className={governor.privacy_mode === "local_only" ? "primary" : "ghost"}
                    onClick={() => void handlePrivacyModeChange("local_only")}
                    disabled={swarmSaving || !swarmLoaded}
                  >
                    <Icon name="lock" size={14} /> Local-Only Lock
                  </button>
                </div>
                <p className="muted small" style={{ marginTop: "6px" }}>
                  {governor.privacy_mode === "local_only"
                    ? "Cloud A2A agents are blocked; only local Ollama/on-device specialists can execute."
                    : "Routes to local specialists first with cloud fallback when required."}
                </p>
              </div>
            </div>
          </div>

          {/* Specialist A2A Agents */}
          <div className="card">
            <div className="row between wrap" style={{ gap: "12px", marginBottom: "8px" }}>
              <div>
                <h3>Specialist A2A Agents</h3>
                <p className="muted small">
                  Enable or disable specialist agents in the delegation swarm or register custom A2A endpoints.
                </p>
              </div>
              <button title="Open or close the form for a new agent"
                type="button"
                className="ghost"
                onClick={() => setShowAddAgentForm((v) => !v)}
                disabled={swarmSaving || !swarmLoaded}
              >
                {showAddAgentForm ? "Cancel" : "+ Add Custom A2A Agent"}
              </button>
            </div>

            {showAddAgentForm && (
              <form className="card custom-model-form" onSubmit={handleAddCustomAgent} style={{ marginBottom: "12px" }}>
                <div className="custom-model-grid">
                  <label className="field">
                    <span>Agent Name *</span>
                    <input
                      value={customAgentName}
                      onChange={(e) => setCustomAgentName(e.target.value)}
                      placeholder="e.g. Security Auditor"
                      required
                    />
                  </label>
                  <label className="field">
                    <span>Role Slug</span>
                    <input
                      value={customAgentRole}
                      onChange={(e) => setCustomAgentRole(e.target.value)}
                      placeholder="security_auditor"
                    />
                  </label>
                  <label className="field">
                    <span>Execution Mode</span>
                    <select
                      value={customAgentMode}
                      onChange={(e) => setCustomAgentMode(e.target.value as AgentExecutionMode)}
                    >
                      <option value="local">Local</option>
                      <option value="cloud">Cloud</option>
                    </select>
                  </label>
                  <label className="field">
                    <span>Model (optional)</span>
                    <input
                      value={customAgentModel}
                      onChange={(e) => setCustomAgentModel(e.target.value)}
                      placeholder="qwen2.5-14b"
                    />
                  </label>
                  <label className="field">
                    <span>A2A Endpoint URL (optional)</span>
                    <input
                      value={customAgentEndpoint}
                      onChange={(e) => setCustomAgentEndpoint(e.target.value)}
                      placeholder="http://localhost:8100/a2a"
                    />
                  </label>
                </div>
                <div className="row" style={{ marginTop: "10px" }}>
                  <button title="Save the new agent" type="submit" className="primary" disabled={swarmSaving || !swarmLoaded}>
                    Save Custom Agent
                  </button>
                </div>
              </form>
            )}

            <div className="swarm-agent-grid">
              {swarmAgents.map((agent) => {
                const blockedByPrivacy =
                  governor.privacy_mode === "local_only" && agent.execution_mode === "cloud";
                return (
                  <div
                    key={agent.id}
                    className={`mcp-server-card ${!agent.enabled || blockedByPrivacy ? "disabled" : ""}`}
                  >
                    <div className="row between wrap" style={{ gap: "8px" }}>
                      <div>
                        <div className="row wrap" style={{ gap: "6px", alignItems: "center" }}>
                          <strong>{agent.name}</strong>
                          <span
                            className={`cap-pill ${
                              agent.execution_mode === "local" ? "cap-tools" : "cap-vision"
                            }`}
                          >
                            {agent.execution_mode === "local" ? "Local" : "Cloud"}
                          </span>
                          {agent.is_custom && <span className="cap-pill">Custom</span>}
                        </div>
                        <span className="muted small mono-model">
                          {agent.role}
                          {agent.model ? ` · ${agent.model}` : ""}
                        </span>
                      </div>

                      <label className="check" style={{ cursor: "pointer" }}>
                        <input
                          type="checkbox"
                          checked={agent.enabled}
                          disabled={swarmSaving || !swarmLoaded}
                          onChange={() => void handleToggleSwarmAgent(agent)}
                        />
                        <span className="small">{agent.enabled ? "Enabled" : "Disabled"}</span>
                      </label>
                      {agent.is_custom && (
                        <button
                          type="button"
                          className="ghost danger-btn"
                          onClick={() => void handleRemoveSwarmAgent(agent)}
                          disabled={swarmSaving || !swarmLoaded}
                          title={`Remove ${agent.name}`}
                        >
                          <Icon name="trash" size={14} />
                        </button>
                      )}
                    </div>

                    {agent.description && <p className="muted small" style={{ margin: 0 }}>{agent.description}</p>}
                    {blockedByPrivacy && (
                      <span className="bad-text small">Blocked by Local-Only Lock</span>
                    )}
                  </div>
                );
              })}
            </div>
          </div>

          {/* Test Swarm Delegation Mini-Runner */}
          <div className="card">
            <h3>Test Swarm Delegation</h3>
            <p className="muted small">
              Submit a goal to decompose into specialist sub-tasks and inspect the Cross-AI Verifier confidence score.
            </p>
            <form className="row wrap" onSubmit={handleRunSwarmGoal} style={{ gap: "10px", marginTop: "8px" }}>
              <input
                value={swarmGoalInput}
                onChange={(e) => setSwarmGoalInput(e.target.value)}
                placeholder="e.g. Audit recent auth changes and summarize security risks"
                aria-label="Swarm test goal"
                style={{ flex: 1, minWidth: "240px" }}
              />
              <button title="Let several agents work on this goal together"
                type="submit"
                className="primary"
                disabled={swarmRunning || !swarmGoalInput.trim() || governor.global_halted}
              >
                <Icon name="bolt" size={15} /> {swarmRunning ? "Running Swarm..." : "Run Swarm"}
              </button>
            </form>

            {swarmRunResult && (
              <div style={{ marginTop: "14px" }}>
                <div className="row between wrap" style={{ gap: "8px", marginBottom: "8px" }}>
                  <div className="row wrap" style={{ gap: "8px", alignItems: "center" }}>
                    <strong>Cross-AI Verifier:</strong>
                    <span
                      className={`test-result-pill ${
                        swarmRunResult.verification.verified ? "ok" : "bad"
                      }`}
                    >
                      {swarmRunResult.verification.verified ? "Verified" : "Needs Review"} ·{" "}
                      {formatConfidencePct(swarmRunResult.verification.confidence)} confidence
                    </span>
                  </div>
                  <span className="muted small">
                    Cost: ${swarmRunResult.total_cost_usd.toFixed(4)}
                  </span>
                </div>

                {swarmRunResult.verification.summary && (
                  <p className="muted small" style={{ marginBottom: "8px" }}>
                    {swarmRunResult.verification.summary}
                  </p>
                )}

                {swarmRunResult.subtasks.length > 0 && (
                  <div className="swarm-subtask-list">
                    {swarmRunResult.subtasks.map((sub) => (
                      <div key={sub.id} className="swarm-subtask-item">
                        <div className="row between wrap" style={{ gap: "8px" }}>
                          <div className="row wrap" style={{ gap: "6px", alignItems: "center" }}>
                            <span className="cap-pill">{sub.agent_id}</span>
                            <strong>{sub.title}</strong>
                          </div>
                          <span className="muted small">
                            {sub.status} · ${sub.cost_usd.toFixed(4)}
                          </span>
                        </div>
                        {sub.output && (
                          <p className="muted small" style={{ margin: "6px 0 0" }}>
                            {sub.output}
                          </p>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>

          {/* Live AI Audit Ledger */}
          <div className="card">
            <h3>Live AI Audit Ledger</h3>
            <p className="muted small">
              Recent A2A delegations, execution costs, and Cross-AI Verifier outcomes.
            </p>
            {governor.audit_ledger.length === 0 ? (
              <p className="muted small" style={{ marginTop: "8px" }}>
                No swarm delegations recorded yet.
              </p>
            ) : (
              <div className="swarm-ledger-wrap">
                <table className="swarm-ledger-table">
                  <thead>
                    <tr>
                      <th>Time</th>
                      <th>Agent</th>
                      <th>Goal</th>
                      <th>Mode</th>
                      <th>Cost (USD)</th>
                      <th>Verification</th>
                    </tr>
                  </thead>
                  <tbody>
                    {governor.audit_ledger.map((entry) => {
                      const badge = formatAuditStatus(entry.verification_status);
                      return (
                        <tr key={entry.id}>
                          <td className="muted small">
                            {new Date(entry.timestamp).toLocaleTimeString()}
                          </td>
                          <td>
                            <span className="cap-pill">{entry.agent_id}</span>
                          </td>
                          <td>{entry.goal}</td>
                          <td className="small">{entry.execution_mode}</td>
                          <td className="mono-model">${entry.cost_usd.toFixed(4)}</td>
                          <td>
                            <span
                              className={`test-result-pill ${
                                badge.tone === "ok" ? "ok" : badge.tone === "bad" ? "bad" : ""
                              }`}
                            >
                              {badge.label}
                              {entry.confidence != null
                                ? ` (${formatConfidencePct(entry.confidence)})`
                                : ""}
                            </span>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      )}
      </div>

      {/* Opt-In Modal for Roast Levels 2 & 3 */}
      {showOptInModal && (
        <div className="modal" onClick={handleCancelOptIn}>
          <div className="card modal-body" onClick={(e) => e.stopPropagation()}>
            <h3>Unlock Roast Levels 2 (Witty) & 3 (Savage but friendly)?</h3>
            <p className="muted">
              Roast levels 2 (Witty) and 3 (Savage but friendly) feature sharp banter, playful roasts, and clever wit.
            </p>
            <p className="muted small" style={{ marginTop: "0.5rem" }}>
              All factual results, error strings, and safety validations remain 100% strict and verbatim.
              You can lower the roast level at any time in Settings or say <code>bas kar</code> / <code>serious ho ja</code> in chat or voice.
            </p>
            <div className="row" style={{ marginTop: "1.2rem", gap: "0.5rem" }}>
              <button title="Agree to the stronger jokes and switch them on" className="primary" onClick={handleConfirmOptIn}>
                I Agree & Unlock
              </button>
              <button title="Close without changing anything" className="ghost" onClick={handleCancelOptIn}>
                Cancel
              </button>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
