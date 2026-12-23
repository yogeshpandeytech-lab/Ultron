import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// This file runs in Node, but @types/node is not installed; only process.env is used here.
declare const process: { env: Record<string, string | undefined> };

// ULTRON_BACKEND_URL lets a test run point the dev proxy at an isolated backend.
const backend = process.env.ULTRON_BACKEND_URL ?? "http://127.0.0.1:8000";
const lan = process.env.ULTRON_DEV_LAN === "1";

// Tauri expects a fixed dev port (see src-tauri/tauri.conf.json -> devUrl).
export default defineConfig({
  plugins: [react()],
  clearScreen: false,
  server: {
    port: 1420,
    strictPort: true,
    // Only this laptop by default: the dev server must not be open to the home network.
    // Set ULTRON_DEV_LAN=1 to reach it from a phone on the same Wi-Fi.
    // 127.0.0.1, not "localhost": on this PC localhost binds IPv6 only, and the e2e scripts, Cypress and
    // the backend's allowed origins use 127.0.0.1:1420. The app's http://localhost:1420 still reaches it.
    host: lan ? true : "127.0.0.1",
    allowedHosts: lan ? true : undefined,
    proxy: {
      "/api": { target: backend, changeOrigin: true, ws: true },
      "/ws": { target: backend, changeOrigin: true, ws: true },
    },
  },
  build: { target: "esnext" },
});
