import assert from "node:assert";
import {
  MASKED_SECRET_PLACEHOLDER,
  addCustomEntry,
  buildEnvPatchPayload,
  createEnvDrafts,
  defaultApiKeyEnvForProvider,
  defaultBaseUrlForProvider,
  filterEnvEntries,
  getLiveModelOptions,
  getProvidersForPipeline,
  isLocalProvider,
  isMaskedSecretValue,
  moveDown,
  moveUp,
  normalizeDiscoverResponse,
  normalizeEnvResponse,
  normalizeModelsConfigResponse,
  normalizePriorityChain,
  prepareEnvPatch,
  removeEntry,
  toggleEnabled,
  updateEntry,
} from "../src/api/adminConfig.ts";

console.log("Running adminConfig unit tests in tests/adminConfig.test.mjs...");

// -----------------------------------------------------------------------------
// Test 1: Priority Chain Reordering (#1 -> #2 -> #3) & Immutability
// -----------------------------------------------------------------------------
{
  const initial = normalizePriorityChain([
    { provider: "ollama", model: "llama3.2:latest", enabled: true, timeout_seconds: 25 },
    { provider: "groq", model: "openai/gpt-oss-120b", enabled: true, timeout_seconds: 20 },
    { provider: "gemini", model: "gemini-3-flash-preview", enabled: true, timeout_seconds: 25 },
  ]);

  assert.strictEqual(initial.length, 3);
  assert.deepStrictEqual(
    initial.map((e) => [e.priority, e.provider, e.local]),
    [
      [1, "ollama", true],
      [2, "groq", false],
      [3, "gemini", false],
    ],
  );

  // Move #3 (gemini) up to #2, then up to #1
  const step1 = moveUp(initial, 2);
  assert.deepStrictEqual(
    step1.map((e) => [e.priority, e.provider]),
    [
      [1, "ollama"],
      [2, "gemini"],
      [3, "groq"],
    ],
  );

  const step2 = moveUp(step1, 1);
  assert.deepStrictEqual(
    step2.map((e) => [e.priority, e.provider]),
    [
      [1, "gemini"],
      [2, "ollama"],
      [3, "groq"],
    ],
  );

  // Original array must remain unmutated
  assert.strictEqual(initial[0].provider, "ollama");
  assert.strictEqual(initial[2].provider, "gemini");

  // Boundary moveUp at index 0 is a safe no-op
  assert.deepStrictEqual(
    moveUp(step2, 0).map((e) => e.provider),
    ["gemini", "ollama", "groq"],
  );

  // Move #1 (gemini) down to #2 -> #3
  const down1 = moveDown(step2, 0);
  const down2 = moveDown(down1, 1);
  assert.deepStrictEqual(
    down2.map((e) => [e.priority, e.provider]),
    [
      [1, "ollama"],
      [2, "groq"],
      [3, "gemini"],
    ],
  );

  // Boundary moveDown at last index is a safe no-op
  assert.deepStrictEqual(
    moveDown(down2, 2).map((e) => e.provider),
    ["ollama", "groq", "gemini"],
  );

  // Toggle enabled & update timeout
  const toggled = toggleEnabled(down2, 1);
  assert.strictEqual(toggled[1].enabled, false);
  assert.strictEqual(toggled[1].priority, 2);
  const updated = updateEntry(toggled, 0, { timeout_seconds: 40 });
  assert.strictEqual(updated[0].timeout_seconds, 40);

  console.log("PASS: Priority chain reordering (#1 -> #2 -> #3), toggling, and immutability verified");
}

