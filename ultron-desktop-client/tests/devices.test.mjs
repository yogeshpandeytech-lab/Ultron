import assert from "node:assert";
import fs from "node:fs";

// Set up minimal mock browser environment for Node execution
const inMemoryStore = new Map();
let localStorageAccessed = false;

globalThis.localStorage = {
  getItem: () => { localStorageAccessed = true; return null; },
  setItem: () => { localStorageAccessed = true; },
  removeItem: () => { localStorageAccessed = true; },
};

globalThis.indexedDB = {
  open: () => {
    const req = {
      result: {
        objectStoreNames: { contains: () => true },
        createObjectStore: () => {},
        transaction: () => {
          // A real transaction reports completion after its requests; getLocalDeviceId waits for that.
          const tx = {};
          setTimeout(() => tx.oncomplete?.(), 5);
          tx.objectStore = () => ({
            get: (key) => {
              const r = { result: inMemoryStore.get(key) ?? null };
              setTimeout(() => r.onsuccess?.(), 0);
              return r;
            },
            put: (val, key) => {
              inMemoryStore.set(key, val);
              const r = {};
              setTimeout(() => r.onsuccess?.(), 0);
              return r;
            },
            delete: (key) => {
              inMemoryStore.delete(key);
              const r = {};
              setTimeout(() => r.onsuccess?.(), 0);
              return r;
            },
          });
          return tx;
        },
      },
    };
    setTimeout(() => req.onsuccess?.(), 0);
    return req;
  },
};

// Import REAL code implementations
import {
  DEFAULT_DEVICE_PERMISSIONS,
  createDefaultPermissions,
} from "../src/lib/devicePermissions.ts";

import {
  getDeviceSecret,
  setDeviceSecret,
  deleteDeviceSecret,
  getLocalDeviceId,
} from "../src/lib/deviceStorage.ts";

import {
  reduceViewerState,
  handleRemoteTaskIntake,
  shouldReconnectOnClose,
  createDeviceAuthPayload,
  buildNexusWsParams,
  onOpenMessages,
  routeConfirmation,
  calculateTargetFps,
  ensureFrameUnderLimit,
  getBase64ByteLength,
  reduceControllerState,
  mapPermissionDeniedError,
  INITIAL_VIEWER_STATE,
  INITIAL_CONTROLLER_STATE,
} from "../src/lib/remoteViewing.ts";

console.log("Running devices and remote viewing unit tests in tests/devices.test.mjs...");

// -----------------------------------------------------------------------------
// Test 1: Device Permissions Contract and Schema
// -----------------------------------------------------------------------------
{
  const defaultPermissions = createDefaultPermissions();
  assert.strictEqual(defaultPermissions.view_screen, false);
  assert.strictEqual(defaultPermissions.control, false);
  assert.strictEqual(defaultPermissions.files, false);
  assert.deepStrictEqual(defaultPermissions, DEFAULT_DEVICE_PERMISSIONS);

  const updatedPermissions = { ...defaultPermissions, control: true };
  assert.strictEqual(updatedPermissions.control, true);
  assert.strictEqual(updatedPermissions.view_screen, false);
  assert.strictEqual(updatedPermissions.files, false);
  console.log("PASS: Default permissions are all false, and granular updates preserve invariants");
}

// -----------------------------------------------------------------------------
// Test 2: REAL deviceStorage with Zero LocalStorage Access
// -----------------------------------------------------------------------------
{
  const testDevId = "test-device-uuid-1234";
  const testSecret = "mock_device_secret_placeholder_for_unit_tests";

  // Execute REAL setDeviceSecret
  await setDeviceSecret(testDevId, testSecret);

  // Execute REAL getDeviceSecret
  const retrieved = await getDeviceSecret(testDevId);
  assert.strictEqual(retrieved, testSecret, "Retrieved secret must match stored value");
  assert.strictEqual(localStorageAccessed, false, "localStorage must NEVER be accessed for device secrets");

  // Execute REAL deleteDeviceSecret
  await deleteDeviceSecret(testDevId);
  const afterDelete = await getDeviceSecret(testDevId);
  assert.strictEqual(afterDelete, null, "Deleted secret must return null");

  // Execute REAL getLocalDeviceId
  const localId = await getLocalDeviceId();
  assert.ok(localId.startsWith("ultron-web-"), "Generated local device ID must have platform prefix");
  console.log("PASS: Real deviceStorage stores secret safely and enforces zero localStorage access");
}

