/**
 * Pure state machine transitions, protocol handlers, and friendly error mappings
 * for Remote Viewing (Target & Controller).
 */

export interface ViewerState {
  active: boolean;
  viewerName: string;
  viewerDeviceId: string;
  blocked: boolean;
  blockedReason: string;
}

export const INITIAL_VIEWER_STATE: ViewerState = {
  active: false,
  viewerName: "",
  viewerDeviceId: "",
  blocked: false,
  blockedReason: "",
};

export type RemoteViewEvent =
  | { type: "remote.viewer.active"; active?: boolean; controller_name?: string; controller_id?: string }
  | { type: "remote.view.stopped"; reason?: string; message?: string }
  | { type: "remote.view.blocked"; reason?: string; message?: string }
  | { type: "remote.view.resumed" };

/**
 * Pure reducer for target-side remote screen viewing state transitions.
 */
export function reduceViewerState(current: ViewerState, event: RemoteViewEvent): ViewerState {
  switch (event.type) {
    case "remote.viewer.active": {
      const active = Boolean(event.active);
      return {
        ...current,
        active,
        viewerName: active ? (event.controller_name || "Remote Controller") : "",
        viewerDeviceId: active ? (event.controller_id || "") : "",
        blocked: false,
        blockedReason: "",
      };
    }
    case "remote.view.stopped":
      return { ...INITIAL_VIEWER_STATE };
    case "remote.view.blocked":
      return {
        ...current,
        blocked: true,
        blockedReason: event.reason || "Sensitive window detected",
      };
    case "remote.view.resumed":
      return {
        ...current,
        blocked: false,
        blockedReason: "",
      };
    default:
      return current;
  }
}

export interface RemoteTaskMessage {
  type: "nexus.task";
  query: string;
  parameters?: Record<string, unknown>;
  from_controller_id?: string;
  from_controller_name?: string;
  controller_connection_id?: string;
  is_remote?: boolean;
}

export interface RemoteTaskDispatched {
  [key: string]: unknown;
  type: "nexus.task";
  query: string;
  parameters: Record<string, unknown>;
  controller_connection_id?: string;
  is_remote: true;
}

/**
 * Pure handler for target-side remote task intake.
 * Returns the outgoing dispatch payload and calls onNotice with the human-readable notice.
 */
export function handleRemoteTaskIntake(
  msg: RemoteTaskMessage,
  onNotice?: (notice: string) => void,
): RemoteTaskDispatched | null {
  if (!msg.is_remote) return null;
  const controllerName = msg.from_controller_name || msg.from_controller_id || "Remote Controller";
  if (onNotice) {
    onNotice(`Remote task from ${controllerName}: ${msg.query}`);
  }
  return {
    type: "nexus.task",
    query: msg.query,
    parameters: msg.parameters ?? {},
    controller_connection_id: msg.controller_connection_id,
    is_remote: true,
  };
}

/**
 * Determines whether the WebSocket should reconnect on connection close.
 * Reconnects on network errors; stops reconnecting on policy violations (code 1008)
 * or device revocation.
 */
export function shouldReconnectOnClose(closeCode: number, reason: string): boolean {
  if (closeCode === 1008) return false;
  if (/revoked|revocation|DEVICE_REVOKED|unauthorized|DEVICE_INACTIVE/i.test(reason)) return false;
  return true;
}

/**
 * Builds the initial device authentication payload sent right after WebSocket open.
 */
export function createDeviceAuthPayload(deviceId: string, deviceSecret: string) {
  return {
    type: "nexus.device.auth",
    device_id: deviceId,
    device_secret: deviceSecret,
  };
}

export interface NexusWsParamsOptions {
  accessToken: string;
  clientId: string;
  platform: string;
  deviceId?: string | null;
  hasSecret?: boolean;
}

/**
 * Pure function to construct WebSocket query parameters for /ws/nexus.
 * Enforces that secret is NEVER included in URL parameters.
 */
export function buildNexusWsParams(options: NexusWsParamsOptions): string {
  const params = new URLSearchParams({
    access_token: options.accessToken,
    client_id: options.clientId,
    platform: options.platform,
  });
  if (options.deviceId && options.hasSecret) {
    params.set("device_id", options.deviceId);
  }
  return params.toString();
}

export interface OnOpenOptions {
  deviceId?: string | null;
  deviceSecret?: string | null;
}

/**
 * Pure function returning the list of JSON payloads to send immediately on WebSocket open.
 */
