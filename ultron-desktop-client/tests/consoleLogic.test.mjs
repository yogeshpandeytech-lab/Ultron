import assert from "node:assert";

/**
 * Pure logic functions backing Console.tsx command bar and dual-mode voice state.
 */
export function parseSlashCommand(rawInput) {
  const trimmed = (rawInput || "").trim();
  if (!trimmed) {
    return { type: "empty", query: "", expanded: "" };
  }
  if (trimmed === "/stop" || trimmed.startsWith("/stop ")) {
    return { type: "stop", isEmergencyStop: true, query: "/stop", expanded: "/stop" };
  }
  if (trimmed.startsWith("/search ")) {
    const q = trimmed.slice(8).trim();
    return { type: "search", query: q, expanded: `search the web for ${q}` };
  }
  if (trimmed.startsWith("/open ")) {
    const app = trimmed.slice(6).trim();
    return { type: "open", target: app, expanded: `open application ${app}` };
  }
  if (trimmed.startsWith("/task ")) {
    const goal = trimmed.slice(6).trim();
    return { type: "task", query: goal, expanded: goal };
  }
  return { type: "normal", query: trimmed, expanded: trimmed };
}

export function shouldBargeInOnInput(voiceStatus, isTyping) {
  return voiceStatus === "speaking" && isTyping;
}

export function computeNextVoiceState(currentState, event) {
  switch (event) {
    case "INTERRUPT":
      return "idle";
    case "START_TALKING":
      return "listening";
    case "AUDIO_REC_STOP":
      return "processing";
    case "TTS_START":
      return "speaking";
    default:
      return currentState;
  }
}

// --------------------------------------------------------------------------
// TEST EXECUTION
// --------------------------------------------------------------------------
console.log("Running consoleLogic unit tests in tests/consoleLogic.test.mjs...");

// 1. Slash command parsing
const searchCmd = parseSlashCommand("/search latest AI models");
assert.strictEqual(searchCmd.type, "search");
assert.strictEqual(searchCmd.query, "latest AI models");
assert.strictEqual(searchCmd.expanded, "search the web for latest AI models");

const openCmd = parseSlashCommand("/open notepad");
assert.strictEqual(openCmd.type, "open");
assert.strictEqual(openCmd.target, "notepad");
assert.strictEqual(openCmd.expanded, "open application notepad");

const taskCmd = parseSlashCommand("/task clean temp folder");
assert.strictEqual(taskCmd.type, "task");
assert.strictEqual(taskCmd.query, "clean temp folder");

const stopCmd = parseSlashCommand("/stop");
assert.strictEqual(stopCmd.type, "stop");
assert.strictEqual(stopCmd.isEmergencyStop, true);

const normalCmd = parseSlashCommand("open browser and check mail");
assert.strictEqual(normalCmd.type, "normal");
assert.strictEqual(normalCmd.expanded, "open browser and check mail");

console.log("PASS: Slash command parsing logic verified across all prefixes");

// 2. Barge-in & State Transitions
assert.strictEqual(shouldBargeInOnInput("speaking", true), true);
assert.strictEqual(shouldBargeInOnInput("idle", true), false);
assert.strictEqual(shouldBargeInOnInput("listening", true), false);

assert.strictEqual(computeNextVoiceState("speaking", "INTERRUPT"), "idle");
assert.strictEqual(computeNextVoiceState("idle", "START_TALKING"), "listening");
assert.strictEqual(computeNextVoiceState("listening", "AUDIO_REC_STOP"), "processing");
assert.strictEqual(computeNextVoiceState("processing", "TTS_START"), "speaking");

console.log("PASS: Dual-mode voice barge-in and state transitions verified");
console.log("All consoleLogic unit tests PASSED successfully!");
