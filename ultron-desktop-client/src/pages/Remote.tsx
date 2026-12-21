/**
 * Controller Page (/remote)
 * Allows an authenticated device (e.g. mobile phone or browser client)
 * to select a paired target laptop/desktop, initiate screen viewing,
 * view live JPEG frames via object URLs, monitor shielded sensitive states,
 * and dispatch remote tasks.
 *
 * MOBILE-FIRST & SECURITY INVARIANTS:
 * - Minimum touch target size: 44px for all interactive controls.
 * - Responsive layout down to 390x844.
 * - Object URLs are revoked on every incoming frame and unmount to prevent leaks.
 * - High-risk confirmation shows "Waiting for approval on the laptop" ONLY;
 *   no approve/confirm buttons are ever rendered on the controller.
 * - Clear friendly messages for PERMISSION_DENIED (control off, files off, not paired).
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { CONFIG } from "../config";
import { getFreshAccessToken } from "../api/client";
import { BRAND } from "../lib/brand";
import { listDevices, type DeviceItem } from "../api/devices";
import { getDeviceSecret, getControllerDeviceId, getLocalDeviceId } from "../lib/deviceStorage.ts";
import {
  reduceControllerState,
  createDeviceAuthPayload,
  INITIAL_CONTROLLER_STATE,
  type ControllerState,
  type ControllerMessage,
} from "../lib/remoteViewing.ts";
import { Icon } from "../components/Icon";
import { useToast } from "../components/Toast";

export interface RemoteNotification {
  id: number;
  app: string;
  title: string;
  body: string;
  timestamp: number;
  draft_id?: string | null;
  draft_reply?: string | null;
}

export function Remote() {
  const toast = useToast();
  const [devices, setDevices] = useState<DeviceItem[]>([]);
  const [selectedTargetId, setSelectedTargetId] = useState<string>("");
  const [state, setState] = useState<ControllerState>(INITIAL_CONTROLLER_STATE);
  const [hasFrame, setHasFrame] = useState(false);
  const [taskQuery, setTaskQuery] = useState("");
  const [isLoadingDevices, setIsLoadingDevices] = useState(false);
  const [notifications, setNotifications] = useState<RemoteNotification[]>([]);
  const [browserAlertPerm, setBrowserAlertPerm] = useState<string>(() =>
    typeof Notification !== "undefined" ? Notification.permission : "unsupported",
  );

  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const viewStatusRef = useRef<string>(state.viewStatus);
  viewStatusRef.current = state.viewStatus;
  const wsRef = useRef<WebSocket | null>(null);
  const isConnectingRef = useRef(false);

  // Direct GPU canvas blit: 0 React re-renders, 0 decode lag, instantaneous 60Hz paint
  const drawFrame = useCallback((base64Data: string) => {
    if (!base64Data) return;
    setHasFrame(true);
    const clean = base64Data.startsWith("data:") ? base64Data : `data:image/jpeg;base64,${base64Data}`;
    const img = new Image();
    img.onload = () => {
      const canvas = canvasRef.current;
      if (!canvas) return;
      if (canvas.width !== img.width || canvas.height !== img.height) {
        canvas.width = img.width;
        canvas.height = img.height;
      }
      const ctx = canvas.getContext("2d", { alpha: false });
      ctx?.drawImage(img, 0, 0);
      setHasFrame(true);
    };
    img.src = clean;
  }, []);

  const clearFrameUrl = useCallback(() => {
    setHasFrame(false);
    const canvas = canvasRef.current;
    if (canvas) {
      const ctx = canvas.getContext("2d");
      ctx?.clearRect(0, 0, canvas.width, canvas.height);
    }
  }, []);

  // Fetch list of paired devices
  const loadDevices = useCallback(async () => {
    setIsLoadingDevices(true);
    try {
      const list = await listDevices();
      // Find paired targets (only actual target devices, excluding controller itself)
      const targets = list.filter((d) => d.role === "target");
      setDevices(targets);
      if (targets.length > 0 && (!selectedTargetId || !targets.some((t) => t.device_id === selectedTargetId))) {
        const preferred =
          targets.find((t) => t.status === "active" && t.online) ??
          targets.find((t) => t.status === "active") ??
          targets[0];
        setSelectedTargetId(preferred.device_id);
      }
    } catch {
      toast.push("error", "Failed to load paired devices");
    } finally {
      setIsLoadingDevices(false);
    }
  }, [selectedTargetId, toast]);

  useEffect(() => {
    void loadDevices();
  }, [loadDevices]);

  // Clean up on component unmount
  useEffect(() => {
    return () => {
      clearFrameUrl();
      if (wsRef.current) {
        wsRef.current.close();
        wsRef.current = null;
      }
    };
  }, [clearFrameUrl]);

  // Handle incoming WebSocket messages
  const handleMessage = useCallback(
    (msg: Record<string, unknown>) => {
      const type = String(msg.type || "");

      if (type === "remote.screen.frame") {
        const rawData = String(msg.data || "");
        if (rawData) {
          drawFrame(rawData);
          if (viewStatusRef.current !== "viewing") {
            viewStatusRef.current = "viewing";
            setState((prev) => reduceControllerState(prev, { type: "remote.view.started" }));
          }
        }
        return;
      }

      if (type === "remote.system.notification") {
        const item: RemoteNotification = {
          id: Number(msg.id ?? Date.now()),
          app: String(msg.app || "Windows"),
          title: String(msg.title || "Notification"),
          body: String(msg.body || ""),
          timestamp: Number(msg.timestamp ?? Math.floor(Date.now() / 1000)),
          draft_id: msg.draft_id ? String(msg.draft_id) : null,
          draft_reply: msg.draft_reply ? String(msg.draft_reply) : null,
        };
        setNotifications((prev) => [item, ...prev.filter((n) => n.id !== item.id)].slice(0, 25));
        toast.push("info", `${item.app}: ${item.title}`);
        if (typeof Notification !== "undefined" && Notification.permission === "granted") {
          try {
            new Notification(`${item.app} · ${item.title}`, { body: item.body || undefined });
          } catch {
            /* ignore browser notification errors */
          }
        }
        return;
      }

      if (type === "remote.view.blocked") {
        clearFrameUrl();
      }

      setState((prev) => reduceControllerState(prev, msg as unknown as ControllerMessage));
    },
    [clearFrameUrl, drawFrame, toast],
  );

  // Connect WebSocket as controller
  const connectController = useCallback(async () => {
    if (isConnectingRef.current || (wsRef.current && wsRef.current.readyState === WebSocket.OPEN)) {
      return;
    }
    isConnectingRef.current = true;
    setState((prev) => ({ ...prev, linkStatus: "connecting", friendlyError: "", revokedMessage: "" }));

    try {
      const [token, localId, ctrlId] = await Promise.all([
        getFreshAccessToken(),
        getLocalDeviceId().catch(() => null),
        getControllerDeviceId().catch(() => null),
      ]);

      if (!token) {
        setState((prev) => ({ ...prev, linkStatus: "error", friendlyError: "Session expired, please log in" }));
        isConnectingRef.current = false;
        return;
      }

      let localDevId: string | null = null;
      let devSecret: string | null = null;
      for (const candidate of [localId, ctrlId]) {
        if (!candidate) continue;
        const sec = await getDeviceSecret(candidate).catch(() => null);
        if (sec) {
          localDevId = candidate;
          devSecret = sec;
          break;
        }
      }
      const params = new URLSearchParams({
        access_token: token,
        client_id: `controller-${Math.random().toString(36).slice(2, 8)}`,
        platform: "browser",
      });
      if (localDevId && devSecret) {
        params.set("device_id", localDevId);
      }

      const ws = new WebSocket(`${CONFIG.WS_BASE_URL}${CONFIG.NEXUS_WS_PATH}?${params.toString()}`);
      wsRef.current = ws;

      ws.onopen = () => {
        isConnectingRef.current = false;
        setState((prev) => ({ ...prev, linkStatus: "connected" }));
        if (localDevId && devSecret) {
          ws.send(JSON.stringify(createDeviceAuthPayload(localDevId, devSecret)));
        }
        ws.send(JSON.stringify({ type: "nexus.heartbeat" }));
        toast.push("ok", `Connected to ${BRAND.appName} Controller channel`);
      };

      ws.onmessage = (ev) => {
        try {
          const parsed = JSON.parse(String(ev.data));
          handleMessage(parsed);
        } catch {
          /* ignore non-json */
        }
      };

      ws.onclose = (ev) => {
        isConnectingRef.current = false;
        if (wsRef.current === ws) wsRef.current = null;
        clearFrameUrl();

        if (ev.code === 1008 || /revoked|DEVICE_REVOKED/i.test(ev.reason)) {
          setState((prev) => ({
            ...prev,
            linkStatus: "revoked",
            viewStatus: "stopped",
            revokedMessage: ev.reason || "Device access revoked by owner",
          }));
          toast.push("error", "Device access revoked");
          return;
        }

        setState((prev) => ({
          ...prev,
          linkStatus: "idle",
          viewStatus: "stopped",
        }));
      };

      ws.onerror = () => {
        isConnectingRef.current = false;
        setState((prev) => ({ ...prev, linkStatus: "error", friendlyError: "WebSocket connection error" }));
      };
    } catch {
      isConnectingRef.current = false;
      setState((prev) => ({ ...prev, linkStatus: "error", friendlyError: "Failed to initialize connection" }));
    }
  }, [clearFrameUrl, handleMessage, toast]);

  const disconnectController = useCallback(() => {
    if (wsRef.current) {
      wsRef.current.close();
      wsRef.current = null;
    }
    clearFrameUrl();
    setState(INITIAL_CONTROLLER_STATE);
  }, [clearFrameUrl]);

  // Send message over WebSocket
  const sendWs = useCallback((payload: Record<string, unknown>) => {
    if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) {
      toast.push("error", "Not connected to controller channel");
      return false;
    }
    wsRef.current.send(JSON.stringify(payload));
    return true;
  }, [toast]);

  // Screen viewing controls
  const handleStartView = useCallback(() => {
    if (!selectedTargetId) {
      toast.push("error", "Select a target device first");
      return;
    }
    setState((prev) => ({ ...prev, viewStatus: "waiting", friendlyError: "" }));
    sendWs({
      type: "remote.view.start",
      target_device_id: selectedTargetId,
    });
  }, [selectedTargetId, sendWs, toast]);

  const handleStopView = useCallback(() => {
    sendWs({
      type: "remote.view.stop",
      target_device_id: selectedTargetId,
    });
    clearFrameUrl();
    setState((prev) => ({ ...prev, viewStatus: "stopped" }));
  }, [clearFrameUrl, selectedTargetId, sendWs]);

  // Task execution controls
  const handleSendTask = useCallback(
    (e: React.FormEvent) => {
      e.preventDefault();
      const q = taskQuery.trim();
      if (!q) return;
      if (!selectedTargetId) {
        toast.push("error", "Select a target device first");
        return;
      }
      setState((prev) => ({
        ...prev,
        taskStatus: "running",
        taskMessage: `Dispatched: "${q}"`,
        friendlyError: "",
        waitingConfirmation: false,
      }));
      sendWs({
        type: "remote.task",
        query: q,
        target_device_id: selectedTargetId,
      });
      setTaskQuery("");
    },
    [selectedTargetId, sendWs, taskQuery, toast],
  );

  const handleCancelTask = useCallback(() => {
    sendWs({
      type: "nexus.command.cancel",
      target_device_id: selectedTargetId,
    });
    setState((prev) => ({
      ...prev,
      taskStatus: "cancelled",
      taskMessage: "Task cancellation requested",
      waitingConfirmation: false,
    }));
  }, [selectedTargetId, sendWs]);

  return (
    <div className="remote-page">
      {/* Top Header Card */}
      <div className="remote-header-card">
        <div className="remote-title-group">
          <h2>
            <Icon name="eye" size={22} />
            Remote Controller
          </h2>
          <p className="remote-subtitle">
            Secure multi-device remote viewing and execution channel
          </p>
        </div>

        {/* Target Selector */}
        <div className="remote-target-select-row">
          <label htmlFor="target-select" className="remote-label">
            Target Device:
          </label>
          <select
            id="target-select"
            className="remote-select"
            value={selectedTargetId}
            onChange={(e) => setSelectedTargetId(e.target.value)}
            disabled={state.linkStatus === "connected" && state.viewStatus === "viewing"}
          >
            {devices.length === 0 ? (
              <option value="">No paired targets found</option>
            ) : (
              devices.map((d) => (
                <option key={d.device_id} value={d.device_id}>
                  {d.device_name || d.device_id} ({d.platform}) {d.online ? "🟢 Online" : "⚪ Offline"}
                </option>
              ))
            )}
          </select>
          <button
            className="remote-btn-secondary"
            onClick={loadDevices}
            disabled={isLoadingDevices}
            title="Refresh Devices"
          >
            <Icon name="refresh" size={16} />
          </button>
        </div>
      </div>

      {/* Connection & View Action Bar */}
      <div className="remote-actions-bar">
        {state.linkStatus !== "connected" ? (
          <button title="Connect to the selected PC so you can control it"
            className="remote-btn-primary"
            onClick={connectController}
            disabled={state.linkStatus === "connecting" || !selectedTargetId}
          >
            <Icon name="bolt" size={18} />
            {state.linkStatus === "connecting" ? "Connecting..." : "Connect Controller"}
          </button>
        ) : (
          <button title="End the connection to the other PC" className="remote-btn-secondary" onClick={disconnectController}>
            <Icon name="x" size={18} />
            Disconnect
          </button>
        )}

        {state.linkStatus === "connected" && (
          <>
            {state.viewStatus !== "viewing" && state.viewStatus !== "blocked" && state.viewStatus !== "resumed" ? (
              <button title="Show the screen of the other PC here"
                className="remote-btn-primary"
                onClick={handleStartView}
                disabled={!selectedTargetId || state.viewStatus === "waiting"}
              >
                <Icon name="play" size={18} />
                {state.viewStatus === "waiting" ? "Waiting for Stream..." : "Start View"}
              </button>
            ) : (
              <button title="Stop showing the screen of the other PC" className="remote-btn-danger" onClick={handleStopView}>
                <Icon name="stop" size={18} />
                Stop View
              </button>
            )}
          </>
        )}

        {/* Status Chips */}
        <div className="remote-status-chips">
          {state.linkStatus === "connecting" && (
            <span className="status-chip chip-connecting">Connecting</span>
          )}
          {state.linkStatus === "revoked" && (
            <span className="status-chip chip-revoked">Revoked</span>
          )}
          {state.viewStatus === "waiting" && (
            <span className="status-chip chip-waiting">Waiting</span>
          )}
          {state.viewStatus === "viewing" && (
            <span className="status-chip chip-viewing">Viewing</span>
          )}
          {state.viewStatus === "blocked" && (
            <span className="status-chip chip-blocked">Blocked</span>
          )}
          {state.viewStatus === "resumed" && (
            <span className="status-chip chip-resumed">Resumed</span>
          )}
          {state.viewStatus === "stopped" && state.linkStatus === "connected" && (
            <span className="status-chip chip-stopped">Stopped</span>
          )}
        </div>
      </div>

      {/* Revocation Alert */}
      {state.linkStatus === "revoked" && (
        <div className="remote-alert-box alert-revoked">
          <Icon name="alert" size={20} />
          <div>
            <strong>Access Terminated:</strong> {state.revokedMessage || "Device access revoked by owner"}
          </div>
        </div>
      )}

      {/* Friendly PERMISSION_DENIED Alert */}
      {state.friendlyError && (
        <div className="remote-alert-box alert-error">
          <Icon name="alert" size={20} />
          <div>
            <strong>Permission Denied:</strong> {state.friendlyError}
          </div>
        </div>
      )}

      {/* Live Screen Viewport */}
      <div className="remote-viewport-container">
        <div className="remote-viewport">
          <canvas
            ref={canvasRef}
            className="remote-stream-img"
            style={{ display: (hasFrame || state.viewStatus === "viewing" || state.viewStatus === "resumed") && state.viewStatus !== "blocked" ? "block" : "none" }}
          />
          {(!hasFrame || state.viewStatus === "stopped" || state.linkStatus !== "connected") && state.viewStatus !== "blocked" && (
            <div className="remote-viewport-placeholder">
              <Icon name="monitor" size={48} />
              <p>
                {state.linkStatus !== "connected"
                  ? "Connect controller to start screen view"
                  : state.viewStatus === "waiting" || state.viewStatus === "viewing" || state.viewStatus === "resumed"
                  ? "Initializing live screen stream..."
                  : "Live stream is stopped"}
              </p>
            </div>
          )}

          {/* Sensitive Window Shield Overlay */}
          {state.viewStatus === "blocked" && (
            <div className="remote-shield-overlay">
              <span className="shield-overlay-icon">🛡️</span>
              <h3>Sensitive Window Protected</h3>
              <p>
                {state.blockedReason || "Target desktop has focused a protected window. Streaming paused."}
              </p>
            </div>
          )}
        </div>
      </div>

      {/* Remote Task Dispatch Section */}
      <div className="remote-task-card">
        <h3>
          <Icon name="bolt" size={18} />
          Dispatch Remote Task
        </h3>
        <p className="remote-task-desc">
          Send a natural language instruction to execute on the target device.
        </p>

        <form onSubmit={handleSendTask} className="remote-task-form">
          <input
            type="text"
            className="remote-task-input"
            placeholder="e.g. open chrome and search today's weather"
            value={taskQuery}
            onChange={(e) => setTaskQuery(e.target.value)}
            disabled={state.linkStatus !== "connected"}
          />
          <div className="remote-task-btn-group">
            <button title="Give this task to ULTRON on the other PC"
              type="submit"
              className="remote-btn-primary"
              disabled={state.linkStatus !== "connected" || !taskQuery.trim()}
            >
              <Icon name="send" size={18} />
              Send Task
            </button>
            <button title="Stop the task on the other PC"
              type="button"
              className="remote-btn-secondary"
              onClick={handleCancelTask}
              disabled={state.linkStatus !== "connected"}
            >
              <Icon name="stop" size={18} />
              Cancel
            </button>
          </div>
        </form>

        {/* High Risk Approval Notice */}
        {state.waitingConfirmation && (
          <div className="waiting-approval-banner">
            <span className="waiting-pulse">⏳</span>
            <span className="waiting-text">Waiting for approval on the laptop</span>
          </div>
        )}

        {/* Task Telemetry Status */}
        {state.taskMessage && !state.waitingConfirmation && (
          <div className={`remote-task-status-row status-${state.taskStatus}`}>
            <span className="status-label">Status:</span>
            <span className="status-message">{state.taskMessage}</span>
          </div>
        )}
      </div>

      {/* Live Laptop Notifications Relay */}
      <div className="remote-task-card" style={{ marginTop: "16px" }}>
        <div className="row between" style={{ marginBottom: "8px" }}>
          <h3 style={{ margin: 0 }}>
            <Icon name="bell" size={18} />
            Live Laptop Notifications
          </h3>
          <div className="row" style={{ gap: "8px" }}>
            {browserAlertPerm === "default" && typeof Notification !== "undefined" && (
              <button title="Let this app show notifications on this device"
                type="button"
                className="remote-btn-secondary"
                onClick={() => void Notification.requestPermission().then((p) => setBrowserAlertPerm(p))}
              >
                Enable Browser Alerts
              </button>
            )}
            {notifications.length > 0 && (
              <button title="Clear this list of notifications" type="button" className="remote-btn-secondary" onClick={() => setNotifications([])}>
                Clear
              </button>
            )}
          </div>
        </div>
        {notifications.length === 0 ? (
          <p className="remote-task-desc" style={{ margin: 0 }}>
            Laptop par aane wale system aur app notifications (Teams, WhatsApp, Chrome, etc.) yahan real-time dikhenge.
          </p>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: "8px", maxHeight: "260px", overflowY: "auto" }}>
            {notifications.map((n) => (
              <div
                key={n.id}
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  gap: "12px",
                  padding: "10px 12px",
                  borderRadius: "10px",
                  background: "rgba(255,255,255,0.04)",
                  border: "1px solid rgba(255,255,255,0.08)",
                }}
              >
                <div style={{ minWidth: 0 }}>
                  <div style={{ fontSize: "0.82rem", fontWeight: 700 }}>
                    {n.app} · {n.title}
                  </div>
                  {n.body && (
                    <div className="muted small" style={{ marginTop: "2px", wordBreak: "break-word" }}>
                      {n.body}
                    </div>
                  )}
                  {n.draft_reply && (
                    <div style={{ marginTop: "4px", fontSize: "0.78rem", color: "#4cc9f0" }}>
                      Suggested Reply: &ldquo;{n.draft_reply}&rdquo;
                    </div>
                  )}
                </div>
                <div className="row" style={{ gap: "6px", flexShrink: 0 }}>
                  {n.draft_reply && (
                    <button title="Put a ready-made reply task for this message in the box"
                      type="button"
                      className="remote-btn-primary"
                      onClick={() =>
                        setTaskQuery(
                          `Open ${n.app}, find message from "${n.title}", and send reply: ${n.draft_reply}`,
                        )
                      }
                    >
                      Use Draft
                    </button>
                  )}
                  <button
                    type="button"
                    className="remote-btn-secondary"
                    onClick={() => setTaskQuery(`Open ${n.app} and handle message from ${n.title}`)}
                    title="Send command for this notification"
                  >
                    Act
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