// -----------------------------------------------------------------------------
// Test 3: REAL Remote Viewer State Transitions (Target Side)
// -----------------------------------------------------------------------------
{
  let state = INITIAL_VIEWER_STATE;
  assert.strictEqual(state.active, false);

  // Action 1: remote.viewer.active { active: true }
  state = reduceViewerState(state, {
    type: "remote.viewer.active",
    active: true,
    controller_name: "MacBook Pro",
    controller_id: "mac-001",
  });
  assert.strictEqual(state.active, true);
  assert.strictEqual(state.viewerName, "MacBook Pro");
  assert.strictEqual(state.viewerDeviceId, "mac-001");
  assert.strictEqual(state.blocked, false);

  // Action 2: remote.view.blocked { reason: "Protected Application" }
  state = reduceViewerState(state, {
    type: "remote.view.blocked",
    reason: "Protected Application",
  });
  assert.strictEqual(state.active, true);
  assert.strictEqual(state.blocked, true);
  assert.strictEqual(state.blockedReason, "Protected Application");

  // Action 3: remote.view.resumed
  state = reduceViewerState(state, { type: "remote.view.resumed" });
  assert.strictEqual(state.active, true);
  assert.strictEqual(state.blocked, false);
  assert.strictEqual(state.blockedReason, "");

  // Action 4: remote.view.stopped
  state = reduceViewerState(state, { type: "remote.view.stopped" });
  assert.strictEqual(state.active, false);
  assert.strictEqual(state.viewerName, "");
  assert.strictEqual(state.blocked, false);
  console.log("PASS: Real reduceViewerState transitions correctly through active -> blocked -> resumed -> stopped");
}

// -----------------------------------------------------------------------------
// Test 4: REAL Remote Task Intake on Target
// -----------------------------------------------------------------------------
{
  let toastNotice = "";
  const incomingMsg = {
    type: "nexus.task",
    query: "open chrome and search weather",
    parameters: { timeout: 30 },
    from_controller_id: "ctrl-phone-99",
    from_controller_name: "Mobile Controller",
    controller_connection_id: "conn-ws-777",
    is_remote: true,
  };

  const dispatched = handleRemoteTaskIntake(incomingMsg, (notice) => {
    toastNotice = notice;
  });

  assert.ok(dispatched, "Dispatched task must not be null");
  assert.strictEqual(toastNotice, "Remote task from Mobile Controller: open chrome and search weather");
  assert.strictEqual(dispatched.type, "nexus.task");
  assert.strictEqual(dispatched.query, "open chrome and search weather");
  assert.strictEqual(dispatched.is_remote, true);
  assert.strictEqual(dispatched.controller_connection_id, "conn-ws-777");
  assert.strictEqual(dispatched.parameters.timeout, 30);
  console.log("PASS: Real handleRemoteTaskIntake produces toast notice and preserves controller attribution");
}

