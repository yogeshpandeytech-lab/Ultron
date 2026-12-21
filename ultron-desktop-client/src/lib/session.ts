// Single place that owns everything stored in localStorage for the login session.
import { createUUID } from "./id.ts";

export type Role = "admin" | "user";

const KEYS = {
  access: "nexus_token",
  refresh: "nexus_refresh_token",
  userId: "user_id",
  name: "operator_name",
  email: "operator_email",
  role: "user_role",
  clientId: "nexus_client_id",
} as const;

export interface SessionUser {
  id: string;
  name: string;
  email: string;
  role: Role;
}

export function roleFrom(value: unknown): Role {
  return value === 4 || value === "4" || value === "admin" ? "admin" : "user";
}

function decodeJwt(token: string): Record<string, unknown> | null {
  try {
    const part = token.split(".")[1];
    const json = atob(part.replace(/-/g, "+").replace(/_/g, "/"));
    return JSON.parse(json) as Record<string, unknown>;
  } catch {
    return null;
  }
}

export function isTokenExpired(token: string | null, skewSeconds = 20): boolean {
  if (!token) return true;
  const exp = decodeJwt(token)?.exp;
  return typeof exp !== "number" || exp * 1000 - skewSeconds * 1000 <= Date.now();
}

export const session = {
  get accessToken() {
    return localStorage.getItem(KEYS.access);
  },
  get refreshToken() {
    return localStorage.getItem(KEYS.refresh);
  },
  setTokens(access: string, refresh?: string | null) {
    localStorage.setItem(KEYS.access, access);
    if (refresh) localStorage.setItem(KEYS.refresh, refresh);
  },
  /** The id the backend expects in chat payloads: the JWT "UserId" claim. */
  get userId(): string {
    const claims = this.accessToken ? decodeJwt(this.accessToken) : null;
    const fromToken = claims?.UserId ?? claims?.sub;
    return String(fromToken ?? localStorage.getItem(KEYS.userId) ?? "");
  },
  get user(): SessionUser | null {
    if (!this.accessToken) return null;
    return {
      id: this.userId,
      name: localStorage.getItem(KEYS.name) || "Operator",
      email: localStorage.getItem(KEYS.email) || "",
      role: roleFrom(localStorage.getItem(KEYS.role)),
    };
  },
  setUser(u: { id: number | string; name?: string | null; email: string; role: unknown }) {
    localStorage.setItem(KEYS.userId, String(u.id));
    localStorage.setItem(KEYS.name, u.name || u.email);
    localStorage.setItem(KEYS.email, u.email);
    localStorage.setItem(KEYS.role, roleFrom(u.role));
  },
  get clientId(): string {
    let id = localStorage.getItem(KEYS.clientId);
    if (!id) {
      id = createUUID();
      localStorage.setItem(KEYS.clientId, id);
    }
    return id;
  },
  clear() {
    // clientId is a device id, not a credential: keep it.
    [KEYS.access, KEYS.refresh, KEYS.userId, KEYS.name, KEYS.email, KEYS.role].forEach((k) =>
      localStorage.removeItem(k),
    );
  },
};

export const SESSION_EXPIRED_EVENT = "nexus:session-expired";
