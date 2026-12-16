import assert from "node:assert";

// Set up mock window environment for Node execution
const mockInvokes = [];
globalThis.window = {
  __TAURI_INTERNALS__: {
    invoke: async (cmd, args) => {
      mockInvokes.push({ cmd, args });
      if (cmd === "execute_desktop_action") {
        // Simulate in-flight command execution taking 80ms
        await new Promise((r) => setTimeout(r, 80));
        return { status: "success", action: args?.action };
      }
      if (cmd === "release_inputs") {
        return "Inputs released";
      }
      return null;
    },
  },
  setTimeout: setTimeout,
  clearTimeout: clearTimeout,
};

// Import executor module
const { executeCommand, abortExecution, resetExecutionAbort, releaseInputs } = await import("../src/desktop/executor.ts");

console.log("Running executor unit tests in tests/executor.test.mjs...");

// Test 1: In-flight command is aborted and rejected when abortExecution() is called
{
  resetExecutionAbort();
  mockInvokes.length = 0;

  const runningPromise = executeCommand("input.mouse_click", { x: 500, y: 500 }, false);

  // Trigger abort while the command is in flight (after 20ms)
  await new Promise((r) => setTimeout(r, 20));
  await abortExecution("Emergency stop triggered");

  const res = await runningPromise;
  assert.strictEqual(res.success, false, "Running command must fail on abort");
  assert.match(res.error, /Emergency stop/i, "Error message must indicate emergency stop");

  // Verify release_inputs was invoked on Tauri
  const released = mockInvokes.some((i) => i.cmd === "release_inputs");
  assert.strictEqual(released, true, "release_inputs must be invoked on abort");
  console.log("PASS: In-flight command rejected and release_inputs invoked on abort");
}

// Test 2: Commands dispatched after abort are immediately dropped without executing
{
  mockInvokes.length = 0;
  const queuedRes = await executeCommand("input.type_text", { text: "hello" }, false);

  assert.strictEqual(queuedRes.success, false, "Command dispatched after abort must be rejected");
  assert.match(queuedRes.error, /Emergency stop/i, "Error message must indicate abort is active");

  // Verify execute_desktop_action was NOT invoked
  const executed = mockInvokes.some((i) => i.cmd === "execute_desktop_action");
  assert.strictEqual(executed, false, "Dropped command must not invoke desktop action");
  console.log("PASS: Commands dispatched after abort are immediately dropped");
}

// Test 3: resetExecutionAbort restores normal command execution
{
  resetExecutionAbort();
  mockInvokes.length = 0;

  const normalRes = await executeCommand("input.mouse_click", { x: 100, y: 100 }, false);
  assert.strictEqual(normalRes.success, true, "Commands execute normally after reset");
  assert.strictEqual(mockInvokes.some((i) => i.cmd === "execute_desktop_action"), true);
  console.log("PASS: resetExecutionAbort restores normal command execution");
}

console.log("All executor unit tests passed successfully!");

