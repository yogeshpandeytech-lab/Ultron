import assert from "node:assert";
import { parseScanOutput, isSensitiveWindow } from "../src/desktop/uiScan.ts";
import { UIA_SCRIPT, FORBIDDEN_TOKENS } from "../src/desktop/uiaScript.ts";

console.log("Running uiScan unit tests in tests/uiScan.test.mjs...");

// Test 1: Chrome Restore vs Maximize dedupe
const chromeJson = JSON.stringify({
  sw: 1366,
  sh: 768,
  fg: "Google Chrome",
  ms: 120,
  els: [
    { n: "Restore", t: "Button", x: 445, y: 304, w: 46, h: 39, e: false, a: "view_3" },
    { n: "Maximize", t: "Button", x: 445, y: 304, w: 46, h: 39, e: true, a: "view_2" },
  ],
});
const chromeScan = parseScanOutput(chromeJson, 1366, 768);
assert.strictEqual(chromeScan.elements.length, 1, "Should deduplicate to 1 element");
assert.strictEqual(chromeScan.elements[0].name, "Maximize", "Should keep enabled Maximize over disabled Restore");
assert.strictEqual(chromeScan.elements[0].enabled, true);

// Test 2: Disabled Forward dropped when sharing rect with Reload
const reloadJson = JSON.stringify({
  sw: 1366,
  sh: 768,
  fg: "Google Chrome",
  ms: 100,
  els: [
    { n: "Forward", t: "Button", x: 79, y: 349, w: 34, h: 34, e: false, a: "view_1002" },
    { n: "Reload", t: "Button", x: 79, y: 349, w: 34, h: 34, e: true, a: "view_1003" },
  ],
});
const reloadScan = parseScanOutput(reloadJson, 1366, 768);
assert.strictEqual(reloadScan.elements.length, 1);
assert.strictEqual(reloadScan.elements[0].name, "Reload");

// Test 3: MenuItem preferred over Button container
const menuJson = JSON.stringify({
  sw: 1366,
  sh: 768,
  fg: "Notepad",
  ms: 80,
  els: [
    { n: "File", t: "Button", x: 62, y: 94, w: 41, h: 32, e: true, a: "ContentButton" },
    { n: "File", t: "MenuItem", x: 62, y: 94, w: 41, h: 32, e: true, a: "File" },
  ],
});
const menuScan = parseScanOutput(menuJson, 1366, 768);
assert.strictEqual(menuScan.elements.length, 1);
assert.strictEqual(menuScan.elements[0].type, "MenuItem");

// Test 4: Edit preferred over Pane container
const editJson = JSON.stringify({
  sw: 1366,
  sh: 768,
  fg: "Explorer",
  ms: 90,
  els: [
    { n: "Search container", t: "Pane", x: 100, y: 50, w: 300, h: 30, e: true, a: "" },
    { n: "Search input", t: "Edit", x: 100, y: 50, w: 300, h: 30, e: true, a: "search_box" },
  ],
});
const editScan = parseScanOutput(editJson, 1366, 768);
assert.strictEqual(editScan.elements.length, 1);
assert.strictEqual(editScan.elements[0].name, "Search input");
assert.strictEqual(editScan.elements[0].type, "Edit");

// Test 5: Truncation prioritises interactive content (ListItem, TreeItem, Edit) over generic buttons
const overflowEls = [];
for (let i = 0; i < 120; i++) {
  overflowEls.push({ n: `Button ${i}`, t: "Button", x: 10 + i * 5, y: 10, w: 20, h: 20, e: true, a: "" });
}
for (let i = 0; i < 10; i++) {
  overflowEls.push({ n: `File Row ${i}`, t: "ListItem", x: 10 + i * 50, y: 100, w: 200, h: 25, e: true, a: "" });
}
const overflowJson = JSON.stringify({ sw: 1366, sh: 768, fg: "Explorer", ms: 150, els: overflowEls });
const cappedScan = parseScanOutput(overflowJson, 1366, 768);
assert.strictEqual(cappedScan.elements.length, 120, "Should cap at MAX_ELEMENTS (120)");
const listItems = cappedScan.elements.filter((e) => e.type === "ListItem");
assert.strictEqual(listItems.length, 10, "All 10 ListItems must be retained ahead of generic buttons");

