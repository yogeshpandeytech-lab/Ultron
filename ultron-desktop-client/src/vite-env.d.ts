/// <reference types="vite/client" />
interface ImportMetaEnv {
  readonly VITE_NEXUS_BRIDGE_URL?: string;
  readonly VITE_WS_BASE_URL?: string;
}
interface ImportMeta {
  readonly env: ImportMetaEnv;
}
