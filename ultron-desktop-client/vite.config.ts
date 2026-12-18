import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// ULTRON_BACKEND_URL lets a test run point the dev proxy at an isolated backend.
const backend = process.env.ULTRON_BACKEND_URL ?? "http://127.0.0.1:8000";

// Tauri expects a fixed dev port (see src-tauri/tauri.conf.json -> devUrl).
export default defineConfig({
  plugins: [react()],
  clearScreen: false,
  server: {
    port: 1420,
    strictPort: true,
    host: true,
    allowedHosts: true,
    proxy: {
      "/api": { target: backend, changeOrigin: true, ws: true },
      "/ws": { target: backend, changeOrigin: true, ws: true },
    },
  },
  build: { target: "esnext" },
});
