import { useEffect, useState } from "react";
import { tauriInvoke } from "../lib/tauri";
import { UltronAvatar } from "../components/UltronAvatar";
import { BRAND } from "../lib/brand";

const LABELS: Record<string, string> = {
  idle: BRAND.assistantName.toUpperCase(),
  listening: "LISTENING",
  processing: "WORKING",
  thinking: "THINKING",
  speaking: "SPEAKING",
  working: "WORKING",
  viewed: "VIEWED",
};

/** Floating always-on-top ULTRON Neural Core widget shown when the main window loses focus. */
export function Widget() {
  const [status, setStatus] = useState("idle");

  useEffect(() => {
    document.body.classList.add("widget-body");
    document.documentElement.style.background = "transparent";
    document.body.style.background = "transparent";
    let unlisten: (() => void) | undefined;
    void import("@tauri-apps/api/event").then(({ listen }) =>
      listen<{ status: string }>("nexus-status", (e) => setStatus(e.payload.status)).then((fn) => {
        unlisten = fn;
      }),
    );
    return () => {
      document.body.classList.remove("widget-body");
      document.documentElement.style.background = "";
      document.body.style.background = "";
      unlisten?.();
    };
  }, []);

  const [stoppedFlash, setStoppedFlash] = useState(false);

  const handleStop = (e: React.MouseEvent) => {
    e.stopPropagation();
    setStoppedFlash(true);
    window.setTimeout(() => setStoppedFlash(false), 1500);
    void tauriInvoke("trigger_emergency_stop");
  };

  const startDrag = (e: React.MouseEvent) => {
    if (e.button !== 0) return;
    void import("@tauri-apps/api/window").then(({ getCurrentWindow }) =>
      getCurrentWindow().startDragging().catch(() => {}),
    );
  };

  return (
    <div
      className={`nexus-widget-orb ${stoppedFlash ? "viewed" : status}`}
      data-tauri-drag-region
      onContextMenu={(e) => e.preventDefault()}
      onMouseDown={startDrag}
      onClick={() => void tauriInvoke("restore_nexus")}
      title={`Drag anywhere · Click to restore ${BRAND.appName}`}
    >
      <div className="widget-halo" data-tauri-drag-region />
      <div className="widget-avatar-slot" data-tauri-drag-region>
        <UltronAvatar status={stoppedFlash ? "viewed" : status} size="sm" />
      </div>
      <div className="widget-core" data-tauri-drag-region>
        <div className="widget-status" data-tauri-drag-region>
          <span className="status-dot" />
          <span className="status-text">{stoppedFlash ? "STOPPED" : LABELS[status] ?? BRAND.assistantName.toUpperCase()}</span>
        </div>
      </div>
      <button
        type="button"
        className="widget-stop-btn"
        onMouseDown={(e) => e.stopPropagation()}
        onPointerDown={(e) => e.stopPropagation()}
        onClick={handleStop}
        title="Emergency Stop (Kill Switch)"
      >
        <span className="stop-icon">■</span> STOP
      </button>
    </div>
  );
}
