import axios, { AxiosError, type InternalAxiosRequestConfig } from "axios";
import { CONFIG } from "../config";
import { SESSION_EXPIRED_EVENT, isTokenExpired, session } from "../lib/session";

export const api = axios.create({ baseURL: CONFIG.API_BASE_URL, timeout: 30_000 });

interface RefreshResponse {
  access_token: string;
  refresh_token?: string;
}

let refreshing: Promise<string> | null = null;

/** Single-flight refresh: backend refresh tokens are single use. */
export function refreshAccessToken(): Promise<string> {
  if (refreshing) return refreshing;
  const refresh = session.refreshToken;
  if (!refresh) return Promise.reject(new Error("No refresh token"));
  refreshing = axios
    .post<RefreshResponse>(`${CONFIG.API_BASE_URL}/auth/refresh`, { refresh_token: refresh })
    .then((res) => {
      session.setTokens(res.data.access_token, res.data.refresh_token);
      return res.data.access_token;
    })
    .finally(() => {
      refreshing = null;
    });
  return refreshing;
}

export function expireSession(): void {
  session.clear();
  window.dispatchEvent(new Event(SESSION_EXPIRED_EVENT));
}

/** Returns a non-expired access token, refreshing first when needed (used by sockets). */
export async function getFreshAccessToken(): Promise<string | null> {
  const token = session.accessToken;
  if (token && !isTokenExpired(token)) return token;
  if (!session.refreshToken) return null;
  try {
    return await refreshAccessToken();
  } catch {
    expireSession();
    return null;
  }
}

api.interceptors.request.use((config) => {
  const token = session.accessToken;
  if (token) config.headers.Authorization = `Bearer ${token}`;
  return config;
});

type Retriable = InternalAxiosRequestConfig & { _retried?: boolean };

api.interceptors.response.use(
  (res) => res,
  async (error: AxiosError) => {
    const original = error.config as Retriable | undefined;
    const isAuthCall = original?.url?.includes("/auth/");
    if (error.response?.status === 401 && original && !original._retried && !isAuthCall) {
      original._retried = true;
      try {
        const token = await refreshAccessToken();
        original.headers.Authorization = `Bearer ${token}`;
        return api(original);
      } catch {
        expireSession();
      }
    }
    if (error.response?.status === 423) {
      window.dispatchEvent(new CustomEvent("vault-locked", { detail: error }));
    }
    return Promise.reject(error);
  },
);

/** Turns any backend/Axios error into a readable string. */
export function errorMessage(err: unknown, fallback = "Something went wrong"): string {
  if (axios.isAxiosError(err)) {
    const data = err.response?.data as Record<string, unknown> | undefined;
    if (data) {
      if (typeof data.message === "string" && data.message) return data.message;
      if (typeof data.detail === "string") return data.detail;
      if (Array.isArray(data.detail) && data.detail[0] && typeof data.detail[0] === "object") {
        const first = data.detail[0] as { msg?: string };
        if (first.msg) return first.msg;
      }
    }
    if (err.code === "ECONNABORTED") return "Request timed out waiting for the server to finish.";
    if (!err.response) return "Cannot reach the server. Check that the backend is running.";
    return `${fallback} (HTTP ${err.response.status})`;
  }
  return err instanceof Error ? err.message : fallback;
}

/** Backend wraps most payloads in { success, message, data }. */
export function unwrap<T>(body: unknown): T {
  const b = body as { data?: T } | undefined;
  return (b && typeof b === "object" && "data" in b ? b.data : body) as T;
}