// -----------------------------------------------------------------------------
// Test 5: Fake Socket Device Handshake, Remote Task Intake & Reconnect Policy
// -----------------------------------------------------------------------------
{
  const sentMessages = [];
  const fakeSocket = {
    sent: sentMessages,
    send: (payloadStr) => sentMessages.push(JSON.parse(payloadStr)),
    closeCode: null,
    closeReason: null,
  };

  const devId = "jarvis-target-pc-99";
  const devSecret = "dummy_sample_device_secret_placeholder";

  // 1. Verify URL parameters: device_id in URL, NEVER the secret via REAL buildNexusWsParams
  const queryString = buildNexusWsParams({
    accessToken: "mock-jwt-token",
    clientId: "client-abc",
    platform: "desktop",
    deviceId: devId,
    hasSecret: Boolean(devSecret),
  });
  const searchParams = new URLSearchParams(queryString);
  assert.strictEqual(searchParams.get("device_id"), devId);
  assert.strictEqual(searchParams.has("device_secret"), false, "Secret must NEVER appear in URL parameters");

  // 2. Client onopen sends real handshake sequence via REAL onOpenMessages
  const openMessages = onOpenMessages({ deviceId: devId, deviceSecret: devSecret });
  for (const m of openMessages) {
    fakeSocket.send(JSON.stringify(m));
  }

  assert.strictEqual(sentMessages[0].type, "nexus.device.auth");
  assert.strictEqual(sentMessages[0].device_id, devId);
  assert.strictEqual(sentMessages[0].device_secret, devSecret);
  assert.strictEqual(sentMessages[1].type, "nexus.heartbeat");

  // 3. Incoming remote task intake simulation
  let toastReceived = "";

  const serverTaskMsg = {
    type: "nexus.task",
    query: "delete temp directory",
    parameters: {},
    from_controller_id: "ctrl-phone-99",
    from_controller_name: "Phone Controller",
    controller_connection_id: "ws-controller-conn-42",
    is_remote: true,
  };

  const targetRelay = handleRemoteTaskIntake(serverTaskMsg, (msg) => {
    toastReceived = msg;
  });

  // When high risk step executes, confirmation routing is verified via routeConfirmation pure function
  const targetDecision = routeConfirmation("target", true);
  assert.strictEqual(targetDecision.showApprovalModal, true, "Target device must show interactive approval modal");
  assert.strictEqual(targetDecision.statusOnlyNotice, false);

  const controllerDecision = routeConfirmation("controller", true);
  assert.strictEqual(controllerDecision.showApprovalModal, false, "Controller device must NEVER show approval modal");
  assert.strictEqual(controllerDecision.statusOnlyNotice, true);
  assert.strictEqual(controllerDecision.message, "Waiting for approval on the laptop");

  assert.strictEqual(toastReceived, "Remote task from Phone Controller: delete temp directory");
  assert.strictEqual(targetRelay.controller_connection_id, "ws-controller-conn-42");

  // 4. Close code and revocation policy
  assert.strictEqual(shouldReconnectOnClose(1008, "Policy violation"), false);
  assert.strictEqual(shouldReconnectOnClose(1000, "DEVICE_REVOKED"), false);
  assert.strictEqual(shouldReconnectOnClose(1001, "revoked by admin"), false);
  assert.strictEqual(shouldReconnectOnClose(1006, "Network drop"), true);
  console.log("PASS: Fake socket handshake, remote task intake, and reconnect policies verified");
}

