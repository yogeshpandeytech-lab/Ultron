import { api, unwrap } from "./client";
import type { UserProfile } from "./auth";

export interface UserFeature {
  feature_name: string;
  is_active: boolean;
}

export const FEATURE_NAMES = ["nexus.chat", "nexus.realtime"] as const;

export async function listUsers(): Promise<UserProfile[]> {
  const { data } = await api.get<UserProfile[]>("/admin/users");
  return data;
}

export async function setApproved(userId: number, approved: boolean): Promise<void> {
  await api.patch(`/admin/users/${userId}/approve`, { is_guest: !approved });
}

export async function getUserFeatures(userId: number): Promise<UserFeature[]> {
  const { data } = await api.get<UserFeature[]>(`/admin/users/${userId}/features`);
  return unwrap<UserFeature[]>(data);
}

export async function setUserFeature(userId: number, featureName: string, isActive: boolean): Promise<void> {
  await api.put(`/admin/users/${userId}/features`, { feature_name: featureName, is_active: isActive });
}

export interface GlobalFeature {
  feature_id: number;
  feature_name: string;
  is_active: boolean;
}

export async function listFeatures(): Promise<GlobalFeature[]> {
  const { data } = await api.get("/features/getAllfeatures");
  return unwrap<GlobalFeature[]>(data);
}

export async function toggleFeature(id: number, isActive: boolean): Promise<void> {
  await api.patch(`/features/${id}/toggle`, { is_active: isActive });
}
