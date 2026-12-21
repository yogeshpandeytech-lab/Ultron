import { useEffect, useState, type FormEvent } from "react";
import { Link, Navigate, useNavigate } from "react-router-dom";
import { useAuth } from "../AuthContext";
import axios from "axios";
import { errorMessage } from "../api/client";
import { CONFIG } from "../config";
import { BRAND } from "../lib/brand";
import {
  forgetRememberedLogin,
  getRememberedLogin,
  rememberLogin,
} from "../lib/authCredentials";

/** Login Page: Authenticates the sovereign owner and issues JWT Access & Refresh tokens. */
export function Login() {
  const { user, signIn } = useAuth();
  const navigate = useNavigate();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [remember, setRemember] = useState(true);

  useEffect(() => {
    let active = true;
    getRememberedLogin().then((saved) => {
      if (!active || !saved) return;
      setEmail(saved.email);
      setPassword(saved.password);
    });
    return () => {
      active = false;
    };
  }, []);

  if (user) return <Navigate to="/" replace />;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError("");
    setBusy(true);
    try {
      await signIn(email.trim(), password);
      if (remember) {
        await rememberLogin(email.trim(), password);
      } else {
        await forgetRememberedLogin();
      }
      navigate("/", { replace: true });
    } catch (err) {
      // 404/405 on the sign-in address means another program (not ULTRON) answers on that port.
      const wrongServer = axios.isAxiosError(err) && [404, 405].includes(err.response?.status ?? 0);
      setError(
        wrongServer
          ? `${CONFIG.API_BASE_URL} is not the ULTRON backend (another program uses this port). Start ULTRON's backend, or set VITE_NEXUS_BRIDGE_URL in .env to its port and restart npm run dev.`
          : errorMessage(err, "Login failed"),
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="auth-wrap">
      <form className="card auth" onSubmit={submit}>
        <h1>{BRAND.appName}</h1>
        <p className="muted">{BRAND.tagline}</p>
        <label>
          Email
          <input type="email" name="username" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} required autoFocus />
        </label>
        <label>
          Password
          <input type="password" name="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
        </label>
        <label className="remember-login">
          <input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} />
          Remember password
        </label>
        {error && <div className="alert">{error}</div>}
        <button title="Sign in to ULTRON" className="primary" disabled={busy}>
          {busy ? "Signing in..." : "Sign in"}
        </button>
        <Link to="/forgot-password" className="small">
          Forgot password?
        </Link>
      </form>
    </div>
  );
}
