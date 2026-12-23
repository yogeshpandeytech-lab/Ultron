import { Suspense, useEffect, useState } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "../AuthContext";
import { useNexus } from "../hooks/NexusProvider";
import { StatusPill, type Tone } from "./StatusPill";
import { Icon, type IconName } from "./Icon";
import { getVaultStatus, lockVault } from "../api/contacts";
import { VaultUnlockModal } from "./VaultUnlockModal";
import { PresenceWatcher } from "./PresenceWatcher";
import { TaskPromptModal } from "./TaskPromptModal";
import { BRAND } from "../lib/brand";
import { ErrorBoundary } from "./ErrorBoundary";
import { ReviewBell } from "./ReviewBell";

const NAV: { to: string; label: string; icon: IconName; admin?: boolean }[] = [
  { to: "/", label: "Home", icon: "home" },
  { to: "/chat", label: "Chat", icon: "chat" },
  { to: "/console", label: "Voice & Tasks", icon: "bolt" },
  { to: "/tasks", label: "Tasks & Routines", icon: "check" },
  { to: "/devices", label: "Devices", icon: "monitor" },
  { to: "/remote", label: "Remote View", icon: "eye" },
  { to: "/contacts", label: "Contacts", icon: "users", admin: true },
  { to: "/files", label: "My Files", icon: "book", admin: true },
  { to: "/inbox", label: "Inbox & Tasks", icon: "mail", admin: true },
  { to: "/owner", label: "Owner Settings", icon: "shield", admin: true },
  { to: "/settings", label: "Settings", icon: "sliders" },
];