// -----------------------------------------------------------------------------
// Test 6: Controller State Machine & Friendly Error Mapping (Using Real Server Fixture)
// -----------------------------------------------------------------------------
{
  let ctrlState = INITIAL_CONTROLLER_STATE;
  assert.strictEqual(ctrlState.viewStatus, "stopped");

  // remote.view.started
  ctrlState = reduceControllerState(ctrlState, { type: "remote.view.started" });
  assert.strictEqual(ctrlState.viewStatus, "viewing");

  // remote.view.blocked
  ctrlState = reduceControllerState(ctrlState, {
    type: "remote.view.blocked",
    reason: "Sensitive banking window active",
  });
  assert.strictEqual(ctrlState.viewStatus, "blocked");
  assert.strictEqual(ctrlState.blockedReason, "Sensitive banking window active");

  // remote.view.resumed
  ctrlState = reduceControllerState(ctrlState, { type: "remote.view.resumed" });
  assert.strictEqual(ctrlState.viewStatus, "resumed");

  // High-risk confirmation: status waiting_confirmation
  ctrlState = reduceControllerState(ctrlState, {
    type: "nexus.command.status",
    status: "waiting_confirmation",
    detail: "Action requires confirmation",
  });
  assert.strictEqual(ctrlState.waitingConfirmation, true);
  assert.strictEqual(ctrlState.taskMessage, "Waiting for approval on the laptop");

  // Load real server error messages from server_errors.json fixture
  const fixturePath = new URL("./fixtures/server_errors.json", import.meta.url);
  const serverErrors = JSON.parse(fs.readFileSync(fixturePath, "utf-8"));

  assert.strictEqual(
    mapPermissionDeniedError(serverErrors.control_off.reason, serverErrors.control_off.message),
    "Target device has remote control disabled",
  );
  assert.strictEqual(
    mapPermissionDeniedError(serverErrors.files_off.reason, serverErrors.files_off.message),
    "Target device has file operations disabled",
  );
  assert.strictEqual(
    mapPermissionDeniedError(serverErrors.view_screen_off.reason, serverErrors.view_screen_off.message),
    "Target device has screen viewing disabled",
  );
  assert.strictEqual(
    mapPermissionDeniedError(serverErrors.not_paired.reason, serverErrors.not_paired.message),
    "Not paired with target device",
  );
  assert.strictEqual(
    mapPermissionDeniedError(serverErrors.target_offline.reason, serverErrors.target_offline.message),
    "Target device is currently offline",
  );
  assert.strictEqual(
    mapPermissionDeniedError(serverErrors.not_controller.reason, serverErrors.not_controller.message),
    "Only authenticated controller devices may dispatch remote tasks",
  );
  assert.strictEqual(
    mapPermissionDeniedError(serverErrors.target_only_confirm.reason, serverErrors.target_only_confirm.message),
    "High-risk task confirmation must come only from the target device",
  );

  // Friendly error mapping for PERMISSION_DENIED via reduceControllerState
  ctrlState = reduceControllerState(ctrlState, {
    type: "nexus.error",
    error_code: "PERMISSION_DENIED",
    reason: "control_off",
    message: serverErrors.control_off.message,
  });
  assert.strictEqual(ctrlState.friendlyError, "Target device has remote control disabled");

  // Revocation handling (DEVICE_REVOKED)
  ctrlState = reduceControllerState(ctrlState, {
    type: "nexus.error",
    error_code: "DEVICE_REVOKED",
  });
  assert.strictEqual(ctrlState.linkStatus, "revoked");
  assert.strictEqual(ctrlState.revokedMessage, "Device access revoked by owner");
  console.log("PASS: Controller state transitions, real server error fixture mappings, and revocation verified");
}

// -----------------------------------------------------------------------------
// Test 7: Pure Target Screen Streaming Loop Decisions
// -----------------------------------------------------------------------------
{
  // FPS calculation capped at server maximum (15 FPS)
  assert.strictEqual(calculateTargetFps(5, 15), 5);
  assert.strictEqual(calculateTargetFps(30, 15), 15);
  assert.strictEqual(calculateTargetFps(0, 15), 1);

  // Frame byte size calculation and enforcement
  const sampleData = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==";
  const byteLen = getBase64ByteLength(sampleData);
  assert.ok(byteLen > 0, "Base64 byte length should be greater than 0");
  assert.strictEqual(ensureFrameUnderLimit(sampleData), sampleData);
  assert.strictEqual(ensureFrameUnderLimit("", 100), "");

  // Oversized frame (> 2MB limit) is discarded to protect connection
  const oversizedData = "A".repeat(3 * 1024 * 1024);
  assert.strictEqual(ensureFrameUnderLimit(oversizedData, 2 * 1024 * 1024), "");
  console.log("PASS: Pure streaming loop decisions (FPS cap, byte length calculation, 2MB size limit) verified");
}

console.log("All tests in tests/devices.test.mjs passed successfully!");