// -----------------------------------------------------------------------------
// Test 2: Custom Model Insertion, Deduplication, Local/Cloud Detection & Removal
// -----------------------------------------------------------------------------
{
  const base = normalizePriorityChain([
    { provider: "ollama", model: "llama3.2:latest", enabled: true },
    { provider: "groq", model: "openai/gpt-oss-120b", enabled: true },
  ]);

  // Append remote OpenAI-compatible endpoint
  const withCloudCustom = addCustomEntry(base, {
    provider: "openai_compatible",
    model: "Qwen/Qwen2.5-72B-Instruct",
    base_url: "https://api.together.xyz/v1",
    api_key_env: "TOGETHER_API_KEY",
    enabled: true,
    timeout_seconds: 30,
  });
  assert.strictEqual(withCloudCustom.length, 3);
  assert.strictEqual(withCloudCustom[2].priority, 3);
  assert.strictEqual(withCloudCustom[2].local, false);
  assert.strictEqual(withCloudCustom[2].api_key_env, "TOGETHER_API_KEY");

  // Insert local OpenAI-compatible vLLM endpoint at #1 Primary (index 0)
  const withLocalPrimary = addCustomEntry(
    withCloudCustom,
    {
      provider: "openai_compatible",
      model: "qwen2.5:14b-instruct",
      base_url: "http://127.0.0.1:8080/v1",
      enabled: true,
      timeout_seconds: 45,
    },
    0,
  );
  assert.strictEqual(withLocalPrimary.length, 4);
  assert.strictEqual(withLocalPrimary[0].priority, 1);
  assert.strictEqual(withLocalPrimary[0].model, "qwen2.5:14b-instruct");
  assert.strictEqual(withLocalPrimary[0].local, true);
  assert.strictEqual(withLocalPrimary[1].priority, 2);
  assert.strictEqual(withLocalPrimary[1].model, "llama3.2:latest");

  // Re-adding exact same (provider, model, base_url) updates instead of duplicating
  const deduped = addCustomEntry(withLocalPrimary, {
    provider: "openai_compatible",
    model: "qwen2.5:14b-instruct",
    base_url: "http://127.0.0.1:8080/v1",
    enabled: true,
    timeout_seconds: 60,
  });
  assert.strictEqual(deduped.length, 4);
  assert.strictEqual(deduped[0].timeout_seconds, 60);

  // Validation guard on missing model
  assert.throws(() => addCustomEntry(deduped, { provider: "ollama", model: "   ", enabled: true }), /required/i);

  // Remove entry & renumber remaining priorities
  const removed = removeEntry(deduped, 1);
  assert.deepStrictEqual(
    removed.map((e) => [e.priority, e.model]),
    [
      [1, "qwen2.5:14b-instruct"],
      [2, "openai/gpt-oss-120b"],
      [3, "Qwen/Qwen2.5-72B-Instruct"],
    ],
  );

  // isLocalProvider helper checks
  assert.strictEqual(isLocalProvider({ provider: "ollama" }), true);
  assert.strictEqual(isLocalProvider({ provider: "faster_whisper" }), true);
  assert.strictEqual(isLocalProvider({ provider: "kokoro" }), true);
  assert.strictEqual(isLocalProvider({ provider: "openai_compatible", base_url: "http://localhost:1234/v1" }), true);
  assert.strictEqual(isLocalProvider({ provider: "openai_compatible", base_url: "https://api.example.com/v1" }), false);

  console.log("PASS: Custom model insertion, deduplication, locality detection, and removal verified");
}

