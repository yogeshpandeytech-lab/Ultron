const trim = (v: string) => v.trim().replace(/\/+$/, "");

const isRemoteBrowser =
  typeof window !== "undefined" &&
  window.location.protocol.startsWith("http") &&
  !["localhost", "127.0.0.1", "tauri.localhost"].includes(window.location.hostname);

const apiBase = trim(
  import.meta.env.VITE_NEXUS_BRIDGE_URL ||
    (isRemoteBrowser ? `${window.location.origin}/api/v1` : "http://127.0.0.1:8000/api/v1"),
);

// Derive the WS base from the API URL when VITE_WS_BASE_URL is not set.
const wsBase = trim(
  import.meta.env.VITE_WS_BASE_URL ||
    (isRemoteBrowser
      ? `${window.location.protocol === "https:" ? "wss:" : "ws:"}//${window.location.host}`
      : apiBase.replace(/^http/, "ws").replace(/\/api\/v1$/, "")),
);

export const CONFIG = {
  API_BASE_URL: apiBase,
  WS_BASE_URL: wsBase,
  CHAT_WS_PATH: "/api/v1/chat/ws/messages",
  NEXUS_WS_PATH: "/ws/nexus",
};
