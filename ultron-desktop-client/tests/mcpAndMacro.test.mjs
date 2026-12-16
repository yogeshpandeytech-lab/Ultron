import assert from "node:assert";
import {
  MASKED_SECRET_PLACEHOLDER,
  buildMacroPayloadFromTask,
  buildMcpSecretMap,
  canSaveTaskAsMacro,
  createMcpKeyValueRows,
  defaultMacroNameFromGoal,
  formatArgsString,
  isLikelySecretKey,
  isMaskedMcpSecret,
  normalizeAppNotesResponse,
  normalizeMacrosResponse,
  normalizeMcpServersResponse,
  parseArgsString,
  removeMcpServer,
  toggleMcpToolInList,
  upsertMcpServer,
} from "../src/api/mcp.ts";
import { shouldSuppressBusyStreamFrame } from "../src/lib/remoteViewing.ts";

console.log("Running MCP Hub & Macro unit tests in tests/mcpAndMacro.test.mjs...");

// -----------------------------------------------------------------------------
// Test 1: MCP Server & Tool Normalization + State Helpers
// -----------------------------------------------------------------------------
{
  const normalized = normalizeMcpServersResponse({
    servers: [
      {
        id: "github",
        name: "GitHub MCP",
        transport: "stdio",
        enabled: true,
        command: "npx",
        args: ["-y", "@modelcontextprotocol/server-github"],
        env: { GITHUB_PERSONAL_ACCESS_TOKEN: MASKED_SECRET_PLACEHOLDER, LOG_LEVEL: "info" },
      },
      {
        id: "docs-sse",
        name: "Docs SSE",
        transport: "sse",
        enabled: false,
        url: "https://mcp.example.com/sse",
        headers: { Authorization: "****" },
      },
    ],
    tools: [
      { server_id: "github", name: "create_issue", description: "Create GitHub issue", enabled: true, risk: "medium" },
      { server_id: "github", name: "delete_repo", description: "Delete repository", enabled: false, risk: "high" },
      { server_id: "docs-sse", name: "search_docs", enabled: true, risk: "low" },
    ],
    statuses: [
      { server_id: "github", connected: true, status: "connected", latency_ms: 42, tool_count: 2 },
    ],
  });

  assert.strictEqual(normalized.servers.length, 2);
  assert.strictEqual(normalized.servers[0].transport, "stdio");
  assert.strictEqual(normalized.servers[1].transport, "sse");
  assert.strictEqual(normalized.tools.length, 3);
  assert.strictEqual(normalized.tools[1].risk, "high");
  assert.strictEqual(normalized.statuses.github.connected, true);
  assert.strictEqual(normalized.statuses.github.latency_ms, 42);

  // Toggle individual tool immutably
  const toggled = toggleMcpToolInList(normalized.tools, "github", "delete_repo", true);
  assert.strictEqual(toggled[1].enabled, true);
  assert.strictEqual(normalized.tools[1].enabled, false);

  // Upsert & remove server immutably
  const updated = upsertMcpServer(normalized.servers, { ...normalized.servers[1], enabled: true });
  assert.strictEqual(updated[1].enabled, true);
  assert.strictEqual(normalized.servers[1].enabled, false);

  const removed = removeMcpServer(updated, "docs-sse");
  assert.strictEqual(removed.length, 1);
  assert.strictEqual(removed[0].id, "github");

  // Args parsing & formatting
  const parsedArgs = parseArgsString('-y "@scope/my server" --flag');
  assert.deepStrictEqual(parsedArgs, ["-y", "@scope/my server", "--flag"]);
  assert.strictEqual(formatArgsString(parsedArgs), '-y "@scope/my server" --flag');

  console.log("PASS: MCP server/tool normalization and immutable state helpers verified");
}

// -----------------------------------------------------------------------------
// Test 2: MCP Secret Env/Header Masking & Safe Serialization
// -----------------------------------------------------------------------------
{
  assert.strictEqual(isLikelySecretKey("GITHUB_TOKEN"), true);
  assert.strictEqual(isLikelySecretKey("Authorization"), true);
  assert.strictEqual(isLikelySecretKey("LOG_LEVEL"), false);
  assert.strictEqual(isMaskedMcpSecret(MASKED_SECRET_PLACEHOLDER), true);
  assert.strictEqual(isMaskedMcpSecret("••••••••"), true);
  assert.strictEqual(isMaskedMcpSecret("ghp_realToken123"), false);

  const rows = createMcpKeyValueRows({
    GITHUB_TOKEN: MASKED_SECRET_PLACEHOLDER,
    LOG_LEVEL: "debug",
  });
  assert.strictEqual(rows[0].value, "");
  assert.strictEqual(rows[0].is_secret, true);
  assert.strictEqual(rows[0].original_masked, MASKED_SECRET_PLACEHOLDER);
  assert.strictEqual(rows[1].value, "debug");
  assert.strictEqual(rows[1].is_secret, false);

  // Untouched masked secret preserves original masked placeholder
  const serializedUntouched = buildMcpSecretMap(rows);
  assert.deepStrictEqual(serializedUntouched, {
    GITHUB_TOKEN: MASKED_SECRET_PLACEHOLDER,
    LOG_LEVEL: "debug",
  });

  // Edited secret replaces placeholder with new value
  const editedRows = rows.map((r) =>
    r.key === "GITHUB_TOKEN" ? { ...r, value: "ghp_newSecret999", dirty: true } : r,
  );
  assert.deepStrictEqual(buildMcpSecretMap(editedRows), {
    GITHUB_TOKEN: "ghp_newSecret999",
    LOG_LEVEL: "debug",
  });

  console.log("PASS: MCP secret env/header masking and safe serialization verified");
}