// -----------------------------------------------------------------------------
// Test 3: .env Masked-Secret Payload Sanitization & Filtering
// -----------------------------------------------------------------------------
{
  const serverEntries = [
    {
      key: "GROQ_API_KEY",
      value: MASKED_SECRET_PLACEHOLDER,
      category: "LLM & Vision",
      is_secret: true,
      is_configured: true,
      description: "Groq Cloud API key",
    },
    {
      key: "GEMINI_API_KEY",
      value: "",
      category: "LLM & Vision",
      is_secret: true,
      is_configured: true,
      description: "Google Gemini API key",
    },
    {
      key: "OPENAI_API_KEY",
      value: "",
      category: "LLM & Vision",
      is_secret: true,
      is_configured: false,
      description: "OpenAI API key",
    },
    {
      key: "OLLAMA_TIMEOUT",
      value: "25.0",
      category: "Ollama",
      is_secret: false,
      description: "Local Ollama timeout in seconds",
    },
    {
      key: "OLLAMA_HOST",
      value: "http://127.0.0.1:11434",
      category: "Ollama",
      is_secret: false,
      description: "Local Ollama URL",
    },
  ];

  // Draft initialization keeps secret inputs empty so masked placeholders never bleed into edits
  const drafts = createEnvDrafts(serverEntries);
  assert.strictEqual(drafts[0].value, "");
  assert.strictEqual(drafts[0].is_configured, true);
  assert.strictEqual(drafts[2].is_configured, false);
  assert.strictEqual(drafts[3].value, "25.0");

  // Case A: Only non-secret OLLAMA_TIMEOUT changed; all secrets untouched -> all secrets omitted
  const caseA = drafts.map((d) =>
    d.key === "OLLAMA_TIMEOUT" ? { ...d, value: "35.0", dirty: true } : d,
  );
  const patchA = prepareEnvPatch(caseA);
  assert.deepStrictEqual(patchA.updates, { OLLAMA_TIMEOUT: "35.0" });
  assert.ok(patchA.omittedMaskedKeys.includes("GROQ_API_KEY"));
  assert.ok(patchA.omittedMaskedKeys.includes("GEMINI_API_KEY"));
  assert.ok(patchA.omittedMaskedKeys.includes("OPENAI_API_KEY"));

  // Case B: User types masked placeholder text or asterisks into a secret -> MUST be omitted
  const caseB = drafts.map((d) => {
    if (d.key === "GROQ_API_KEY") return { ...d, value: MASKED_SECRET_PLACEHOLDER, dirty: true };
    if (d.key === "GEMINI_API_KEY") return { ...d, value: "••••••••", dirty: true };
    return d;
  });
  assert.deepStrictEqual(buildEnvPatchPayload(caseB), {});
  assert.strictEqual(isMaskedSecretValue(MASKED_SECRET_PLACEHOLDER), true);
  assert.strictEqual(isMaskedSecretValue("********"), true);
  assert.strictEqual(isMaskedSecretValue("gsk_real_key_12345"), false);

  // Case C: Configured secret cleared to "" WITHOUT allow_clear -> MUST be omitted (never wiped)
  const caseC = drafts.map((d) =>
    d.key === "GROQ_API_KEY" ? { ...d, value: "", dirty: true, allow_clear: false } : d,
  );
  assert.deepStrictEqual(buildEnvPatchPayload(caseC), {});

  // Case D: Configured secret cleared WITH allow_clear: true -> emitted in clear_keys (and omitted from updates)
  const caseD = drafts.map((d) =>
    d.key === "GROQ_API_KEY" ? { ...d, value: "", dirty: true, allow_clear: true } : d,
  );
  const patchD = prepareEnvPatch(caseD);
  assert.deepStrictEqual(patchD.updates, {});
  assert.deepStrictEqual(patchD.clear_keys, ["GROQ_API_KEY"]);

  // Case E: Real new secret entered + custom variable added
  const caseE = [
    ...drafts.map((d) =>
      d.key === "OPENAI_API_KEY" ? { ...d, value: "sk-proj-new-secret-999", dirty: true } : d,
    ),
    {
      key: "CUSTOM_AGENT_MODE",
      value: "turbo",
      initial_value: "",
      is_secret: false,
      dirty: true,
      is_new: true,
      category: "LLM & Vision",
    },
  ];
  assert.deepStrictEqual(buildEnvPatchPayload(caseE), {
    OPENAI_API_KEY: "sk-proj-new-secret-999",
    CUSTOM_AGENT_MODE: "turbo",
  });

  // Filtering by category & search query
  assert.strictEqual(filterEnvEntries(serverEntries, "", "All").length, 5);
  assert.strictEqual(filterEnvEntries(serverEntries, "", "Ollama").length, 2);
  assert.deepStrictEqual(
    filterEnvEntries(serverEntries, "timeout", "Ollama").map((e) => e.key),
    ["OLLAMA_TIMEOUT"],
  );
  assert.deepStrictEqual(
    filterEnvEntries(serverEntries, "gemini", "All").map((e) => e.key),
    ["GEMINI_API_KEY"],
  );

  console.log("PASS: .env masked-secret payload sanitization, clear protection, and search filtering verified");
}

// -----------------------------------------------------------------------------
// Test 4: API Payload Normalizers
// -----------------------------------------------------------------------------
{
  const modelsRes = normalizeModelsConfigResponse({
    pipelines: {
      chat: [{ provider: "ollama", model: "llama3.2:latest", enabled: true }],
      vision: [{ provider: "ollama", model: "moondream:latest", enabled: true }],
    },
  });
  assert.strictEqual(modelsRes.pipelines.chat.length, 1);
  assert.strictEqual(modelsRes.pipelines.chat[0].priority, 1);
  assert.strictEqual(modelsRes.pipelines.planner.length, 0);
  assert.strictEqual(modelsRes.pipelines.embeddings.length, 0);

  const discoverRes = normalizeDiscoverResponse({
    reachable: true,
    host: "http://127.0.0.1:11434",
    models: [
      { name: "qwen2.5-vl:7b", supports_vision: true, supports_tools: true },
      { name: "deepseek-r1:8b", capabilities: ["thinking"] },
    ],
  });
  assert.strictEqual(discoverRes.reachable, true);
  assert.deepStrictEqual(discoverRes.models[0].capabilities, ["vision", "tools"]);
  assert.deepStrictEqual(discoverRes.models[1].capabilities, ["thinking"]);

  const envRes = normalizeEnvResponse({
    entries: [{ key: "OLLAMA_TIMEOUT", value: "25.0", category: "Ollama", is_secret: false }],
    env_path: ".env",
  });
  assert.strictEqual(envRes.entries.length, 1);
  assert.strictEqual(envRes.env_path, ".env");

  console.log("PASS: Response normalizers verified");
}

