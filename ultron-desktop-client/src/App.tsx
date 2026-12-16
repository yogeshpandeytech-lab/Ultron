import { useEffect, useState, type ReactNode } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { AuthProvider, useAuth } from "./AuthContext";
import { NexusProvider } from "./hooks/NexusProvider";
import { ChatProvider } from "./hooks/useChat";
import { Layout } from "./components/Layout";
import { Login } from "./pages/Login";
import { ForgotPassword } from "./pages/ForgotPassword";
import { ResetPassword } from "./pages/ResetPassword";
import { Home } from "./pages/Home";
import { Chat } from "./pages/Chat";
import { Knowledge } from "./pages/Knowledge";
import { Inbox } from "./pages/Inbox";
import { Contacts } from "./pages/Contacts";
import { ToastProvider } from "./components/Toast";
import { applyTheme, getTheme } from "./lib/theme";
import { Console } from "./pages/Console";
import { Tasks } from "./pages/Tasks";
import { Settings } from "./pages/Settings";
import { Admin } from "./pages/Admin";
import { Devices } from "./pages/Devices";
import { Remote } from "./pages/Remote";
import { Widget } from "./pages/Widget";
import { SpotlightBar } from "./components/SpotlightBar";
import { windowLabel } from "./lib/tauri";

/** Guards authenticated routes and activates the persistent Nexus WebSocket uplink. */
function RequireAuth({ children }: { children: ReactNode }) {
  const { user } = useAuth();
  if (!user) return <Navigate to="/login" replace />;
  // Both realtime sockets (/ws/nexus and /ws/chat) live for as long as the user is signed in.
  return (
    <NexusProvider>
      <ChatProvider>{children}</ChatProvider>
    </NexusProvider>
  );
}

/** Restricts privileged routes to operators possessing Role 4 (Admin / Owner clearance). */
function RequireAdmin({ children }: { children: ReactNode }) {
  const { user } = useAuth();
  return user?.role === "admin" ? <>{children}</> : <Navigate to="/" replace />;
}

/** Root Application Component: configures window-label routing, auth contexts, and routes. */
export default function App() {
  const [label, setLabel] = useState<string | null>(null);
  useEffect(() => {
    applyTheme(getTheme());
    void windowLabel().then(setLabel);
  }, []);

  if (label === null) return null;
  if (label === "nexus-widget") return <Widget />;

  return (
    <ToastProvider>
    <AuthProvider>
      <BrowserRouter>
        <SpotlightBar />
        <Routes>
          <Route path="/login" element={<Login />} />
          <Route path="/forgot-password" element={<ForgotPassword />} />
          <Route path="/reset-password" element={<ResetPassword />} />
          <Route
            element={
              <RequireAuth>
                <Layout />
              </RequireAuth>
            }
          >
            <Route path="/" element={<Home />} />
            <Route path="/chat" element={<Chat />} />
            <Route path="/console" element={<Console />} />
            <Route path="/tasks" element={<Tasks />} />
            <Route path="/devices" element={<Devices />} />
            <Route path="/remote" element={<Remote />} />
            <Route path="/settings" element={<Settings />} />
            <Route path="/contacts" element={<RequireAdmin><Contacts /></RequireAdmin>} />
            <Route path="/files" element={<RequireAdmin><Knowledge /></RequireAdmin>} />
            <Route path="/inbox" element={<RequireAdmin><Inbox /></RequireAdmin>} />
            <Route path="/owner" element={<RequireAdmin><Admin /></RequireAdmin>} />
            {/* Backward-compatible redirects */}
            <Route path="/knowledge" element={<Navigate to="/files" replace />} />
            <Route path="/leads" element={<Navigate to="/inbox" replace />} />
            <Route path="/admin" element={<Navigate to="/owner" replace />} />
          </Route>
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </BrowserRouter>
    </AuthProvider>
    </ToastProvider>
  );
}