export function onOpenMessages(options: OnOpenOptions): Array<Record<string, unknown>> {
  const msgs: Array<Record<string, unknown>> = [];
  if (options.deviceId && options.deviceSecret) {
    msgs.push(createDeviceAuthPayload(options.deviceId, options.deviceSecret));
  }
  msgs.push({ type: "nexus.heartbeat" });
  return msgs;
}

export interface RouteConfirmationDecision {
  showApprovalModal: boolean;
  statusOnlyNotice: boolean;
  message: string;
}

/**
 * Pure function deciding which device window displays the high-risk approval modal.
 * Target device displays interactive confirmation modal; controller receives status-only notice.
 */
export function routeConfirmation(
  role: "target" | "controller" | string,
  isRemote = false,
): RouteConfirmationDecision {
  if (role === "controller") {
    return {
      showApprovalModal: false,
      statusOnlyNotice: true,
      message: "Waiting for approval on the laptop",
    };
  }
  return {
    showApprovalModal: true,
    statusOnlyNotice: false,
    message: isRemote ? "Remote task requires your approval" : "Action requires your approval",
  };
}

export const REMOTE_SCREEN_MAX_FRAME_BYTES = 2 * 1024 * 1024; // 2 MB

export interface BusyStreamGateInput {
  prevFingerprint: string;
  nextFingerprint: string;
  prevByteLength: number;
  nextByteLength: number;
  elapsedMs: number;
  heartbeatMs?: number;
  minorChangeRatio?: number;
}

/**
 * Suppress identical frames and tiny localized busy-region fluctuations
 * (e.g. clocks, small spinners, ad tickers) until heartbeat interval elapses.
 */
export function shouldSuppressBusyStreamFrame(input: BusyStreamGateInput): boolean {
  const heartbeat = input.heartbeatMs ?? 1500;
  if (input.elapsedMs >= heartbeat) return false;
  if (!input.prevFingerprint) return false;
  if (input.prevFingerprint === input.nextFingerprint) return true;

  const prevCtx = input.prevFingerprint.split("|").slice(1).join("|");
  const nextCtx = input.nextFingerprint.split("|").slice(1).join("|");
  if (!prevCtx || prevCtx !== nextCtx) return false;

  const ratio = Math.abs(input.nextByteLength - input.prevByteLength) / Math.max(1, input.prevByteLength);
  return ratio < (input.minorChangeRatio ?? 0.012);
}

/**
 * Calculates effective target streaming FPS, capped by server maximum.
 */
export function calculateTargetFps(requestedFps = 5, serverCapFps = 15): number {
  return Math.max(1, Math.min(requestedFps, serverCapFps));
}

/**
 * Calculates raw byte size of a base64 string.
 */
export function getBase64ByteLength(base64Str: string): number {
  if (!base64Str) return 0;
  const commaIdx = base64Str.indexOf(",");
  const clean = commaIdx !== -1 ? base64Str.slice(commaIdx + 1) : base64Str;
  const padding = clean.endsWith("==") ? 2 : clean.endsWith("=") ? 1 : 0;
  return Math.max(0, Math.floor((clean.length * 3) / 4) - padding);
}

/**
 * Validates and ensures base64 frame is strictly under the byte limit (2MB).
 * Returns the base64 string if within limit, or empty string if exceeding limit.
 */
export function ensureFrameUnderLimit(
  base64Data: string,
  maxBytes: number = REMOTE_SCREEN_MAX_FRAME_BYTES,
): string {
  if (!base64Data) return "";
  const size = getBase64ByteLength(base64Data);
  if (size > maxBytes) {
    return "";
  }
  return base64Data;
}

// ============================================================
// CONTROLLER STATE MACHINE & ERROR MAPPING
// ============================================================

export type ControllerViewStatus = "stopped" | "waiting" | "viewing" | "blocked" | "resumed";
export type ControllerLinkStatus = "idle" | "connecting" | "connected" | "revoked" | "error";

export interface ControllerState {
  linkStatus: ControllerLinkStatus;
  viewStatus: ControllerViewStatus;
  blockedReason: string;
  taskStatus: string;
  taskMessage: string;
  waitingConfirmation: boolean;
  friendlyError: string;
  revokedMessage: string;
}

export const INITIAL_CONTROLLER_STATE: ControllerState = {
  linkStatus: "idle",
  viewStatus: "stopped",
  blockedReason: "",
  taskStatus: "idle",
  taskMessage: "",
  waitingConfirmation: false,
  friendlyError: "",
  revokedMessage: "",
};