// -----------------------------------------------------------------------------
// Test 5: Live STT & TTS Providers + Dropdown Model Options (Deepgram & ElevenLabs)
// -----------------------------------------------------------------------------
{
  const sttProvs = getProvidersForPipeline("stt", null);
  assert.ok(sttProvs.includes("deepgram") && sttProvs.includes("elevenlabs") && sttProvs.includes("qwen3_asr") && sttProvs.includes("parakeet") && sttProvs.includes("gemini"), "STT must support deepgram, elevenlabs, qwen3_asr, parakeet & gemini");

  const ttsProvs = getProvidersForPipeline("tts", null);
  assert.ok(ttsProvs.includes("elevenlabs") && ttsProvs.includes("deepgram") && ttsProvs.includes("qwen3_tts") && ttsProvs.includes("fish_speech") && ttsProvs.includes("gemini"), "TTS must support elevenlabs, deepgram, qwen3_tts, fish_speech & gemini");

  const chatProvs = getProvidersForPipeline("chat", null);
  assert.ok(chatProvs.includes("freeLLMModels"), "Chat pipeline must support freeLLMModels gateway");

  const discWithLive = normalizeDiscoverResponse({
    reachable: false,
    models: [],
    cloud_providers: {
      freeLLMModels: { is_configured: true, gateway_online: true, models: { chat: ["free-qwen3-32b", "auto"] } },
      qwen3_asr: { is_configured: true, models: { stt: ["Qwen/Qwen3-ASR-1.7B", "qwen3-asr-flash"] } },
      parakeet: { is_configured: true, models: { stt: ["nvidia/parakeet-tdt-0.6b-v2"] } },
      qwen3_tts: { is_configured: true, models: { tts: ["Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice"] } },
      fish_speech: { is_configured: true, models: { tts: ["fishaudio/openaudio-s1-mini"] } },
      deepgram: { is_configured: true, models: { stt: ["nova-3", "nova-2-meeting"], tts: ["aura-2-thalia-en"] } },
      elevenlabs: { is_configured: true, models: { tts: ["eleven_multilingual_v2", "eleven_flash_v2_5"], stt: ["scribe_v1"] } },
    },
  });
  assert.ok(getLiveModelOptions(discWithLive, "freeLLMModels", "chat").includes("free-qwen3-32b"));
  assert.ok(getLiveModelOptions(discWithLive, "qwen3_asr", "stt").includes("Qwen/Qwen3-ASR-1.7B"));
  assert.ok(getLiveModelOptions(discWithLive, "parakeet", "stt").includes("nvidia/parakeet-tdt-0.6b-v2"));
  assert.ok(getLiveModelOptions(discWithLive, "qwen3_tts", "tts").includes("Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice"));
  assert.ok(getLiveModelOptions(discWithLive, "fish_speech", "tts").includes("fishaudio/openaudio-s1-mini"));
  assert.ok(getLiveModelOptions(discWithLive, "deepgram", "stt").includes("nova-3"));
  assert.ok(getLiveModelOptions(discWithLive, "deepgram", "tts").includes("aura-2-thalia-en"));
  assert.ok(getLiveModelOptions(discWithLive, "elevenlabs", "tts").includes("eleven_flash_v2_5"));
  assert.ok(getLiveModelOptions(discWithLive, "elevenlabs", "stt").includes("scribe_v1"));
  assert.strictEqual(defaultApiKeyEnvForProvider("deepgram"), "DEEPGRAM_API_KEY");
  assert.strictEqual(defaultApiKeyEnvForProvider("elevenlabs"), "ELEVENLABS_API_KEY");
  assert.strictEqual(defaultApiKeyEnvForProvider("qwen3_tts"), "DASHSCOPE_API_KEY");
  assert.strictEqual(defaultApiKeyEnvForProvider("fish_speech"), "FISH_AUDIO_API_KEY");
  assert.strictEqual(defaultApiKeyEnvForProvider("parakeet"), "HF_TOKEN");
  assert.strictEqual(defaultApiKeyEnvForProvider("freeLLMModels"), "FREE_LLM_MODELS_API_KEY");
  assert.strictEqual(defaultBaseUrlForProvider("freeLLMModels"), "http://127.0.0.1:31415/v1");

  console.log("PASS: STT/TTS Deepgram, ElevenLabs, Qwen3-ASR, Qwen3-TTS, Fish Speech, Parakeet, Gemini & freeLLMModels helpers verified");
}

console.log("All adminConfig unit tests PASSED successfully!");
