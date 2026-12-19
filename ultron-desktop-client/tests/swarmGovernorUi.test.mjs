import assert from "node:assert";
import {
  computeBudgetUsagePct,
  DEFAULT_GOVERNOR_STATE,
  DEFAULT_SWARM_AGENTS,
  formatAuditStatus,
  formatConfidencePct,
  normalizeGovernorState,
  normalizeSwarmAgent,
  normalizeSwarmRunResult,
  normalizeSwarmState,
  toAgentCard,
  toggleSwarmAgent,
  upsertSwarmAgent,
} from "../src/api/swarmGovernor.ts";

console.log("Running AI Swarm & Governor UI unit tests in tests/swarmGovernorUi.test.mjs...");

// -----------------------------------------------------------------------------
// 1. Swarm & Governor State Normalizers
// -----------------------------------------------------------------------------
{
  const empty = normalizeSwarmState(null);
  assert.deepStrictEqual(empty.agents, []);
  assert.strictEqual(empty.governor.global_halted, DEFAULT_GOVERNOR_STATE.global_halted);
  assert.strictEqual(empty.governor.privacy_mode, "balanced");
  assert.strictEqual(empty.governor.daily_budget_usd, 5.0);

  const populated = normalizeSwarmState({
    agents: [
      { id: "coder", name: "Coder", role: "coder", enabled: true, local: true },
      { id: "researcher", name: "Researcher", role: "researcher", enabled: false, execution_mode: "cloud" },
    ],
    governor: {
      global_halted: true,
      halt_reason: "Emergency stop",
      privacy_mode: "Local-Only Lock",
      daily_budget_usd: 12.5,
      spent_today_usd: 3.25,
      audit_ledger: [
        {
          id: "aud-1",
          timestamp: "2026-12-12T19:50:00Z",
          goal: "Refactor auth",
          agent_id: "coder",
          execution_mode: "local",
          cost_usd: 0.002,
          verification_status: "verified",
          confidence: 0.96,
        },
      ],
    },
  });

  assert.strictEqual(populated.agents.length, 2);
  assert.strictEqual(populated.agents[0].execution_mode, "local");
  assert.strictEqual(populated.agents[0].is_custom, false);
  assert.strictEqual(populated.agents[1].execution_mode, "cloud");
  assert.strictEqual(populated.agents[1].enabled, false);
  assert.strictEqual(populated.governor.global_halted, true);
  assert.strictEqual(populated.governor.halt_reason, "Emergency stop");
  assert.strictEqual(populated.governor.privacy_mode, "local_only");
  assert.strictEqual(populated.governor.daily_budget_usd, 12.5);
  assert.strictEqual(populated.governor.spent_today_usd, 3.25);
  assert.strictEqual(populated.governor.audit_ledger.length, 1);
  assert.strictEqual(populated.governor.audit_ledger[0].confidence, 0.96);

  const govOnly = normalizeGovernorState({ halted: false, mode: "balanced", budget_usd: 10, spent_usd: 2 });
  assert.strictEqual(govOnly.global_halted, false);
  assert.strictEqual(govOnly.privacy_mode, "balanced");
  assert.strictEqual(govOnly.daily_budget_usd, 10);
  assert.strictEqual(govOnly.spent_today_usd, 2);
}

// -----------------------------------------------------------------------------
// 2. Immutable State Helpers: toggleSwarmAgent & upsertSwarmAgent
// -----------------------------------------------------------------------------
{
  const original = DEFAULT_SWARM_AGENTS.map((a) => ({ ...a }));
  const toggled = toggleSwarmAgent(original, "researcher");
  assert.notStrictEqual(toggled, original);
  assert.strictEqual(original.find((a) => a.id === "researcher")?.enabled, true);
  assert.strictEqual(toggled.find((a) => a.id === "researcher")?.enabled, false);

  const forced = toggleSwarmAgent(toggled, "researcher", false);
  assert.strictEqual(forced.find((a) => a.id === "researcher")?.enabled, false);

  // The backend's own card format must survive a round trip, or toggling one agent toggles or loses them all.
  const card = {
    agent_id: "researcher", name: "R", description: "d", skills: ["rag"], model_pipeline: "chat", is_cloud: true,
    enabled: true, endpoint_url: null, api_key_env: null, estimated_cost_usd: 0.01,
  };
  const parsed = normalizeSwarmAgent(card);
  assert.strictEqual(parsed.id, "researcher");
  assert.strictEqual(parsed.is_custom, false);
  assert.strictEqual(parsed.execution_mode, "cloud");
  assert.deepStrictEqual(toAgentCard(parsed), card);

  const custom = normalizeSwarmAgent({
    id: "sec_auditor",
    name: "Security Auditor",
    role: "sec_auditor",
    execution_mode: "local",
    model: "qwen2.5-14b",
  });
  assert.strictEqual(custom.is_custom, true);

  const added = upsertSwarmAgent(original, custom);
  assert.strictEqual(added.length, original.length + 1);
  assert.strictEqual(original.length, DEFAULT_SWARM_AGENTS.length);

  const updated = upsertSwarmAgent(added, { ...custom, enabled: false, execution_mode: "cloud" });
  assert.strictEqual(updated.length, added.length);
  assert.strictEqual(updated.find((a) => a.id === "sec_auditor")?.enabled, false);
  assert.strictEqual(updated.find((a) => a.id === "sec_auditor")?.execution_mode, "cloud");
}

// -----------------------------------------------------------------------------
// 3. Swarm Run Normalizer & Audit / Budget Formatters
// -----------------------------------------------------------------------------
{
  const run = normalizeSwarmRunResult({
    goal: "Check PR security",
    status: "completed",
    subtasks: [
      { id: "s1", agent_id: "coder", title: "Inspect diff", status: "completed", local: true, cost_usd: 0 },
      { id: "s2", agent_id: "verifier", title: "Verify findings", status: "completed", local: true, cost_usd: 0.001 },
    ],
    verification: {
      verified: true,
      confidence: 92,
      verifier_agent: "verifier",
      summary: "All checks passed.",
    },
    total_cost_usd: 0.001,
  });

  assert.strictEqual(run.subtasks.length, 2);
  assert.strictEqual(run.verification.verified, true);
  assert.strictEqual(run.verification.confidence, 0.92);
  assert.strictEqual(formatConfidencePct(run.verification.confidence), "92%");
  assert.strictEqual(formatConfidencePct(null), "—");

  assert.deepStrictEqual(formatAuditStatus("verified"), { label: "Verified", tone: "ok" });
  assert.deepStrictEqual(formatAuditStatus("pending"), { label: "Pending", tone: "warn" });
  assert.deepStrictEqual(formatAuditStatus("halted"), { label: "Halted", tone: "bad" });
  assert.deepStrictEqual(formatAuditStatus("blocked"), { label: "Blocked", tone: "bad" });
  assert.deepStrictEqual(formatAuditStatus(""), { label: "Unknown", tone: "neutral" });

  assert.strictEqual(computeBudgetUsagePct(2.5, 10), 25);
  assert.strictEqual(computeBudgetUsagePct(15, 10), 100);
  assert.strictEqual(computeBudgetUsagePct(1, 0), 0);
}

console.log("All AI Swarm & Governor UI unit tests passed.");
