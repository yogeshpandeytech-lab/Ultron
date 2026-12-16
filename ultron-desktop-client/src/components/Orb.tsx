import type { VoiceStatus } from "../hooks/NexusProvider";
import { MayaAvatar } from "./MayaAvatar";

const LABEL: Record<VoiceStatus, string> = {
  idle: "ULTRON · Ready",
  listening: "ULTRON · Listening",
  processing: "ULTRON · Transcribing",
  thinking: "ULTRON · Thinking",
  speaking: "ULTRON · Speaking (Click to Interrupt)",
  interrupted: "ULTRON · Interrupted",
};

/** ULTRON Neural Voice Core. `level` (0..1) drives voice reactivity while recording. */
export function Orb({
  status,
  recording,
  level,
  onInterrupt,
}: {
  status: VoiceStatus;
  recording: boolean;
  level: number;
  onInterrupt?: () => void;
}) {
  return (
    <div
      className={`orb-wrap ${recording ? "rec" : status}`}
      onClick={status === "speaking" ? onInterrupt : undefined}
      style={{ cursor: status === "speaking" ? "pointer" : "default" }}
      title={status === "speaking" ? "Click to interrupt ULTRON" : undefined}
    >
      <MayaAvatar status={status} recording={recording} level={level} size="lg" interactive />
      <div className="orb-label">{recording ? "Release to send" : LABEL[status] ?? "ULTRON · Ready"}</div>
    </div>
  );
}