/**
 * Converts backend PERMISSION_DENIED details or error codes into friendly user messages.
 * Maps primarily on canonical machine-readable `reason`, falling back to message text.
 */
export function mapPermissionDeniedError(
  reasonOrMessage?: string,
  fallbackMessage?: string,
): string {
  const code = (reasonOrMessage || "").toLowerCase();
  switch (code) {
    case "control_off":
      return "Target device has remote control disabled";
    case "files_off":
      return "Target device has file operations disabled";
    case "view_screen_off":
      return "Target device has screen viewing disabled";
    case "not_paired":
      return "Not paired with target device";
    case "target_offline":
      return "Target device is currently offline";
    case "not_controller":
      return "Only authenticated controller devices may dispatch remote tasks";
    case "target_only_confirm":
      return "High-risk task confirmation must come only from the target device";
  }

  const candidate = (fallbackMessage || reasonOrMessage || "").toLowerCase();
  if (candidate.includes("not paired") || candidate.includes("not_paired")) {
    return "Not paired with target device";
  }
  if (candidate.includes("offline") || candidate.includes("target_offline")) {
    return "Target device is currently offline";
  }
  if (/\bcontrol\b|control=false/.test(candidate)) {
    return "Target device has remote control disabled";
  }
  if (/\bfiles?\b|files=false/.test(candidate)) {
    return "Target device has file operations disabled";
  }
  if (/\bview_screen\b|view_screen=false/.test(candidate)) {
    return "Target device has screen viewing disabled";
  }
  if (candidate.includes("controller")) {
    return "Only authenticated controller devices may dispatch remote tasks";
  }
  if (candidate.includes("target")) {
    return "High-risk task confirmation must come only from the target device";
  }
  return fallbackMessage || reasonOrMessage || "Action not permitted by target device permissions";
}

export type ControllerMessage =
  | { type: "remote.view.started" }
  | { type: "remote.view.stopped"; reason?: string; message?: string }
  | { type: "remote.view.blocked"; reason?: string }
  | { type: "remote.view.resumed" }
  | { type: "nexus.command.status"; status: string; detail?: string }
  | { type: "nexus.task.completed"; summary?: string }
  | { type: "nexus.task.failed"; error?: string }
  | { type: "nexus.error"; error_code?: string; message?: string; reason?: string };

/**
 * Pure state reducer for Controller WebSocket messages.
 */
export function reduceControllerState(
  state: ControllerState,
  msg: ControllerMessage,
): ControllerState {
  switch (msg.type) {
    case "remote.view.started":
      return {
        ...state,
        viewStatus: "viewing",
        blockedReason: "",
        friendlyError: "",
      };
    case "remote.view.stopped":
      return {
        ...state,
        viewStatus: "stopped",
        blockedReason: "",
      };
    case "remote.view.blocked":
      return {
        ...state,
        viewStatus: "blocked",
        blockedReason: msg.reason || "Sensitive window detected",
      };
    case "remote.view.resumed":
      return {
        ...state,
        viewStatus: "resumed",
        blockedReason: "",
      };
    case "nexus.command.status":
      if (msg.status === "waiting_confirmation") {
        return {
          ...state,
          waitingConfirmation: true,
          taskStatus: "waiting_confirmation",
          taskMessage: "Waiting for approval on the laptop",
        };
      }
      return {
        ...state,
        taskStatus: msg.status,
        taskMessage: msg.detail || msg.status,
      };
    case "nexus.task.completed":
      return {
        ...state,
        waitingConfirmation: false,
        taskStatus: "completed",
        taskMessage: msg.summary || "Task finished successfully",
      };
    case "nexus.task.failed":
      return {
        ...state,
        waitingConfirmation: false,
        taskStatus: "failed",
        taskMessage: msg.error || "Task failed",
      };
    case "nexus.error": {
      if (msg.error_code === "PERMISSION_DENIED" || msg.reason) {
        const friendly = mapPermissionDeniedError(msg.reason, msg.message || "");
        return {
          ...state,
          friendlyError: friendly,
          taskStatus: "rejected",
          taskMessage: friendly,
        };
      }
      if (msg.error_code === "DEVICE_REVOKED" || msg.error_code === "DEVICE_INACTIVE") {
        return {
          ...state,
          linkStatus: "revoked",
          viewStatus: "stopped",
          revokedMessage: "Device access revoked by owner",
        };
      }
      return {
        ...state,
        friendlyError: msg.message || "An unexpected error occurred",
      };
    }
    default:
      return state;
  }
}
