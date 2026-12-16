import assert from "node:assert";
import {
  buildPresenceGateViewModel,
  DEFAULT_PRESENCE_STATUS,
  formatPresenceSourceName,
  formatPresenceSourcesSummary,
  normalizePresenceEnrollResult,
  normalizePresenceStatus,
  normalizePresenceVerifyResult,
  shouldShowPresenceGate,
} from "../src/lib/presenceHelpers.ts";

console.log("Running Owner Vision Presence UI unit tests in tests/presenceUi.test.mjs...");

// -----------------------------------------------------------------------------
// 1. Default & Status Normalizer
// -----------------------------------------------------------------------------
{
  assert.strictEqual(DEFAULT_PRESENCE_STATUS.enabled, false, "Presence must be OFF by default");
  assert.strictEqual(DEFAULT_PRESENCE_STATUS.enrolled, false);
  assert.strictEqual(DEFAULT_PRESENCE_STATUS.poll_interval_seconds, 20);

  const empty = normalizePresenceStatus(null);
  assert.deepStrictEqual(empty, DEFAULT_PRESENCE_STATUS);

  const nested = normalizePresenceStatus({
    status: {
      enabled: true,
      enrolled: true,
      enrolled_at: "2026-12-12T18:00:00Z",
      last_verified_at: "2026-12-12T19:00:00Z",
      poll_interval_seconds: 30,
    },
  });
  assert.strictEqual(nested.enabled, true);
  assert.strictEqual(nested.enrolled, true);
  assert.strictEqual(nested.enrolled_at, "2026-12-12T18:00:00Z");
  assert.strictEqual(nested.last_verified_at, "2026-12-12T19:00:00Z");
  assert.strictEqual(nested.poll_interval_seconds, 30);

  const clamped = normalizePresenceStatus({ enabled: true, poll_interval_seconds: 9999 });
  assert.strictEqual(clamped.poll_interval_seconds, 20);
}

// -----------------------------------------------------------------------------
// 2. Enroll & Verify Normalizers
// -----------------------------------------------------------------------------
{
  const enrolled = normalizePresenceEnrollResult({
    enrolled: true,
    enrolled_at: "2026-12-12T19:15:00Z",
    message: "Face profile saved locally",
  });
  assert.strictEqual(enrolled.enrolled, true);
  assert.strictEqual(enrolled.enrolled_at, "2026-12-12T19:15:00Z");
  assert.strictEqual(enrolled.message, "Face profile saved locally");

  const cleared = normalizePresenceEnrollResult({});
  assert.strictEqual(cleared.enrolled, false);
  assert.strictEqual(cleared.enrolled_at, null);

  const verified = normalizePresenceVerifyResult({
    owner_verified: true,
    confidence: 0.94,
    prompt_message: "Welcome back! You have unread updates on Microsoft Teams and Gmail.",
    pending_sources: ["teams", "  ", "gmail"],
    pending_count: 4,
    cooldown_active: false,
  });
  assert.strictEqual(verified.owner_verified, true);
  assert.strictEqual(verified.confidence, 0.94);
  assert.deepStrictEqual(verified.pending_sources, ["teams", "gmail"]);
  assert.strictEqual(verified.pending_count, 4);
  assert.strictEqual(verified.cooldown_active, false);
}

// -----------------------------------------------------------------------------
// 3. Update-Gate Display Helpers
// -----------------------------------------------------------------------------
{
  assert.strictEqual(formatPresenceSourceName("teams"), "Microsoft Teams");
  assert.strictEqual(formatPresenceSourceName("microsoft_teams"), "Microsoft Teams");
  assert.strictEqual(formatPresenceSourceName("linkedin"), "LinkedIn");
  assert.strictEqual(formatPresenceSourceName("gmail"), "Gmail");
  assert.strictEqual(formatPresenceSourceName("custom_feed"), "Custom Feed");

  assert.strictEqual(formatPresenceSourcesSummary(["teams"]), "Microsoft Teams");
  assert.strictEqual(
    formatPresenceSourcesSummary(["teams", "microsoft_teams", "linkedin"]),
    "Microsoft Teams & LinkedIn",
  );
  assert.strictEqual(
    formatPresenceSourcesSummary(["teams", "linkedin", "gmail"]),
    "Microsoft Teams, LinkedIn & Gmail",
  );

  // Gate should NOT show when unverified, missing prompt, or empty pending_sources
  assert.strictEqual(shouldShowPresenceGate(null), false);
  assert.strictEqual(
    shouldShowPresenceGate(
      normalizePresenceVerifyResult({
        owner_verified: false,
        prompt_message: "Unread updates",
        pending_sources: ["gmail"],
      }),
    ),
    false,
  );
  assert.strictEqual(
    shouldShowPresenceGate(
      normalizePresenceVerifyResult({
        owner_verified: true,
        prompt_message: "   ",
        pending_sources: ["gmail"],
      }),
    ),
    false,
  );
  assert.strictEqual(
    shouldShowPresenceGate(
      normalizePresenceVerifyResult({
        owner_verified: true,
        prompt_message: "Welcome back",
        pending_sources: [],
      }),
    ),
    false,
  );

  const valid = normalizePresenceVerifyResult({
    owner_verified: true,
    prompt_message: "3 unread messages waiting for your review.",
    pending_sources: ["teams", "linkedin", "gmail"],
    pending_count: 3,
  });
  assert.strictEqual(shouldShowPresenceGate(valid), true);

  const vm = buildPresenceGateViewModel(valid);
  assert.ok(vm);
  assert.strictEqual(vm.title, "Owner Verified · Microsoft Teams, LinkedIn & Gmail");
  assert.deepStrictEqual(vm.sources, ["Microsoft Teams", "LinkedIn", "Gmail"]);
  assert.strictEqual(vm.promptMessage, "3 unread messages waiting for your review.");
  assert.strictEqual(vm.pendingCount, 3);
}

console.log("✅ All Owner Vision Presence UI tests passed.");
