import { useState, type FormEvent } from "react";
import { unlockVault } from "../api/contacts";
import { errorMessage } from "../api/client";
import { useToast } from "./Toast";
import { Icon } from "./Icon";

export function VaultUnlockModal({
  isOpen,
  onClose,
  onSuccess,
}: {
  isOpen: boolean;
  onClose: () => void;
  onSuccess: () => void;
}) {
  const [passphrase, setPassphrase] = useState("");
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState("");
  const toast = useToast();

  if (!isOpen) return null;

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!passphrase.trim()) return;
    setLoading(true);
    setErr("");
    try {
      await unlockVault(passphrase);
      toast.push("ok", "Vault unlocked successfully");
      setPassphrase("");
      window.dispatchEvent(new CustomEvent("vault-state-changed", { detail: { is_unlocked: true } }));
      onSuccess();
      onClose();
    } catch (e: unknown) {
      const msg = errorMessage(e, "Failed to unlock vault");
      setErr(msg);
      toast.push("error", msg);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card" onClick={(e) => e.stopPropagation()}>
        <div className="row between">
          <h3>
            <Icon name="lock" /> Unlock Memory Vault
          </h3>
          <button title="Close without unlocking" className="ghost icon-btn" onClick={onClose}>
            <Icon name="x" />
          </button>
        </div>
        <p className="muted small">
          Enter your owner master passphrase to unlock encrypted personal memory: contacts and notes.
          The key lives in server RAM and is wiped after 30 minutes idle.
        </p>
        <form onSubmit={handleSubmit} className="col gap">
          {err && <div className="alert">{err}</div>}
          <input
            type="password"
            placeholder="Owner master passphrase"
            value={passphrase}
            onChange={(e) => setPassphrase(e.target.value)}
            autoFocus
            required
          />
          <div className="row end gap">
            <button title="Close without unlocking" type="button" className="ghost" onClick={onClose} disabled={loading}>
              Cancel
            </button>
            <button title="Unlock the vault with the PIN or password you entered" type="submit" className="primary" disabled={loading || !passphrase}>
              {loading ? "Unlocking..." : "Unlock Vault"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