// Test 6: UIA Script syntax balance and forbidden tokens check
const opens = (UIA_SCRIPT.match(/\{/g) || []).length;
const closes = (UIA_SCRIPT.match(/\}/g) || []).length;
assert.strictEqual(opens, closes, `UIA_SCRIPT brace mismatch: ${opens} open vs ${closes} close`);
const parensOpen = (UIA_SCRIPT.match(/\(/g) || []).length;
const parensClose = (UIA_SCRIPT.match(/\)/g) || []).length;
assert.strictEqual(parensOpen, parensClose, `UIA_SCRIPT parenthesis mismatch: ${parensOpen} open vs ${parensClose} close`);
const bracketsOpen = (UIA_SCRIPT.match(/\[/g) || []).length;
const bracketsClose = (UIA_SCRIPT.match(/\]/g) || []).length;
assert.strictEqual(bracketsOpen, bracketsClose, `UIA_SCRIPT bracket mismatch: ${bracketsOpen} open vs ${bracketsClose} close`);
assert.strictEqual((UIA_SCRIPT.match(/'/g) || []).length % 2, 0, "Single quotes must be balanced");
assert.strictEqual(UIA_SCRIPT.includes('"'), false, "Must not contain double quotes");
assert.strictEqual(UIA_SCRIPT.includes('\n'), false, "Must not contain newlines");
for (const tok of FORBIDDEN_TOKENS) {
  assert.strictEqual(
    UIA_SCRIPT.toLowerCase().includes(tok),
    false,
    `UIA_SCRIPT must not contain forbidden token: ${tok}`
  );
}

// Test 7: UIA IsPassword scrubbing
const pwdJson = JSON.stringify({
  sw: 1366,
  sh: 768,
  fg: "Login Portal",
  proc: "chrome",
  ms: 80,
  els: [
    { n: "SuperSecretPassword99!", t: "Edit", x: 200, y: 150, w: 200, h: 30, e: true, a: "pwd_input", pwd: true },
    { n: "Sign In", t: "Button", x: 200, y: 200, w: 100, h: 30, e: true, a: "login_btn", pwd: false },
  ],
});
const pwdScan = parseScanOutput(pwdJson, 1366, 768);
assert.strictEqual(pwdScan.elements.length, 2);
const pwdEl = pwdScan.elements.find((e) => e.type === "Edit");
assert.strictEqual(pwdEl.name, "[REDACTED_PASSWORD]", "Password field value must be redacted");
assert.strictEqual(pwdEl.is_password, true);
assert.strictEqual(pwdScan.elements[1].name, "Sign In");

// Test 8: Sensitive window protection in parseScanOutput
const sensitiveApps = [
  { fg: "1Password - Master Vault", proc: "1password" },
  { fg: "Bitwarden Desktop", proc: "bitwarden" },
  { fg: "KeePass Password Safe", proc: "KeePass" },
  { fg: "Chase Online Banking - Chrome", proc: "chrome" },
  { fg: "PayPal: Summary - Edge", proc: "msedge" },
  { fg: "HDFC Bank NetBanking", proc: "chrome" },
  { fg: "Inbox - user@example.com - Outlook", proc: "outlook" },
];
for (const app of sensitiveApps) {
  const sensJson = JSON.stringify({
    sw: 1366,
    sh: 768,
    fg: app.fg,
    proc: app.proc,
    ms: 50,
    els: [{ n: "Account Balance $50,000", t: "Text", x: 10, y: 10, w: 100, h: 20, e: true, a: "" }],
  });
  const sensScan = parseScanOutput(sensJson, 1366, 768);
  assert.strictEqual(sensScan.blocked, "sensitive_window", `App ${app.fg} should be blocked as sensitive_window`);
  assert.strictEqual(sensScan.elements.length, 0, `App ${app.fg} elements must be emptied`);
}

// Test 9: isSensitiveWindow allowlist support
assert.strictEqual(isSensitiveWindow("Personal Mail - Outlook", "outlook"), true);
assert.strictEqual(isSensitiveWindow("Personal Mail - Outlook", "outlook", ["Outlook"]), false, "Allowlist should bypass block");

// Test 10: D.1 Exact process match: Chrome titled 'outlook' is NOT allowed by outlook.exe entry
const structuredAllowlist = [{ process: "outlook.exe" }];
assert.strictEqual(
  isSensitiveWindow("Outlook - inbox", "outlook.exe", structuredAllowlist),
  false,
  "Real Outlook process should be allowed"
);
assert.strictEqual(
  isSensitiveWindow("Outlook - inbox", "chrome.exe", structuredAllowlist),
  true,
  "Chrome titled outlook must NOT be allowed by outlook.exe entry (blocked by default deny)"
);
assert.strictEqual(
  isSensitiveWindow("Chase Online Banking", "chrome.exe", structuredAllowlist),
  true,
  "Bank page must stay blocked"
);

// Test 11: D.2 Fail-closed on fetch error: empty allowlist and default deny
import { syncPrivacySettingsFromBackend, getPrivacySettings } from "../src/desktop/uiScan.ts";
// Mock failing fetch
const origFetch = globalThis.fetch;
globalThis.fetch = async () => { throw new Error("Network error"); };
await syncPrivacySettingsFromBackend("http://127.0.0.1:8000", "dummy_token");
globalThis.fetch = origFetch;
const privacySettings = getPrivacySettings();
assert.deepStrictEqual(privacySettings.allowlist, [], "Allowlist must be empty on fetch failure (fail-closed)");
assert.strictEqual(isSensitiveWindow("Chase Online", "chrome"), true, "Default deny set blocks bank page");

// Test 12: Shared shield titles fixture verification
import fs from "node:fs";
import path from "node:path";
const fixturePath = path.resolve("../evidence/shield_titles_fixture.json");
if (fs.existsSync(fixturePath)) {
  const fixture = JSON.parse(fs.readFileSync(fixturePath, "utf-8"));
  for (const item of fixture.sensitive) {
    assert.strictEqual(
      isSensitiveWindow(item.title, item.process),
      true,
      `Expected sensitive window for: ${item.title} (${item.process})`
    );
  }
  for (const item of fixture.safe) {
    assert.strictEqual(
      isSensitiveWindow(item.title, item.process),
      false,
      `Expected safe window for: ${item.title} (${item.process})`
    );
  }
  console.log("PASS: Shared shield titles fixture verified against uiScan.ts");
}

console.log("All uiScan unit tests (including password and sensitive window checks) PASSED successfully!");

