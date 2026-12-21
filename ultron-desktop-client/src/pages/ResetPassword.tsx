import { useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { resetPassword } from "../api/auth";
import { errorMessage } from "../api/client";

export function ResetPassword() {
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const [password, setPassword] = useState("");
  const [msg, setMsg] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError("");
    setBusy(true);
    try {
      setMsg(await resetPassword(token, password));
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="auth-wrap">
      <form className="card auth" onSubmit={submit}>
        <h1>New password</h1>
        {!token && <div className="alert">This link has no token. Open the link from your email.</div>}
        <label>
          New password
          <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} minLength={8} required />
        </label>
        <p className="muted small">At least 8 characters, with upper and lower case letters, a digit and a symbol.</p>
        {msg && <div className="ok">{msg}</div>}
        {error && <div className="alert">{error}</div>}
        <button title="Save your new password" className="primary" disabled={busy || !token}>
          {busy ? "Saving..." : "Set password"}
        </button>
        <Link to="/login" className="small">
          Back to sign in
        </Link>
      </form>
    </div>
  );
}
