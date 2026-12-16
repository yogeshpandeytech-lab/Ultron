import { api } from "./client";
export * from "../lib/devicePermissions.ts";
import type { DevicePermissions } from "../lib/devicePermissions.ts";

export interface DeviceItem {
  id: number;
  user_id: number;
  device_id: string;
  device_name: string;
  platform: string;
  role: "controller" | "target";
  paired_connection_id?: number | null;
  permissions: DevicePermissions;
  status: "active" | "pending" | "revoked" | string;
  online: boolean;
  consent_granted_at?: string | null;
  expires_at?: string | null;
  last_seen_at?: string | null;
  created_at: string;
  revoked_at?: string | null;
  device_secret?: string;
}

export interface DeviceActivityLog {
  id: number;
  connection_id?: number | null;
  user_id: number;
  action: string;
  risk: "low" | "medium" | "high" | string;
  detail: string;
  created_at: string;
}

export interface RegisterDevicePayload {
  device_id: string;
  device_name: string;
  platform: string;
  role: "controller" | "target";
  permissions?: DevicePermissions;
}

export interface StartPairingResponse {
  device_id: string;
  code: string;
  expires_in_seconds: number;
  expires_at: string;
}

export interface ConfirmPairingResponse {
  status: string;
  message: string;
  target_device_id: string;
  controller_device_id: string;
  expires_at?: string;
}

export interface ApprovePairingResponse {
  status: string;
  message: string;
  target_device: DeviceItem;
  controller_device: DeviceItem;
}

/**
 * Lists all registered devices for the current operator.
 */
export async function listDevices(): Promise<DeviceItem[]> {
  const res = await api.get<DeviceItem[]>("/devices");
  return res.data;
}

/**
 * Registers a hardware device or rotates its secret if already registered.
 */
export async function registerDevice(
  payload: RegisterDevicePayload,
  deviceSecret?: string,
): Promise<DeviceItem & { device_secret?: string }> {
  const headers: Record<string, string> = {};
  if (deviceSecret) {
    headers["X-Device-Secret"] = deviceSecret;
  }
  const res = await api.post<DeviceItem & { device_secret?: string }>("/devices/register", payload, { headers });
  return res.data;
}

/**
 * Generates an 8-digit HMAC pairing code with 5-minute expiry (Target only).
 */
export async function startPairing(deviceId: string, targetSecret: string): Promise<StartPairingResponse> {
  const res = await api.post<StartPairingResponse>(
    "/devices/pair/start",
    { device_id: deviceId },
    { headers: { "X-Device-Secret": targetSecret } },
  );
  return res.data;
}

/**
 * Submits the single-use 8-digit pairing code (Controller only).
 */
export async function confirmPairing(
  controllerDeviceId: string,
  code: string,
): Promise<ConfirmPairingResponse> {
  const res = await api.post<ConfirmPairingResponse>("/devices/pair/confirm", {
    controller_device_id: controllerDeviceId,
    code: code.trim(),
  });
  return res.data;
}

/**
 * Approves a pending pairing request (Target only).
 */
export async function approvePairing(
  controllerDeviceId: string,
  targetDeviceId: string,
  targetSecret: string,
): Promise<ApprovePairingResponse> {
  const res = await api.post<ApprovePairingResponse>(
    "/devices/pair/approve",
    { controller_device_id: controllerDeviceId, target_device_id: targetDeviceId },
    { headers: { "X-Device-Secret": targetSecret } },
  );
  return res.data;
}

/**
 * Updates granular permission scopes for a target device link.
 * Only the owner of the target device may change permissions.
 */
export async function updatePermissions(
  deviceId: number,
  permissions: DevicePermissions,
  targetSecret: string,
): Promise<DeviceItem> {
  const res = await api.patch<DeviceItem>(
    `/devices/${deviceId}/permissions`,
    { permissions },
    { headers: { "X-Device-Secret": targetSecret } },
  );
  return res.data;
}

/**
 * Revokes a device connection and tears down active pairing associations.
 */
export async function revokeDevice(
  id: number,
): Promise<{ status: string; id: number; device_name: string }> {
  const res = await api.delete<{ status: string; id: number; device_name: string }>(`/devices/${id}`);
  return res.data;
}

/**
 * Retrieves device security audit logs for the current operator.
 */
export async function listActivityLogs(limit: number = 50): Promise<DeviceActivityLog[]> {
  const res = await api.get<DeviceActivityLog[]>(`/devices/activity`, {
    params: { limit },
  });
  return res.data;
}
