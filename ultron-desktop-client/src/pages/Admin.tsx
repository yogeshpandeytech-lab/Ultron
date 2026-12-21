import { useCallback, useEffect, useState } from "react";
import { FEATURE_NAMES, getUserFeatures, listFeatures, listUsers, setApproved, setUserFeature, toggleFeature, type GlobalFeature } from "../api/admin";
import { type UserProfile } from "../api/auth";
import { fetchUserChats, type HistoryItem } from "../api/chat";
import { cleanDisplayText } from "../lib/text";
import { errorMessage } from "../api/client";
import { useToast } from "../components/Toast";
import { BRAND } from "../lib/brand";

// Tab navigation options for the Owner/Admin dashboard
type Tab = "users" | "features" | "logs";
type FeatureMap = Record<number, Record<string, boolean>>;

/**
 * UsersTab: Displays the single-owner sovereign clearance status and allows
 * toggling user approval and granular feature flags (e.g. nexus.chat, nexus.realtime).
 */
function UsersTab({ users, features, reload }: { users: UserProfile[]; features: FeatureMap; reload: () => Promise<void> }) {
  const toast = useToast();

  // Helper to execute admin actions with toast feedback and refresh
  const act = async (fn: () => Promise<void>, ok: string) => {
    try {
      await fn();
      toast.push("ok", ok);
      await reload();
    } catch (e) {
      toast.push("error", errorMessage(e));
    }
  };

  return (
    <>
      <div className="card" style={{ background: "rgba(59, 130, 246, 0.08)", border: "1px solid rgba(59, 130, 246, 0.25)" }}>
        <h3 style={{ margin: 0, display: "flex", alignItems: "center", gap: 8 }}>
          <span>🛡️</span> Single-Owner Sovereign Mode Active
        </h3>
        <p className="muted small" style={{ marginTop: 6, marginBottom: 0 }}>
          {BRAND.appName} is strictly bound to the sovereign owner account (Role 4: Admin/Owner). Public and self-registration of additional accounts is locked to protect personal data and memory vault security. Manage existing accounts and feature clearances below.
        </p>
      </div>

      <div className="card table-wrap">
        <table>
          <thead>
            <tr><th>User</th><th>Approved</th>{FEATURE_NAMES.map((f) => <th key={f}>{f}</th>)}</tr>
          </thead>
          <tbody>
            {users.map((u) => (
              <tr key={u.id}>
                <td>{u.name || u.email}<div className="muted small">{u.email} {u.role === 4 ? "(admin)" : ""}</div></td>
                <td><input type="checkbox" checked={!u.is_guest} onChange={(e) => void act(() => setApproved(u.id, e.target.checked), "Approval updated")} /></td>
                {FEATURE_NAMES.map((f) => (
                  <td key={f}>
                    <input type="checkbox" checked={features[u.id]?.[f] ?? false} onChange={(e) => void act(() => setUserFeature(u.id, f, e.target.checked), "Feature updated")} />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

function FeaturesTab() {
  const toast = useToast();
  const [list, setList] = useState<GlobalFeature[]>([]);
  const load = useCallback(async () => {
    try {
      setList(await listFeatures());
    } catch (e) {
      toast.push("error", errorMessage(e));
    }
  }, [toast]);
  useEffect(() => { void load(); }, [load]);
  return (
    <div className="card">
      <h3>Global features</h3>
      <p className="muted small">Turning a feature off here disables it for everyone.</p>
      {list.map((f) => (
        <label key={f.feature_id} className="check feature-row">
          <input
            type="checkbox"
            checked={f.is_active}
            onChange={(e) => void toggleFeature(f.feature_id, e.target.checked).then(load).catch((err) => toast.push("error", errorMessage(err)))}
          />
          {f.feature_name}
        </label>
      ))}
    </div>
  );
}

function LogsTab({ users }: { users: UserProfile[] }) {
  const toast = useToast();
  const today = new Date().toISOString().slice(0, 10);
  const [userId, setUserId] = useState<number | "">("");
  const [from, setFrom] = useState(today);
  const [to, setTo] = useState(today);
  const [items, setItems] = useState<HistoryItem[] | null>(null);

  const run = async () => {
    if (userId === "") return;
    try {
      const page = await fetchUserChats(userId, from, to);
      setItems([...page.items].sort((a, b) => a.sended_at.localeCompare(b.sended_at)));
    } catch (e) {
      toast.push("error", errorMessage(e, "Could not load chat logs"));
    }
  };

  return (
    <div className="card">
      <h3>Chat logs</h3>
      <div className="row wrap">
        <select value={userId} onChange={(e) => setUserId(e.target.value ? Number(e.target.value) : "")}>
          <option value="">Choose a user</option>
          {users.map((u) => <option key={u.id} value={u.id}>{u.name || u.email}</option>)}
        </select>
        <input type="date" value={from} onChange={(e) => setFrom(e.target.value)} />
        <input type="date" value={to} onChange={(e) => setTo(e.target.value)} />
        <button title="Load the data of this user" className="primary" onClick={() => void run()} disabled={userId === ""}>Load</button>
      </div>
      {items && items.length === 0 && <p className="muted">No messages in this range.</p>}
      {items?.map((m) => (
        <div key={m.id} className={`log-msg ${m.sender_chatRole_id === 2 ? "u" : "b"}`}>
          <span className="muted small">{new Date(m.sended_at).toLocaleString()} · {m.sender_chatRole_id === 2 ? "User" : "Bot"}</span>
          <p>{cleanDisplayText(m.msg)}</p>
        </div>
      ))}
    </div>
  );
}

export function Admin() {
  const [tab, setTab] = useState<Tab>("users");
  const [users, setUsers] = useState<UserProfile[]>([]);
  const [features, setFeatures] = useState<FeatureMap>({});
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    setError("");
    try {
      const list = await listUsers();
      setUsers(list);
      const entries = await Promise.all(
        list.map(async (u) => {
          const f = await getUserFeatures(u.id).catch(() => []);
          return [u.id, Object.fromEntries(f.map((x) => [x.feature_name, x.is_active]))] as const;
        }),
      );
      setFeatures(Object.fromEntries(entries));
    } catch (e) {
      setError(errorMessage(e, "Could not load users"));
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  return (
    <section className="page">
      <header className="page-head">
        <h2>Owner Settings</h2>
        <button title="Load the list again from the server" className="ghost" onClick={() => void load()}>Refresh</button>
      </header>
      <div className="tabs">
        {(["users", "features", "logs"] as Tab[]).map((t) => (
          <button title="Open this section" key={t} className={tab === t ? "active" : ""} onClick={() => setTab(t)}>
            {t === "users" ? "Users" : t === "features" ? "Features" : "Chat logs"}
          </button>
        ))}
      </div>
      {error && <div className="alert">{error}</div>}
      {tab === "users" && <UsersTab users={users} features={features} reload={load} />}
      {tab === "features" && <FeaturesTab />}
      {tab === "logs" && <LogsTab users={users} />}
    </section>
  );
}
