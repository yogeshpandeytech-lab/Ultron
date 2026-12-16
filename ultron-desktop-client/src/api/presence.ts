import { api, unwrap } from "./client";
import {
  normalizePresenceEnrollResult,
  normalizePresenceStatus,
  normalizePresenceVerifyResult,
  type PresenceConfigPatch,
  type PresenceEnrollResult,
  type PresenceStatus,
  type PresenceVerifyResult,
} from "../lib/presenceHelpers";

export {
  buildPresenceGateViewModel,
  DEFAULT_PRESENCE_STATUS,
  formatPresenceSourceName,
  formatPresenceSourcesSummary,
  normalizePresenceEnrollResult,
  normalizePresenceStatus,
  normalizePresenceVerifyResult,
  PRESENCE_CONFIG_CHANGED_EVENT,
  shouldShowPresenceGate,
  type PresenceConfigPatch,
  type PresenceEnrollResult,
  type PresenceGateViewModel,
  type PresenceStatus,
  type PresenceVerifyResult,
} from "../lib/presenceHelpers";

export async function getPresenceStatus(): Promise<PresenceStatus> {
  const res = await api.get("/presence/status");
  return normalizePresenceStatus(unwrap(res.data));
}

export async function updatePresenceConfig(patch: PresenceConfigPatch): Promise<PresenceStatus> {
  const payload: Record<string, unknown> = {};
  if (typeof patch.enabled === "boolean") payload.enabled = patch.enabled;
  if (typeof patch.poll_interval_seconds === "number") {
    payload.poll_interval_seconds = patch.poll_interval_seconds;
  }
  const res = await api.put("/presence/config", payload);
  return normalizePresenceStatus(unwrap(res.data));
}

export async function enrollOwnerFace(image_base64: string): Promise<PresenceEnrollResult> {
  const res = await api.post("/presence/enroll", { image_base64 });
  return normalizePresenceEnrollResult(unwrap(res.data));
}

export async function clearOwnerFace(): Promise<PresenceEnrollResult> {
  const res = await api.delete("/presence/enroll");
  return normalizePresenceEnrollResult(unwrap(res.data));
}

export async function verifyOwnerPresence(image_base64: string): Promise<PresenceVerifyResult> {
  const res = await api.post("/presence/verify", { image_base64 });
  return normalizePresenceVerifyResult(unwrap(res.data));
}
