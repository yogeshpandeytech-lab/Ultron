export type SmartIntent =
  | { kind: "stop" }
  | { kind: "unrestricted"; enabled: boolean }
  | { kind: "command"; command: string }
  | { kind: "task"; goal: string }
  | { kind: "chat"; text: string };

const AUTOMATION_PREFIXES = ["/task ", "/run ", "/open ", "/search ", "/cmd ", "/shell ", "/exec "];

const NATURAL_TASK_RE =
  /^(?:open|launch|start|close|kill|click|type|press|scroll|screenshot|automate|run command|execute|search web for|find on my pc|check screen|highlight|point to|locate|show me where|where is the .+(?:button|icon|menu|tab|option|switch|toggle|setting))\b/i;

/**
 * Classifies user input into a direct control action, autonomous desktop task,
 * slash command, or conversational chat query.
 */
export function classifyUltronInput(raw: string): SmartIntent {
  const trimmed = raw.trim();
  if (!trimmed) return { kind: "chat", text: "" };

  const lower = trimmed.toLowerCase();

  if (lower === "/stop" || lower === "/abort" || lower === "/cancel") {
    return { kind: "stop" };
  }

  if (lower === "/unrestricted on" || lower === "/power on") {
    return { kind: "unrestricted", enabled: true };
  }
  if (lower === "/unrestricted off" || lower === "/guarded") {
    return { kind: "unrestricted", enabled: false };
  }

  if (lower.startsWith("/task ")) {
    const goal = trimmed.slice(6).trim();
    return goal ? { kind: "task", goal } : { kind: "chat", text: trimmed };
  }

  if (AUTOMATION_PREFIXES.some((p) => lower.startsWith(p))) {
    return { kind: "command", command: trimmed };
  }

  if (NATURAL_TASK_RE.test(trimmed)) {
    return { kind: "task", goal: trimmed };
  }

  return { kind: "chat", text: trimmed };
}

export const SMART_PROMPTS: { label: string; prompt: string; mode: "chat" | "task" }[] = [
  { label: "Analyze my screen", prompt: "Capture my screen and tell me what I'm looking at and how you can help.", mode: "chat" },
  { label: "Open VS Code", prompt: "/open code", mode: "task" },
  { label: "Latest AI news", prompt: "/search latest breakthroughs in AI agents 2026", mode: "task" },
  { label: "System & Task Status", prompt: "Summarize my current system state, active tasks, and inbox priorities.", mode: "chat" },
];