// -----------------------------------------------------------------------------
// Test 3: Macro Formatting, Eligibility & Normalization
// -----------------------------------------------------------------------------
{
  // Only completed multi-step runs (>= 2 steps) can be saved as macros
  assert.strictEqual(canSaveTaskAsMacro("running", "open notepad", [{ title: "1" }, { title: "2" }]), false);
  assert.strictEqual(canSaveTaskAsMacro("done", "open notepad", [{ title: "1" }]), false);
  assert.strictEqual(canSaveTaskAsMacro("done", "   ", [{ title: "1" }, { title: "2" }]), false);
  assert.strictEqual(
    canSaveTaskAsMacro("done", "Deploy staging and notify team", [
      { title: "Run build", status: "completed" },
      { title: "Post Slack summary", status: "completed" },
    ]),
    true,
  );

  const payload = buildMacroPayloadFromTask("  Staging Deploy  ", "  Deploy staging  ", [
    { title: "Step 1", status: "completed" },
    { title: "Step 2", status: "completed" },
  ]);
  assert.strictEqual(payload.name, "Staging Deploy");
  assert.strictEqual(payload.goal, "Deploy staging");
  assert.strictEqual(payload.steps.length, 2);

  assert.throws(() => buildMacroPayloadFromTask("   ", "goal", []), /name is required/i);
  assert.throws(() => buildMacroPayloadFromTask("Macro", "   ", []), /goal is required/i);

  assert.strictEqual(
    defaultMacroNameFromGoal("Open browser, check GitHub notifications, and summarize"),
    "Open browser, check GitHub notification...",
  );

  const macros = normalizeMacrosResponse({
    macros: [
      {
        id: "m-1",
        name: "Morning Briefing",
        goal: "Check calendar and unread emails",
        steps: [{ title: "Read calendar" }, { title: "Read inbox" }],
      },
    ],
  });
  assert.strictEqual(macros.length, 1);
  assert.strictEqual(macros[0].id, "m-1");
  assert.strictEqual(macros[0].steps.length, 2);

  console.log("PASS: Macro formatting, multi-step eligibility, and normalization verified");
}

// -----------------------------------------------------------------------------
// Test 4: Per-App Notes Normalization & Busy-Screen ROI Suppression Gate
// -----------------------------------------------------------------------------
{
  const normalizedNotes = normalizeAppNotesResponse({
    apps: {
      chrome: ["  Use Ctrl+L for URL bar  ", ""],
      outlook: ["Confirm recipient before Send"],
    },
  });
  assert.deepStrictEqual(normalizedNotes, {
    chrome: ["Use Ctrl+L for URL bar"],
    outlook: ["Confirm recipient before Send"],
  });

  // Identical frame under heartbeat suppressed
  assert.strictEqual(
    shouldSuppressBusyStreamFrame({
      prevFingerprint: "1000:abc|Chrome|chrome",
      nextFingerprint: "1000:abc|Chrome|chrome",
      prevByteLength: 10000,
      nextByteLength: 10000,
      elapsedMs: 400,
    }),
    true,
  );

  // Minor localized jitter (< 1.2% byte delta) in same window suppressed before heartbeat
  assert.strictEqual(
    shouldSuppressBusyStreamFrame({
      prevFingerprint: "10000:abc|YouTube|chrome",
      nextFingerprint: "10050:abd|YouTube|chrome",
      prevByteLength: 10000,
      nextByteLength: 10050,
      elapsedMs: 500,
    }),
    true,
  );

  // Heartbeat expiry or foreground change breaks suppression
  assert.strictEqual(
    shouldSuppressBusyStreamFrame({
      prevFingerprint: "10000:abc|YouTube|chrome",
      nextFingerprint: "10050:abd|YouTube|chrome",
      prevByteLength: 10000,
      nextByteLength: 10050,
      elapsedMs: 1600,
    }),
    false,
  );
  assert.strictEqual(
    shouldSuppressBusyStreamFrame({
      prevFingerprint: "10000:abc|YouTube|chrome",
      nextFingerprint: "10050:abd|Gmail|chrome",
      prevByteLength: 10000,
      nextByteLength: 10050,
      elapsedMs: 200,
    }),
    false,
  );

  console.log("PASS: App notes normalization and busy-screen stream suppression verified");
}

console.log("All MCP Hub & Macro unit tests PASSED successfully!");
