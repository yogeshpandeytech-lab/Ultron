import { useCallback, useEffect, useState } from "react";
import { errorMessage } from "../api/client";
import { getGoogleStatus, googleSignOut, saveGoogleClient, startGoogleSignIn, type GoogleStatus } from "../api/google";
import { isTauri, openExternal } from "../lib/tauri";
import { useToast } from "./Toast";

/** Settings > Google account: one sign-in lets ULTRON use Gmail, Calendar, Drive, Docs, Sheets,
 *  Contacts and Tasks. Step 1 saves the owner's OAuth client, step 2 opens Google's sign-in. */
export function GoogleAccountCard() {
  const toast = useToast();
  const [status, setStatus] = useState<GoogleStatus | null>(null);
  const [clientJson, setClientJson] = useState("");
  const [clientId, setClientId] = useState("");
  const [clientSecret, setClientSecret] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    void getGoogleStatus()
      .then(setStatus)
      .catch((err) => toast.push("error", errorMessage(err)));
  }, [toast]);

  useEffect(load, [load]);

  // The sign-in tab tells us when it is done; also look again when the owner comes back to the app.
  useEffect(() => {
    const onMessage = (e: MessageEvent) => {
      if ((e.data as { type?: string } | null)?.type === "ultron-google-connected") load();
    };
    window.addEventListener("message", onMessage);
    window.addEventListener("focus", load);
    return () => {
      window.removeEventListener("message", onMessage);
      window.removeEventListener("focus", load);
    };
  }, [load]);

  const saveClient = async () => {
    setBusy(true);
    try {
      const next = await saveGoogleClient(
        clientJson.trim() ? { client_json: clientJson } : { client_id: clientId, client_secret: clientSecret },
      );
      setStatus(next);
      setClientJson("");
      setClientSecret("");
      toast.push("ok", "Google client saved (encrypted). Now click Connect Google.");
    } catch (err) {
      toast.push("error", errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const connect = async () => {
    setBusy(true);
    try {
      const url = await startGoogleSignIn();
      if (isTauri()) await openExternal(url);
      else window.open(url, "_blank", "noopener,width=560,height=720");
      toast.push("info", "Sign in to Google in the browser, then come back here.");
    } catch (err) {
      toast.push("error", errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const disconnect = async () => {
    setBusy(true);
    try {
      setStatus(await googleSignOut());
      toast.push("info", "Google disconnected.");
    } catch (err) {
      toast.push("error", errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="card">
      <h3>Google account</h3>
      <p className="muted small">
        One sign-in lets ULTRON read your Gmail (it checks for new mail every 3 minutes), see and add calendar
        events, find Drive files, read Docs and Sheets, look up Contacts and use Google Tasks. Sending a mail or
        changing your calendar always asks you first. Tokens are kept encrypted on this laptop.
      </p>

      {status?.connected ? (
        <>
          <div className="row between wrap" style={{ gap: "12px" }}>
            <span>
              Connected as <strong>{status.email || "your Google account"}</strong>
            </span>
            <button type="button" className="btn" disabled={busy} onClick={() => void disconnect()}>
              Disconnect
            </button>
          </div>
          {status.missing_scopes.length > 0 && (
            <div style={{ marginTop: "12px" }}>
              <p className="small">
                A Google service ULTRON tried needs {status.missing_scopes.length === 1 ? "one more permission" : "more permissions"}:{" "}
                {status.missing_scopes.map((s) => s.replace("https://www.googleapis.com/auth/", "")).join(", ")}.
              </p>
              <button type="button" className="btn primary" disabled={busy} onClick={() => void connect()}>
                Connect Google again to allow
              </button>
            </div>
          )}
          <p className="muted small" style={{ marginTop: "12px" }}>
            Any other Google service (YouTube, Slides, Forms, Photos...) works too: ULTRON finds it in Google's API list.
            Turn its API on once in Google Cloud Console &gt; APIs &amp; Services &gt; Library; ULTRON tells you which one.
          </p>
        </>
      ) : (
        <>
          <h4 style={{ marginTop: "12px" }}>Step 1: your Google OAuth client</h4>
          <p className="muted small">
            In Google Cloud Console make an OAuth client of type <strong>Desktop app</strong> and turn on the Gmail,
            Calendar, Drive, Sheets, People and Tasks APIs. Paste the downloaded JSON file here, or the client id and
            secret.
            {status?.client_saved ? " A client is already saved; paste a new one only to replace it." : ""}
          </p>
          <textarea
            rows={3}
            placeholder='{"installed": {"client_id": "...", "client_secret": "..."}}'
            value={clientJson}
            onChange={(e) => setClientJson(e.target.value)}
            style={{ width: "100%" }}
          />
          <div className="row wrap" style={{ gap: "8px", marginTop: "8px" }}>
            <input placeholder="Client id (…apps.googleusercontent.com)" value={clientId} onChange={(e) => setClientId(e.target.value)} />
            <input placeholder="Client secret" type="password" value={clientSecret} onChange={(e) => setClientSecret(e.target.value)} />
            <button
              type="button"
              className="btn"
              disabled={busy || (!clientJson.trim() && !(clientId.trim() && clientSecret.trim()))}
              onClick={() => void saveClient()}
            >
              Save client
            </button>
          </div>

          <h4 style={{ marginTop: "16px" }}>Step 2: sign in</h4>
          <button type="button" className="btn primary" disabled={busy || !status?.client_saved} onClick={() => void connect()}>
            Connect Google
          </button>
        </>
      )}
    </div>
  );
}
