import assert from "node:assert";
import { normalizeRules } from "../src/api/ultronSelf.ts";

console.log("Running learned-rules tests in tests/ultronSelf.test.mjs...");

assert.deepStrictEqual(normalizeRules(null), []);
assert.deepStrictEqual(normalizeRules({ rules: "nope" }), []);
const rules = normalizeRules({
  rules: [
    { id: "r1", rule: " Reply in Hinglish ", category: "language", learned_from: "chat", active: true },
    { id: "r2", rule: "Use Chrome", learned_from: "voice", active: false },
    { id: "r3", rule: "   " },
    "junk",
  ],
});
assert.strictEqual(rules.length, 2, "blank and junk rules are dropped");
assert.strictEqual(rules[0].rule, "Reply in Hinglish");
assert.strictEqual(rules[1].active, false, "a paused rule stays paused");
assert.strictEqual(normalizeRules({ rules: [{ id: "x", rule: "a" }] })[0].active, true, "missing active means active");

console.log("All learned-rules tests passed.");
