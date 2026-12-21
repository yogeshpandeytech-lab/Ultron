import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { forgotPassword } from "../api/auth";
import { errorMessage } from "../api/client";

export function ForgotPassword() {
  const [email, setEmail] = useState("");
  const [msg, setMsg] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError("");
    setMsg("");
    setBusy(true);
    try {
      setMsg(await forgotPassword(email.trim()));
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="auth-wrap">
      <form className="card auth" onSubmit={submit}>
        <h1>Reset password</h1>
        <label>
          Email
          <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required autoFocus />
        </label>
        {msg && <div className="ok">{msg}</div>}
        {error && <div className="alert">{error}</div>}
        <button title="Email yourself a link to set a new password" className="primary" disabled={busy}>
          {busy ? "Sending..." : "Send reset link"}
        </button>
        <Link to="/login" className="small">
          Back to sign in
        </Link>
      </form>
    </div>
  );
}
