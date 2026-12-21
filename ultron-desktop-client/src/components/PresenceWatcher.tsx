import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  buildPresenceGateViewModel,
  DEFAULT_PRESENCE_STATUS,
  getPresenceStatus,
  PRESENCE_CONFIG_CHANGED_EVENT,
  verifyOwnerPresence,
  type PresenceGateViewModel,
  type PresenceStatus,
} from "../api/presence";
import { captureSingleWebcamFrame, stopMediaStream } from "../lib/webcamCapture";
import { Icon } from "./Icon";

/**
 * Background opt-in Owner Vision Presence watcher.
 * Polls /presence/status on mount, ONLY opens the webcam when enabled && enrolled is true,
 * immediately stops all MediaStreamTracks on toggle-off or unmount, and renders the
 * 2050 Owner Presence Update Gate card when unread updates await an authenticated owner.
 */
export function PresenceWatcher() {
  const navigate = useNavigate();
  const [status, setStatus] = useState<PresenceStatus>(DEFAULT_PRESENCE_STATUS);
  const [gate, setGate] = useState<PresenceGateViewModel | null>(null);

  const activeStreamRef = useRef<MediaStream | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const inFlightRef = useRef(false);

  const stopCameraImmediately = useCallback(() => {
    if (abortRef.current) {
      abortRef.current.abort();
      abortRef.current = null;
    }
    if (activeStreamRef.current) {
      stopMediaStream(activeStreamRef.current);
      activeStreamRef.current = null;
    }
  }, []);

  // Poll presence status on mount & listen for Settings updates
  useEffect(() => {
    let mounted = true;

    const refreshStatus = async () => {
      try {
        const next = await getPresenceStatus();
        if (!mounted) return;
        setStatus(next);
        if (!next.enabled || !next.enrolled) {
          stopCameraImmediately();
        }
      } catch {
        // Backend may not support presence yet or network is temporarily unavailable
      }
    };

    void refreshStatus();

    const onConfigChanged = (ev: Event) => {
      const custom = ev as CustomEvent<PresenceStatus | undefined>;
      if (custom.detail && typeof custom.detail.enabled === "boolean") {
        setStatus(custom.detail);
        if (!custom.detail.enabled || !custom.detail.enrolled) {
          stopCameraImmediately();
        }
      } else {
        void refreshStatus();
      }
    };

    window.addEventListener(PRESENCE_CONFIG_CHANGED_EVENT, onConfigChanged);
    const statusPollId = window.setInterval(() => {
      void refreshStatus();
    }, 60_000);

    return () => {
      mounted = false;
      window.removeEventListener(PRESENCE_CONFIG_CHANGED_EVENT, onConfigChanged);
      window.clearInterval(statusPollId);
      stopCameraImmediately();
    };
  }, [stopCameraImmediately]);

  // Run ephemeral webcam verification ONLY when enabled && enrolled is true
  useEffect(() => {
    if (!status.enabled || !status.enrolled) {
      stopCameraImmediately();
      return;
    }

    let cancelled = false;

    const runVerification = async () => {
      if (cancelled || inFlightRef.current) return;
      inFlightRef.current = true;
      const controller = new AbortController();
      abortRef.current = controller;

      try {
        const image_base64 = await captureSingleWebcamFrame({
          signal: controller.signal,
          onStreamAcquired: (stream) => {
            activeStreamRef.current = stream;
          },
          onStreamReleased: () => {
            activeStreamRef.current = null;
          },
        });
        if (cancelled || controller.signal.aborted) return;

        const result = await verifyOwnerPresence(image_base64);
        if (cancelled || controller.signal.aborted) return;

        const vm = buildPresenceGateViewModel(result);
        if (vm) {
          setGate(vm);
        }
      } catch {
        // Ignore transient camera/network/abort errors in background watcher
      } finally {
        if (abortRef.current === controller) {
          abortRef.current = null;
        }
        stopMediaStream(activeStreamRef.current);
        activeStreamRef.current = null;
        inFlightRef.current = false;
      }
    };

    const initialTimer = window.setTimeout(() => {
      void runVerification();
    }, 1500);

    const intervalMs = Math.max(5, status.poll_interval_seconds) * 1000;
    const pollTimer = window.setInterval(() => {
      void runVerification();
    }, intervalMs);

    return () => {
      cancelled = true;
      window.clearTimeout(initialTimer);
      window.clearInterval(pollTimer);
      stopCameraImmediately();
    };
  }, [status.enabled, status.enrolled, status.poll_interval_seconds, stopCameraImmediately]);

  if (!gate) return null;

  return (
    <aside
      className="presence-gate-hud"
      role="status"
      aria-live="polite"
      aria-label="Owner Presence Update Gate"
    >
      <div className="presence-gate-header">
        <div className="presence-gate-badge">
          <span className="presence-gate-dot" />
          <span>2050 OWNER PRESENCE GATE</span>
        </div>
        <button
          type="button"
          className="ghost presence-gate-close"
          onClick={() => setGate(null)}
          aria-label="Dismiss update gate"
          title="Dismiss"
        >
          <Icon name="x" size={14} />
        </button>
      </div>

      <div className="presence-gate-body">
        <div className="presence-gate-title">
          <Icon name="eye" size={16} />
          <span>{gate.title}</span>
        </div>
        <p className="presence-gate-message">{gate.promptMessage}</p>
        <div className="presence-gate-sources">
          {gate.sources.map((src) => (
            <span key={src} className="presence-gate-source-pill">
              {src}
            </span>
          ))}
        </div>
      </div>

      <div className="presence-gate-actions">
        <button title="Open the Console and read what happened while you were away"
          type="button"
          className="primary"
          onClick={() => {
            const current = gate;
            setGate(null);
            navigate("/console", {
              state: {
                presencePrompt: current.promptMessage,
                pendingSources: current.sources,
              },
            });
          }}
        >
          <Icon name="bolt" size={14} />
          <span>Read Update (Console)</span>
        </button>
        <button title="Open the Inbox with your notifications and reply drafts"
          type="button"
          className="ghost"
          onClick={() => {
            setGate(null);
            navigate("/inbox");
          }}
        >
          <Icon name="mail" size={14} />
          <span>Open Inbox</span>
        </button>
        <button title="Close this message without doing anything"
          type="button"
          className="ghost"
          onClick={() => setGate(null)}
        >
          Dismiss
        </button>
      </div>
    </aside>
  );
}