export function Layout() {
  const { user, signOut } = useAuth();
  const nexus = useNexus();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const tone: Tone = nexus.link === "open" ? "ok" : nexus.link === "connecting" ? "warn" : "bad";
  const [isVaultUnlocked, setIsVaultUnlocked] = useState(false);
  const [unlockModalOpen, setUnlockModalOpen] = useState(false);

  useEffect(() => {
    if (user?.role === "admin") {
      void getVaultStatus().then((s) => setIsVaultUnlocked(s.is_unlocked)).catch(() => {});
    }
  }, [user]);

  useEffect(() => {
    const handler = () => {
      setIsVaultUnlocked(false);
      setUnlockModalOpen(true);
    };
    window.addEventListener("vault-locked", handler);
    return () => window.removeEventListener("vault-locked", handler);
  }, []);

  useEffect(() => {
    const onNav = (ev: Event) => {
      const route = (ev as CustomEvent<{ route?: string }>).detail?.route;
      if (route) navigate(route);
    };
    window.addEventListener("ultron-navigate", onNav);
    return () => window.removeEventListener("ultron-navigate", onNav);
  }, [navigate]);

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">
          <img
            src="/ultron-icon.svg"
            alt="ULTRON"
            className="brand-emblem"
            width={28}
            height={28}
          />
          <div className="brand-wordmark">
            <span className="brand-text">{BRAND.appName}</span>
            <span className="brand-tag">OS CORE</span>
          </div>
        </div>
        <nav>
          {NAV.filter((n) => !n.admin || user?.role === "admin").map((n) => (
            <NavLink key={n.to} to={n.to} end={n.to === "/"} title={n.label}>
              <Icon name={n.icon} />
              <span>{n.label}</span>
            </NavLink>
          ))}
        </nav>
        <div className="sidebar-foot">
          <StatusPill label={`Core ${nexus.link}`} tone={tone} title={nexus.linkError} />
          {nexus.task.status === "running" && <StatusPill label="Task running" tone="warn" />}
          <div className="who" title={user?.email}>{user?.name}</div>
          <button title="Sign out of ULTRON on this PC and go to the login page"
            className="ghost icon-btn"
            onClick={async () => {
              await signOut();
              navigate("/login", { replace: true });
            }}
          >
            <Icon name="logout" /> <span>Sign out</span>
          </button>
        </div>
      </aside>
      <main className="content">
        <header className="app-header">
          <div className="app-header-left">
            {nexus.task.status === "running" && (
              <span className="task-indicator">⚡ Task in progress: {nexus.task.step || nexus.task.goal}</span>
            )}
            {nexus.task.status === "stopped" && (
              <span className="task-indicator stopped">⏹ Automation Stopped</span>
            )}
            {nexus.contactQuestion && (
              <span className="task-indicator contact-question" role="alert">
                👤 {nexus.contactQuestion.question}{" "}
                <button type="button" className="primary" onClick={() => nexus.answerContactQuestion(true)}>
                  Save
                </button>{" "}
                <button type="button" className="ghost" onClick={() => nexus.answerContactQuestion(false)}>
                  Skip
                </button>
              </span>
            )}
          </div>
          <div className="app-header-right" style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <ReviewBell />
            {user?.role === "admin" && (
              <button
                className="ghost"
                style={{
                  padding: "4px 10px",
                  fontSize: "12px",
                  display: "inline-flex",
                  alignItems: "center",
                  gap: 6,
                  borderColor: isVaultUnlocked ? "var(--ok)" : "var(--line-solid)",
                  color: isVaultUnlocked ? "var(--ok)" : "var(--muted)",
                }}
                onClick={async () => {
                  if (isVaultUnlocked) {
                    await lockVault();
                    setIsVaultUnlocked(false);
                    window.dispatchEvent(new CustomEvent("vault-state-changed", { detail: { is_unlocked: false } }));
                  } else {
                    setUnlockModalOpen(true);
                  }
                }}
                title={
                  isVaultUnlocked
                    ? "Memory Vault is Unlocked (Encrypted personal memory: contacts and notes accessible; key lives in server RAM and is wiped after 30 minutes idle). Click to lock."
                    : "Memory Vault is Locked (Encrypted personal memory: contacts and notes protected; key lives in server RAM and is wiped after 30 minutes idle). Click to unlock with master passphrase."
                }
              >
                <Icon name={isVaultUnlocked ? "unlock" : "lock"} size={14} />
                <span>{isVaultUnlocked ? "Vault Unlocked" : "Vault Locked"}</span>
              </button>
            )}
            <button
              className="btn-emergency-stop"
              onClick={() => void nexus.abortTask()}
              title="Emergency Stop (Esc x 3 / Ctrl+Alt+Shift+K)"
            >
              <span className="stop-icon">⏹</span> STOP
            </button>
          </div>
        </header>
        {nexus.viewerState.active && (
          <div className={`remote-view-banner ${nexus.viewerState.blocked ? "paused" : ""}`}>
            <div className="remote-view-banner-content">
              {nexus.viewerState.blocked ? (
                <>
                  <span className="banner-pulse-icon">⚠️</span>
                  <span>Sensitive window, view paused {nexus.viewerState.blockedReason ? `(${nexus.viewerState.blockedReason})` : ""}</span>
                </>
              ) : (
                <>
                  <span className="banner-pulse-icon live">●</span>
                  <span>Your screen is being viewed by <strong>{nexus.viewerState.viewerName}</strong></span>
                </>
              )}
            </div>
            <button className="banner-stop-btn" onClick={nexus.stopRemoteViewing} title="Stop Screen Sharing">
              Stop Viewing
            </button>
          </div>
        )}
        <div className="page-body">
          <ErrorBoundary key={pathname}>
          <Suspense fallback={<div className="muted" role="status">Loading…</div>}>
            <Outlet />
          </Suspense>
        </ErrorBoundary>
        </div>
      </main>

      <PresenceWatcher />
      <TaskPromptModal />

      <VaultUnlockModal
        isOpen={unlockModalOpen}
        onClose={() => setUnlockModalOpen(false)}
        onSuccess={() => {
          setIsVaultUnlocked(true);
          window.dispatchEvent(new CustomEvent("vault-state-changed", { detail: { is_unlocked: true } }));
        }}
      />
    </div>
  );
}
