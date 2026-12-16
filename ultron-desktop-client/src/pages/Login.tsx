import { useEffect, useState, type FormEvent } from "react";
import { Link, Navigate, useNavigate } from "react-router-dom";
import { useAuth } from "../AuthContext";
import { errorMessage } from "../api/client";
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
      setError(errorMessage(err, "Login failed"));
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
        <button className="primary" disabled={busy}>
          {busy ? "Signing in..." : "Sign in"}
        </button>
        <Link to="/forgot-password" className="small">
          Forgot password?
        </Link>
      </form>
    </div>
  );
}
