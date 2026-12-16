import assert from "node:assert";

// Set up minimal mock window environment for Node execution
globalThis.window = {
  setTimeout: setTimeout,
  clearTimeout: clearTimeout,
};
globalThis.localStorage = {
  getItem: () => null,
  setItem: () => {},
};

// Import pure chat utility functions
import { analyzeChatHeading, compareChatMessages, mapRoleFromHistory } from "../src/lib/chatUtils.ts";

console.log("Running chat ordering and role mapping unit tests in tests/chatOrder.test.mjs...");

// -----------------------------------------------------------------------------
// Test 1: compareChatMessages sorts identical timestamps numerically by ID
// -----------------------------------------------------------------------------
{
  const fixedTime = new Date("2026-11-22T10:00:00.000Z");

  const msg9 = { id: "9", role: "user", text: "Nine", at: fixedTime };
  const msg10 = { id: "10", role: "user", text: "Ten", at: fixedTime };
  const msg11 = { id: "11", role: "user", text: "Eleven", at: fixedTime };

  // Pass shuffled array
  const shuffled = [msg11, msg9, msg10];
  const sorted = [...shuffled].sort(compareChatMessages);

  assert.strictEqual(sorted[0].id, "9", "First message must be ID 9");
  assert.strictEqual(sorted[1].id, "10", "Second message must be ID 10");
  assert.strictEqual(sorted[2].id, "11", "Third message must be ID 11");
  console.log("PASS: 3 messages with the same timestamp and numeric ids '9', '10', '11' stay in 9, 10, 11 order");
}

// -----------------------------------------------------------------------------
// Test 2: compareChatMessages sorts prefixed IDs like "h-9", "h-10", "h-11" numerically
// -----------------------------------------------------------------------------
{
  const fixedTime = new Date("2026-11-22T10:00:00.000Z");

  const msgH9 = { id: "h-9", role: "user", text: "Nine", at: fixedTime };
  const msgH10 = { id: "h-10", role: "user", text: "Ten", at: fixedTime };
  const msgH11 = { id: "h-11", role: "user", text: "Eleven", at: fixedTime };

  const shuffled = [msgH11, msgH9, msgH10];
  const sorted = [...shuffled].sort(compareChatMessages);

  assert.strictEqual(sorted[0].id, "h-9", "First message must be ID h-9");
  assert.strictEqual(sorted[1].id, "h-10", "Second message must be ID h-10");
  assert.strictEqual(sorted[2].id, "h-11", "Third message must be ID h-11");
  console.log("PASS: 3 messages with identical timestamp and 'h-*' prefixed ids ('h-9', 'h-10', 'h-11') stay in 9, 10, 11 order");
}

// -----------------------------------------------------------------------------
// Test 3: compareChatMessages sorts by timestamp first when timestamps differ
// -----------------------------------------------------------------------------
{
  const tEarlier = new Date("2026-11-22T09:00:00.000Z");
  const tLater = new Date("2026-11-22T10:00:00.000Z");

  const olderMsg = { id: "h-50", role: "user", text: "Older", at: tEarlier };
  const newerMsg = { id: "h-2", role: "assistant", text: "Newer", at: tLater };

  const sorted = [newerMsg, olderMsg].sort(compareChatMessages);
  assert.strictEqual(sorted[0].id, "h-50");
  assert.strictEqual(sorted[1].id, "h-2");
  console.log("PASS: Earlier timestamp message sorts before later timestamp regardless of ID");
}

// -----------------------------------------------------------------------------
// Test 4: Unit-test mapRoleFromHistory for modern and legacy schema pairs
// -----------------------------------------------------------------------------
{
  // (3, 2) -> assistant (modern bot reply)
  assert.strictEqual(
    mapRoleFromHistory({ sender_chatRole_id: 3, receiver_chatRole_id: 2 }),
    "assistant",
    "(3, 2) must map to assistant",
  );

  // (2, 3) -> user (modern user prompt)
  assert.strictEqual(
    mapRoleFromHistory({ sender_chatRole_id: 2, receiver_chatRole_id: 3 }),
    "user",
    "(2, 3) must map to user",
  );

  // (2, 1) -> assistant (legacy bot reply)
  assert.strictEqual(
    mapRoleFromHistory({ sender_chatRole_id: 2, receiver_chatRole_id: 1 }),
    "assistant",
    "(2, 1) legacy must map to assistant",
  );

  // (1, 2) -> user (legacy user prompt)
  assert.strictEqual(
    mapRoleFromHistory({ sender_chatRole_id: 1, receiver_chatRole_id: 2 }),
    "user",
    "(1, 2) legacy must map to user",
  );

  console.log("PASS: mapRoleFromHistory correctly maps (3,2)->assistant, (2,3)->user, (2,1)->assistant, (1,2)->user");
}

// -----------------------------------------------------------------------------
// Test 5: analyzeChatHeading analyzes multi-turn context and produces smart headings
// -----------------------------------------------------------------------------
{
  const emptyTitle = analyzeChatHeading([]);
  assert.strictEqual(emptyTitle, "New chat");

  const now = new Date("2026-12-16T10:00:00Z");
  const singleTurnTitle = analyzeChatHeading([
    { id: "1", role: "user", text: "How does ULTRON encrypt personal contact notes?", at: now },
  ]);
  assert.ok(/encrypt/i.test(singleTurnTitle) && /contact/i.test(singleTurnTitle), `Got: ${singleTurnTitle}`);

  const multiTurnTitle = analyzeChatHeading([
    { id: "1", role: "user", text: "What shortcut opens ULTRON Spotlight according to my handbook?", at: now },
    { id: "2", role: "assistant", text: "## Spotlight Shortcut Guide\nPress Ctrl+Space anywhere.", at: now },
    { id: "3", role: "user", text: "Tell me more about Spotlight and Privacy Shield.", at: now },
  ]);
  assert.strictEqual(multiTurnTitle, "Spotlight Shortcut Guide");

  const errorIgnoredTitle = analyzeChatHeading([
    { id: "1", role: "user", text: "Explain Python asyncio event loop", at: now },
    { id: "2", role: "assistant", text: "I could not complete that request. Please try again.", error: true, at: now },
  ]);
  assert.ok(/python/i.test(errorIgnoredTitle) && /asyncio/i.test(errorIgnoredTitle), `Got: ${errorIgnoredTitle}`);

  const mojibakeTitle = analyzeChatHeading([
    { id: "1", role: "user", text: "System Âš Morning Health check", at: now },
  ]);
  assert.ok(!/Âš|âš¡/.test(mojibakeTitle), `Mojibake leaked into heading: ${mojibakeTitle}`);

  console.log("PASS: analyzeChatHeading derives clean topic headings across full conversations");
}

console.log("All chatOrder unit tests passed successfully!\n");
