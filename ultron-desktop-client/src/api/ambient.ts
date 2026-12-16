import { api, unwrap } from "./client";
import {
  normalizeAmbientBriefing,
  normalizeAmbientConfig,
  type AmbientBriefing,
  type AmbientConfig,
} from "../lib/ambientHelpers";

export {
  buildDefaultBriefingActions,
  normalizeAmbientBriefing,
  normalizeAmbientConfig,
  type AmbientAction,
  type AmbientBriefing,
  type AmbientConfig,
  type AmbientUrgency,
} from "../lib/ambientHelpers";

export async function getAmbientBriefing(): Promise<AmbientBriefing | null> {
  const res = await api.get("/ambient/briefing");
  return normalizeAmbientBriefing(unwrap(res.data));
}

export async function triggerAmbientBriefing(): Promise<AmbientBriefing | null> {
  const res = await api.post("/ambient/trigger");
  return normalizeAmbientBriefing(unwrap(res.data));
}

export async function getAmbientConfig(): Promise<AmbientConfig> {
  const res = await api.get("/ambient/config");
  return normalizeAmbientConfig(unwrap(res.data));
}

export async function updateAmbientConfig(
  patch: Partial<AmbientConfig>,
): Promise<AmbientConfig> {
  const payload: Record<string, unknown> = {};
  if (typeof patch.enabled === "boolean") payload.enabled = patch.enabled;
  if (typeof patch.morning_hour === "number") payload.morning_hour = patch.morning_hour;
  if (typeof patch.evening_hour === "number") payload.evening_hour = patch.evening_hour;
  if (typeof patch.push_enabled === "boolean") payload.push_enabled = patch.push_enabled;
  const res = await api.put("/ambient/config", payload);
  return normalizeAmbientConfig(unwrap(res.data));
}
