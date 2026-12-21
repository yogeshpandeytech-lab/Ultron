import { api } from "./client";
import { session, type Role } from "../lib/session";

export interface UserProfile {
  id: number;
  email: string;
  name: string | null;
  unique_identity: string;
  is_guest: boolean;
  role: number;
}

interface AuthResponse {
  access_token: string;
  refresh_token: string;
  user: UserProfile;
}

export async function login(email: string, password: string): Promise<void> {
  const { data } = await api.post<AuthResponse>("/auth/login", { email, password });
  session.setTokens(data.access_token, data.refresh_token);
  session.setUser({ id: data.user.id, name: data.user.name, email: data.user.email, role: data.user.role });
}

export async function logout(): Promise<void> {
  const refresh = session.refreshToken;
  try {
    if (refresh) await api.post("/auth/logout", { refresh_token: refresh });
  } catch {
    /* best effort: the local session is cleared either way */
  } finally {
    session.clear();
  }
}

export async function forgotPassword(email: string): Promise<string> {
  const { data } = await api.post<{ message: string }>("/auth/forgot-password", { email });
  return data.message;
}

export async function resetPassword(token: string, password: string): Promise<string> {
  const { data } = await api.post<{ message: string }>("/auth/reset-password", { token, password });
  return data.message;
}

export async function changePassword(currentPassword: string, newPassword: string): Promise<string> {
  const user = session.user;
  const { data } = await api.post<{ message?: string; result_value?: string; success?: boolean }>(
    "/auth/change-password",
    {
      email: user?.email,
      old_password: currentPassword,
      new_password: newPassword,
    }
  );
  return data.result_value || data.message || "Password updated successfully";
}

export async function registerUser(input: {
  email: string;
  password: string;
  name: string;
  role: Role;
}): Promise<void> {
  await api.post("/auth/register", {
    email: input.email,
    password: input.password,
    name: input.name || null,
    role: input.role === "admin" ? 4 : 2,
  });
}

export async function pingServer(): Promise<number> {
  const started = performance.now();
  await api.get("/health/live", { timeout: 10_000 });
  return Math.round(performance.now() - started);
}
