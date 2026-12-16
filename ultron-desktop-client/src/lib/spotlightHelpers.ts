export interface SpotlightRouteItem {
  path: string;
  label: string;
  keywords: string[];
  adminOnly?: boolean;
}

export const SPOTLIGHT_ROUTES: SpotlightRouteItem[] = [
  { path: "/", label: "Home HUD", keywords: ["home", "hud", "dashboard", "telemetry"] },
  { path: "/console", label: "Voice & Tasks Console", keywords: ["console", "voice", "tasks", "orb", "run"] },
  { path: "/chat", label: "Neural Chat", keywords: ["chat", "ask", "messages"] },
  { path: "/tasks", label: "Tasks & Routines", keywords: ["tasks", "routines", "schedule", "todo"] },
  { path: "/devices", label: "Devices", keywords: ["devices", "nodes", "pc"] },
  { path: "/remote", label: "Remote View", keywords: ["remote", "screen", "view"] },
  { path: "/settings", label: "Settings", keywords: ["settings", "models", "env", "mcp", "preferences"] },
  { path: "/contacts", label: "Contacts", keywords: ["contacts", "birthdays"], adminOnly: true },
  { path: "/files", label: "My Files", keywords: ["files", "knowledge", "pdf"], adminOnly: true },
  { path: "/inbox", label: "Inbox & Tasks", keywords: ["inbox", "mail", "notifications"], adminOnly: true },
  { path: "/owner", label: "Owner Settings", keywords: ["owner", "admin", "security"], adminOnly: true },
];

export type SpotlightParsedInput =
  | { kind: "empty" }
  | { kind: "navigate"; path: string; label: string }
  | { kind: "command"; text: string };

export function isSpotlightShortcut(event: {
  ctrlKey?: boolean;
  metaKey?: boolean;
  altKey?: boolean;
  shiftKey?: boolean;
  code?: string;
  key?: string;
}): boolean {
  if (!event.ctrlKey || event.altKey || event.metaKey) return false;
  return event.code === "Space" || event.key === " ";
}

export function parseSpotlightInput(raw: string): SpotlightParsedInput {
  const trimmed = raw.trim();
  if (!trimmed) return { kind: "empty" };

  const lower = trimmed.toLowerCase();
  const routeMatch = SPOTLIGHT_ROUTES.find((r) => r.path.toLowerCase() === lower);
  if (routeMatch) {
    return { kind: "navigate", path: routeMatch.path, label: routeMatch.label };
  }

  if (lower === "/home") {
    return { kind: "navigate", path: "/", label: "Home HUD" };
  }

  return { kind: "command", text: trimmed };
}

export function filterSpotlightSuggestions(
  query: string,
  isAdmin: boolean,
): SpotlightRouteItem[] {
  const q = query.trim().toLowerCase();
  const available = SPOTLIGHT_ROUTES.filter((r) => !r.adminOnly || isAdmin);
  if (!q) return available.slice(0, 6);
  return available.filter(
    (r) =>
      r.path.toLowerCase().includes(q) ||
      r.label.toLowerCase().includes(q) ||
      r.keywords.some((k) => k.includes(q)),
  );
}
