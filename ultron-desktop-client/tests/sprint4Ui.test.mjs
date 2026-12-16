import assert from "node:assert";
import {
  NEURAL_CORE_PALETTES,
  clampAudioLevel,
  getNeuralCorePalette,
  mapStatusToNeuralCoreState,
} from "../src/lib/neuralCore.ts";
import {
  buildDefaultBriefingActions,
  normalizeAmbientBriefing,
  normalizeAmbientConfig,
} from "../src/lib/ambientHelpers.ts";
import {
  filterSpotlightSuggestions,
  isSpotlightShortcut,
  parseSpotlightInput,
} from "../src/lib/spotlightHelpers.ts";
import {
  DEFAULT_VOICE_PREFERENCES,
  getVoicePreferences,
} from "../src/lib/voicePreferences.ts";

console.log("Running Sprint 4 UI unit tests in tests/sprint4Ui.test.mjs...");

// -----------------------------------------------------------------------------
// 1. NeuralCoreCanvas State & Palette Helpers
// -----------------------------------------------------------------------------
{
  const states = ["idle", "listening", "thinking", "executing", "shielded", "fallback"];
  for (const s of states) {
    const p = getNeuralCorePalette(s);
    assert.ok(p.primary.startsWith("#"), `Palette primary missing for ${s}`);
    assert.ok(p.secondary.startsWith("#"), `Palette secondary missing for ${s}`);
    assert.ok(p.accent.startsWith("#"), `Palette accent missing for ${s}`);
    assert.ok(p.ringSpeed > 0, `Ring speed should be positive for ${s}`);
  }
  assert.strictEqual(Object.keys(NEURAL_CORE_PALETTES).length, 6);

  assert.strictEqual(clampAudioLevel(-0.5), 0);
  assert.strictEqual(clampAudioLevel(0.42), 0.42);
  assert.strictEqual(clampAudioLevel(2.5), 1);
  assert.strictEqual(clampAudioLevel(Number.NaN), 0);

  assert.strictEqual(mapStatusToNeuralCoreState("idle"), "idle");
  assert.strictEqual(mapStatusToNeuralCoreState("idle", { recording: true }), "listening");
  assert.strictEqual(mapStatusToNeuralCoreState("processing"), "thinking");
  assert.strictEqual(mapStatusToNeuralCoreState("working"), "executing");
  assert.strictEqual(mapStatusToNeuralCoreState("speaking"), "executing");
  assert.strictEqual(mapStatusToNeuralCoreState("idle", { shielded: true }), "shielded");
  assert.strictEqual(mapStatusToNeuralCoreState("idle", { fallback: true }), "fallback");
}

// -----------------------------------------------------------------------------
// 2. Ambient Briefing & Config Normalizers
// -----------------------------------------------------------------------------
{
  assert.strictEqual(normalizeAmbientBriefing(null), null);
  assert.strictEqual(normalizeAmbientBriefing({}), null);

  const briefing = normalizeAmbientBriefing({
    briefing: {
      id: "b-1",
      title: "Morning Sync",
      summary: "2 tasks due today and 3 unread messages.",
      urgency: "urgent",
      category: "tasks",
      tasks_due: 2,
      unread_count: 3,
    },
  });
  assert.ok(briefing);
  assert.strictEqual(briefing.id, "b-1");
  assert.strictEqual(briefing.urgency, "high");
  assert.strictEqual(briefing.tasks_due, 2);
  assert.strictEqual(briefing.unread_count, 3);
  assert.ok(briefing.actions.some((a) => a.route === "/tasks"));
  assert.ok(briefing.actions.some((a) => a.route === "/inbox"));

  const defaultActions = buildDefaultBriefingActions({
    category: "general",
    tasks_due: 0,
    unread_count: 0,
  });
  assert.strictEqual(defaultActions.length, 1);
  assert.strictEqual(defaultActions[0].route, "/console");

  const cfg = normalizeAmbientConfig({
    enabled: false,
    interval_minutes: 9999,
    include_inbox: false,
  });
  assert.strictEqual(cfg.enabled, false);
  assert.strictEqual(cfg.interval_minutes, 60); // clamped back to default when out of range
  assert.strictEqual(cfg.include_inbox, false);
  assert.strictEqual(cfg.include_tasks, true);
}

// -----------------------------------------------------------------------------
// 3. SpotlightBar Command/Shortcut Helpers & Voice Preferences
// -----------------------------------------------------------------------------
{
  assert.strictEqual(isSpotlightShortcut({ ctrlKey: true, code: "Space" }), true);
  assert.strictEqual(isSpotlightShortcut({ ctrlKey: true, key: " " }), true);
  assert.strictEqual(isSpotlightShortcut({ ctrlKey: true, altKey: true, code: "Space" }), false);
  assert.strictEqual(isSpotlightShortcut({ ctrlKey: false, code: "Space" }), false);

  assert.deepStrictEqual(parseSpotlightInput("   "), { kind: "empty" });
  assert.deepStrictEqual(parseSpotlightInput("/console"), {
    kind: "navigate",
    path: "/console",
    label: "Voice & Tasks Console",
  });
  assert.deepStrictEqual(parseSpotlightInput("/tasks"), {
    kind: "navigate",
    path: "/tasks",
    label: "Tasks & Routines",
  });
  assert.deepStrictEqual(parseSpotlightInput("open notepad"), {
    kind: "command",
    text: "open notepad",
  });

  const nonAdminRoutes = filterSpotlightSuggestions("", false);
  assert.ok(nonAdminRoutes.every((r) => !r.adminOnly));
  const adminOwnerMatch = filterSpotlightSuggestions("owner", true);
  assert.strictEqual(adminOwnerMatch.length, 1);
  assert.strictEqual(adminOwnerMatch[0].path, "/owner");
  assert.strictEqual(filterSpotlightSuggestions("owner", false).length, 0);

  const prefs = getVoicePreferences();
  assert.deepStrictEqual(prefs, DEFAULT_VOICE_PREFERENCES);
}

console.log("All Sprint 4 UI unit tests passed.");
