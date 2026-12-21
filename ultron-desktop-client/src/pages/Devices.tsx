import { useCallback, useEffect, useRef, useState } from "react";
import { isTauri } from "../lib/tauri";
import {
  approvePairing,
  confirmPairing,
  listActivityLogs,
  listDevices,
  registerDevice,
  revokeDevice,
  startPairing,
  updatePermissions,
  type DeviceActivityLog,
  type DeviceItem,
  type DevicePermissions,
} from "../api/devices";
import {
  deleteDeviceSecret,
  getDeviceSecret,
  getLocalDeviceId,
  setDeviceSecret,
} from "../lib/deviceStorage";
import { StatusPill } from "../components/StatusPill";
import { Icon } from "../components/Icon";
import { useToast } from "../components/Toast";

export function Devices() {
  const toast = useToast();
  const [devices, setDevices] = useState<DeviceItem[]>([]);
  const [activityLogs, setActivityLogs] = useState<DeviceActivityLog[]>([]);
  const [loading, setLoading] = useState(true);
  const [localDeviceId, setLocalDeviceId] = useState("");
  const [localSecret, setLocalSecret] = useState<string | null>(null);

  // Secret modal (strictly shown ONCE upon registration/rotation)
  const [secretModal, setSecretModal] = useState<{
    isOpen: boolean;
    secret: string;
    confirmed: boolean;
  }>({ isOpen: false, secret: "", confirmed: false });
  const [copiedSecret, setCopiedSecret] = useState(false);

  // Pairing state (Target mode)
  const [pairingCode, setPairingCode] = useState<string | null>(null);
  const [pairingExpiresAt, setPairingExpiresAt] = useState<number | null>(null);
  const [remainingSecs, setRemainingSecs] = useState<number>(0);
  const countdownTimer = useRef<number | null>(null);

  // Pairing state (Controller mode)
  const [controllerCodeInput, setControllerCodeInput] = useState("");
  const [controllerPairingMsg, setControllerPairingMsg] = useState("");
  const [controllerSubmitting, setControllerSubmitting] = useState(false);

  // Permission update loading map
  const [permLoading, setPermLoading] = useState<Record<string, boolean>>({});

  const role: "target" | "controller" = isTauri() ? "target" : "controller";
  const platformName = isTauri() ? "windows" : "browser";

  // Load local device identity from secure storage (OS Credential Manager / IndexedDB)
  useEffect(() => {
    void (async () => {
      const devId = await getLocalDeviceId();
      setLocalDeviceId(devId);
      const secret = await getDeviceSecret(devId);
      setLocalSecret(secret);
    })();
  }, []);

  const loadData = useCallback(async () => {
    try {
      setLoading(true);
      const [devList, logList] = await Promise.all([listDevices(), listActivityLogs(50)]);
      setDevices(devList);
      setActivityLogs(logList);
    } catch (err) {
      toast.push("error", `Failed to load devices: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setLoading(false);
    }
  }, [toast]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  // Live countdown timer for pairing code
  useEffect(() => {
    if (pairingExpiresAt) {
      const updateCountdown = () => {
        const left = Math.max(0, Math.floor((pairingExpiresAt - Date.now()) / 1000));
        setRemainingSecs(left);
        if (left <= 0) {
          setPairingCode(null);
          setPairingExpiresAt(null);
          if (countdownTimer.current) window.clearInterval(countdownTimer.current);
        }
      };
      updateCountdown();
      countdownTimer.current = window.setInterval(updateCountdown, 1000);
      return () => {
        if (countdownTimer.current) window.clearInterval(countdownTimer.current);
      };
    }
  }, [pairingExpiresAt]);

  const thisDevice = devices.find((d) => d.device_id === localDeviceId);

  // 1. Device Registration / Secret Rotation
  const handleRegisterThisDevice = async () => {
    try {
      const devName = isTauri() ? "Windows Desktop (Tauri)" : "Web Client (Controller)";
      const registered = await registerDevice(
        {
          device_id: localDeviceId,
          device_name: devName,
          platform: platformName,
          role,
          permissions: { view_screen: false, control: false, files: false },
        },
        localSecret || undefined,
      );

      if (registered.device_secret) {
        await setDeviceSecret(localDeviceId, registered.device_secret);
        setLocalSecret(registered.device_secret);
        setSecretModal({
          isOpen: true,
          secret: registered.device_secret,
          confirmed: false,
        });
        window.dispatchEvent(new CustomEvent("nexus-reconnect"));
        toast.push("info", "Device registered. Save your device secret safely!");
      } else {
        toast.push("info", "Device registration updated.");
      }
      await loadData();
    } catch (err) {
      console.error("handleRegisterThisDevice error:", err);
      toast.push("error", `Registration failed: ${err instanceof Error ? err.message : String(err)}`);
    }
  };

  // 2. Start Pairing (Target only)
  const handleStartPairing = async () => {
    if (!localSecret) {
      toast.push("error", "Target device secret missing. Please register or rotate secret first.");
      return;
    }
    try {
      const res = await startPairing(localDeviceId, localSecret);
      setPairingCode(res.code);
      setPairingExpiresAt(Date.now() + res.expires_in_seconds * 1000);
      toast.push("info", "8-digit pairing code generated (valid for 5 minutes)");
      await loadData();
    } catch (err) {
      toast.push("error", `Failed to generate pairing code: ${err instanceof Error ? err.message : String(err)}`);
    }
  };

  // 3. Confirm Pairing (Controller submits code)
  const handleConfirmPairing = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!controllerCodeInput.trim() || controllerCodeInput.trim().length !== 8) {
      toast.push("error", "Pairing code must be exactly 8 digits");
      return;
    }
    try {
      setControllerSubmitting(true);
      const res = await confirmPairing(localDeviceId, controllerCodeInput.trim());
      setControllerPairingMsg(res.message);
      toast.push("info", "Code verified! Awaiting approval on target device.");
      setControllerCodeInput("");
      await loadData();
    } catch (err) {
      toast.push("error", `Pairing confirmation failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setControllerSubmitting(false);
    }
  };

  // 4. Approve Pairing (Target grants consent)
  const handleApprovePairing = async (controllerDeviceId: string) => {
    if (!localSecret) {
      toast.push("error", "Target secret missing. Cannot approve pairing.");
      return;
    }
    try {
      await approvePairing(controllerDeviceId, localDeviceId, localSecret);
      toast.push("info", "Pairing approved! Multi-device link is now active.");
      await loadData();
    } catch (err) {
      toast.push("error", `Pairing approval failed: ${err instanceof Error ? err.message : String(err)}`);
    }
  };

  // 5. Update Permissions (Target only)
  const handleTogglePermission = async (
    targetDev: DeviceItem,
    permKey: keyof DevicePermissions,
    newVal: boolean,
  ) => {
    if (!localSecret) {
      toast.push("error", "Target device secret required to update permissions.");
      return;
    }
    const current = targetDev.permissions || { view_screen: false, control: false, files: false };
    const nextPerms: DevicePermissions = {
      ...current,
      [permKey]: newVal,
    };
    try {
      setPermLoading((prev) => ({ ...prev, [`${targetDev.id}_${permKey}`]: true }));
      await updatePermissions(targetDev.id, nextPerms, localSecret);
      toast.push("info", `Permission '${permKey}' updated to ${newVal ? "ON" : "OFF"}`);
      await loadData();
    } catch (err) {
      toast.push("error", `Failed to update permission: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setPermLoading((prev) => ({ ...prev, [`${targetDev.id}_${permKey}`]: false }));
    }
  };

  // 6. Revoke Device (Owner only)
  const handleRevoke = async (dev: DeviceItem) => {
    if (!confirm(`Are you sure you want to revoke '${dev.device_name}' (${dev.device_id})?`)) return;
    try {
      await revokeDevice(dev.id);
      if (dev.device_id === localDeviceId) {
        await deleteDeviceSecret(localDeviceId);
        setLocalSecret(null);
      }
      toast.push("info", `Device '${dev.device_name}' revoked.`);
      await loadData();
    } catch (err) {
      toast.push("error", `Revoke failed: ${err instanceof Error ? err.message : String(err)}`);
    }
  };

  const copyToClipboard = (text: string) => {
    void navigator.clipboard.writeText(text);
    setCopiedSecret(true);
    setTimeout(() => setCopiedSecret(false), 2000);
  };

  // Find any pending pairing request targeting this device
  const pendingIncomingPairings = devices.filter(
    (d) => d.role === "controller" && d.status === "pending" && d.paired_connection_id === thisDevice?.id,
  );

  return (
    <div className="devices-page">
      <div className="page-header">
        <div>
          <h2>Device Fleet & Remote Uplink</h2>
          <p className="page-sub">
            Manage multi-device links, configure granular permissions, and view real-time security audit events.
          </p>
        </div>
        <button className="ghost" onClick={loadData} disabled={loading} title="Refresh device fleet">
          <Icon name="refresh" size={15} /> Refresh
        </button>
      </div>

      {/* ============================================================ */}
      {/* 1. THIS DEVICE CARD                                          */}
      {/* ============================================================ */}
      <section className="device-card-this">
        <div className="this-device-header">
          <div className="this-device-info">
            <span className="platform-tag">
              <Icon name={isTauri() ? "monitor" : "sliders"} size={16} />
              {isTauri() ? "Desktop Target" : "Browser Controller"}
            </span>
            <h3>{thisDevice?.device_name || (isTauri() ? "This Windows Workstation" : "This Web Browser")}</h3>
            <span className="mono-badge">ID: {localDeviceId || "Generating..."}</span>
          </div>
          <div className="this-device-actions">
            {thisDevice ? (
              <div className="registered-badge-box">
                <StatusPill label={thisDevice.status.toUpperCase()} tone={thisDevice.status === "active" ? "ok" : "warn"} />
                <button className="ghost sm" onClick={handleRegisterThisDevice} title="Rotate cryptographic device secret">
                  Rotate Secret
                </button>
              </div>
            ) : (
              <button title="Add this PC to your trusted devices" className="btn-primary" onClick={handleRegisterThisDevice} disabled={!localDeviceId}>
                Register This Device
              </button>
            )}
          </div>
        </div>

        {/* ============================================================ */}
        {/* 2. PAIRING INTERFACE                                         */}
        {/* ============================================================ */}
        <div className="pairing-box">
          {role === "target" ? (
            <div className="target-pairing-controls">
              <h4>Pair with a Remote Controller</h4>
              <p className="hint">
                Generate an 8-digit HMAC single-use code to link a remote controller device (e.g. your phone or tablet).
              </p>
              {pairingCode ? (
                <div className="code-display-card">
                  <div className="code-display-value">
                    {pairingCode.slice(0, 4)} {pairingCode.slice(4)}
                  </div>
                  <div className="code-countdown">
                    ⏱ Expires in: {Math.floor(remainingSecs / 60)}:{(remainingSecs % 60).toString().padStart(2, "0")}
                  </div>
                  <span className="code-instruction">Enter this 8-digit code on your remote controller device now.</span>
                </div>
              ) : (
                <button
                  className="btn-primary"
                  onClick={handleStartPairing}
                  disabled={!thisDevice || !localSecret}
                  title={!localSecret ? "Register device first to obtain secret" : "Generate pairing code"}
                >
                  Generate Pairing Code
                </button>
              )}

              {/* Incoming Pending Approvals on Target */}
              {pendingIncomingPairings.length > 0 && (
                <div className="pending-approvals-box">
                  <h5>Incoming Pairing Requests</h5>
                  {pendingIncomingPairings.map((cDev) => (
                    <div key={cDev.id} className="approval-row">
                      <div>
                        <strong>{cDev.device_name}</strong> ({cDev.platform})
                        <div className="small-mono">Controller ID: {cDev.device_id}</div>
                      </div>
                      <button title="Allow this device to connect" className="btn-primary sm" onClick={() => handleApprovePairing(cDev.device_id)}>
                        Approve Connection
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>
          ) : (
            <div className="controller-pairing-controls">
              <h4>Pair with Target Workstation</h4>
              <p className="hint">Enter the 8-digit code displayed on your target workstation to establish link.</p>
              <form onSubmit={handleConfirmPairing} className="pairing-form">
                <input
                  type="text"
                  maxLength={8}
                  placeholder="8-digit code (e.g. 12345678)"
                  value={controllerCodeInput}
                  onChange={(e) => setControllerCodeInput(e.target.value.replace(/\D/g, ""))}
                  className="code-input"
                />
                <button title="Link this device to the other PC with the code" type="submit" className="btn-primary" disabled={controllerSubmitting || controllerCodeInput.length !== 8}>
                  {controllerSubmitting ? "Verifying..." : "Link to Target"}
                </button>
              </form>
              {controllerPairingMsg && <div className="pairing-status-msg">{controllerPairingMsg}</div>}
            </div>
          )}
        </div>

        {/* ============================================================ */}
        {/* 3. TARGET PERMISSIONS SWITCHES WITH EXPLICIT WARNING         */}
        {/* ============================================================ */}
        {thisDevice && thisDevice.role === "target" && (
          <div className="permissions-settings-card">
            <h4>Remote Controller Permissions</h4>
            <div className="permission-warning-banner">
              <span className="warning-icon">⚠️</span>
              <p>
                <strong>Security Rule:</strong> Control ON = the other device can use your mouse and keyboard
                (including a terminal). The Files switch only blocks file actions the assistant plans.
              </p>
            </div>

            <div className="perm-switches-grid">
              <label className="perm-toggle-row">
                <input
                  type="checkbox"
                  checked={thisDevice.permissions?.view_screen ?? false}
                  disabled={permLoading[`${thisDevice.id}_view_screen`]}
                  onChange={(e) => handleTogglePermission(thisDevice, "view_screen", e.target.checked)}
                />
                <div className="perm-text">
                  <span className="perm-title">View Screen</span>
                  <span className="perm-desc">Allows paired controller to stream live desktop display</span>
                </div>
              </label>

              <label className="perm-toggle-row">
                <input
                  type="checkbox"
                  checked={thisDevice.permissions?.control ?? false}
                  disabled={permLoading[`${thisDevice.id}_control`]}
                  onChange={(e) => handleTogglePermission(thisDevice, "control", e.target.checked)}
                />
                <div className="perm-text">
                  <span className="perm-title">Remote Control</span>
                  <span className="perm-desc">Allows paired controller to send interactive mouse & keyboard inputs</span>
                </div>
              </label>

              <label className="perm-toggle-row">
                <input
                  type="checkbox"
                  checked={thisDevice.permissions?.files ?? false}
                  disabled={permLoading[`${thisDevice.id}_files`]}
                  onChange={(e) => handleTogglePermission(thisDevice, "files", e.target.checked)}
                />
                <div className="perm-text">
                  <span className="perm-title">File Operations</span>
                  <span className="perm-desc">Allows planned assistant actions for reading and modifying files</span>
                </div>
              </label>
            </div>
          </div>
        )}
      </section>

      {/* ============================================================ */}
      {/* 4. DEVICE LIST TABLE                                         */}
      {/* ============================================================ */}
      <section className="devices-table-section">
        <h3>Registered Device Fleet</h3>
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Device</th>
                <th>Platform</th>
                <th>Role</th>
                <th>Status</th>
                <th>Presence</th>
                <th>Last Seen</th>
                <th style={{ textAlign: "right" }}>Actions</th>
              </tr>
            </thead>
            <tbody>
              {devices.length === 0 ? (
                <tr>
                  <td colSpan={7} className="empty-cell">
                    No devices registered yet. Click &apos;Register This Device&apos; above.
                  </td>
                </tr>
              ) : (
                devices.map((d) => (
                  <tr key={d.id} className={d.device_id === localDeviceId ? "highlight-row" : ""}>
                    <td>
                      <strong>{d.device_name}</strong>
                      {d.device_id === localDeviceId && <span className="pill-tag">THIS DEVICE</span>}
                      <div className="mono-sub">{d.device_id}</div>
                    </td>
                    <td>
                      <span className="platform-cell">
                        <Icon name={d.platform.toLowerCase().includes("win") ? "monitor" : "sliders"} size={14} />
                        {d.platform}
                      </span>
                    </td>
                    <td>
                      <span className={`role-badge ${d.role}`}>{d.role.toUpperCase()}</span>
                    </td>
                    <td>
                      <StatusPill
                        label={d.status}
                        tone={d.status === "active" ? "ok" : d.status === "pending" ? "warn" : "bad"}
                      />
                    </td>
                    <td>
                      <span className={`online-indicator ${d.online ? "online" : "offline"}`}>
                        <span className="indicator-dot" />
                        {d.online ? "Online" : "Offline"}
                      </span>
                    </td>
                    <td>
                      {d.last_seen_at ? new Date(d.last_seen_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "Never"}
                    </td>
                    <td style={{ textAlign: "right" }}>
                      {d.status !== "revoked" && (
                        <button className="ghost danger sm" onClick={() => handleRevoke(d)} title="Revoke connection">
                          <Icon name="trash" size={13} /> Revoke
                        </button>
                      )}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </section>

      {/* ============================================================ */}
      {/* 5. USER SECURITY ACTIVITY AUDIT TABLE                        */}
      {/* ============================================================ */}
      <section className="audit-table-section">
        <div className="section-head">
          <h3>Security Activity Audit Log</h3>
          <span className="count-tag">{activityLogs.length} events</span>
        </div>
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Timestamp</th>
                <th>Action</th>
                <th>Risk</th>
                <th>Details</th>
              </tr>
            </thead>
            <tbody>
              {activityLogs.length === 0 ? (
                <tr>
                  <td colSpan={4} className="empty-cell">No security audit records recorded yet.</td>
                </tr>
              ) : (
                activityLogs.map((log) => (
                  <tr key={log.id}>
                    <td className="timestamp-cell">
                      {new Date(log.created_at).toLocaleString([], {
                        month: "short",
                        day: "numeric",
                        hour: "2-digit",
                        minute: "2-digit",
                        second: "2-digit",
                      })}
                    </td>
                    <td>
                      <code className="action-code">{log.action}</code>
                    </td>
                    <td>
                      <span className={`risk-tag ${log.risk}`}>{log.risk.toUpperCase()}</span>
                    </td>
                    <td className="detail-cell">{log.detail}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </section>

      {/* ============================================================ */}
      {/* 6. ONE-TIME SECRET DISPLAY MODAL                             */}
      {/* ============================================================ */}
      {secretModal.isOpen && (
        <div className="modal-backdrop">
          <div className="secret-dialog">
            <div className="dialog-head">
              <Icon name="shield" size={24} />
              <h3>Save Your Device Secret</h3>
            </div>
            <p className="dialog-warning">
              This cryptographic secret is shown <strong>ONLY ONCE</strong> and will never be displayed again.
              In desktop mode, it is safely stored in the <strong>Windows Credential Manager</strong>.
            </p>
            <div className="secret-key-display">
              <code>{secretModal.secret}</code>
              <button
                className="ghost icon-btn"
                onClick={() => copyToClipboard(secretModal.secret)}
                title="Copy secret"
              >
                <Icon name={copiedSecret ? "check" : "copy"} size={16} />
                <span>{copiedSecret ? "Copied!" : "Copy"}</span>
              </button>
            </div>
            <label className="confirm-checkbox">
              <input
                type="checkbox"
                checked={secretModal.confirmed}
                onChange={(e) => setSecretModal((prev) => ({ ...prev, confirmed: e.target.checked }))}
              />
              <span>I have safely saved this device secret.</span>
            </label>
            <div className="dialog-actions">
              <button title="Close this window. The secret is not shown again"
                className="btn-primary"
                disabled={!secretModal.confirmed}
                onClick={() => setSecretModal({ isOpen: false, secret: "", confirmed: false })}
              >
                I Saved It
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
