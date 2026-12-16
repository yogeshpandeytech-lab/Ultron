export type Tone = "ok" | "warn" | "bad" | "idle";

export function StatusPill({ label, tone, title }: { label: string; tone: Tone; title?: string }) {
  return (
    <span className={`pill pill-${tone}`} title={title}>
      <i /> {label}
    </span>
  );
}
