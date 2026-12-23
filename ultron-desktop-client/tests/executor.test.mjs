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

// Test 4: actions that run through the shell are built from data, never from raw text
{
  const { buildFileCommand, buildVolumeCommand, parseKeyPress } = await import("../src/desktop/executor.ts");

  const note = "del everything, shutdown 'now' दूध";
  const b64 = Buffer.from(note, "utf8").toString("base64");
  const append = buildFileCommand("file.write", { path: "Desktop/a.txt", content: note, append: true });
  assert.ok(append.includes(b64) && append.includes("ReadAllText"), "append must keep the existing text");
  assert.ok(!append.includes("del everything"), "note text must not reach the shell filter");
  assert.ok(!buildFileCommand("file.write", { path: "Desktop/a.txt", content: note }).includes("ReadAllText"));
  console.log("PASS: file.write honours append and encodes its text");

  const { homePathPrelude } = await import("../src/desktop/executor.ts");
  const deskB64 = Buffer.from("Desktop\\oj_test.txt", "utf8").toString("base64");
  for (const home of ["C:\\Users\\%USERNAME%\\", "C:\\Users\\yogesh\\", "%USERPROFILE%\\", "$env:USERPROFILE\\", "~\\"]) {
    assert.ok(homePathPrelude(home + "Desktop\\oj_test.txt").includes(deskB64), `home form ${home} must resolve`);
  }
  console.log("PASS: home folder variables resolve inside the user folder");

  assert.match(buildVolumeCommand({ level: 50 }), /Level=50;/);
  assert.match(buildVolumeCommand({ action: "mute" }), /Mute=\$true/);
  assert.throws(() => buildVolumeCommand({ action: "set" }), /level is missing/);
  console.log("PASS: system.volume sets an exact level and never guesses");

  assert.deepStrictEqual(parseKeyPress({ key: "Ctrl+Shift+T" }), { key: "t", modifiers: ["ctrl", "shift"] });
  assert.deepStrictEqual(parseKeyPress({ key: "=", modifiers: ["ctrl"] }), { key: "=", modifiers: ["ctrl"] });
  assert.deepStrictEqual(parseKeyPress({ key: "Ctrl++" }), { key: "=", modifiers: ["ctrl"] });
  assert.throws(() => parseKeyPress({ key: "banana" }), /Unknown key/);
  console.log("PASS: key combinations are parsed and unknown keys are rejected");
}

console.log("All executor unit tests passed successfully!");

