import { useEffect, type ReactNode } from "react";
import { Icon } from "./Icon";

export interface ModalProps {
  open: boolean;
  title: string;
  subtitle?: string;
  onClose: () => void;
  maxWidth?: number;
  children: ReactNode;
  footer?: ReactNode;
}

/**
 * Reusable centered modal dialog used across MCP Hub, Contacts, Tool Details, and Notification Triage.
 */
export function Modal({
  open,
  title,
  subtitle,
  onClose,
  maxWidth = 600,
  children,
  footer,
}: ModalProps) {
  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" onClick={onClose}>
      <div
        className="modal-card"
        style={{ width: `min(${maxWidth}px, 100%)` }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="row between" style={{ alignItems: "flex-start", gap: 12, marginBottom: 12 }}>
          <div>
            <h3 style={{ margin: 0 }}>{title}</h3>
            {subtitle && (
              <p className="muted small" style={{ margin: "4px 0 0" }}>
                {subtitle}
              </p>
            )}
          </div>
          <button title="Close this window" type="button" className="ghost icon-btn" onClick={onClose} aria-label="Close modal">
            <Icon name="x" />
          </button>
        </div>

        <div className="modal-body">{children}</div>

        {footer && (
          <div className="row wrap" style={{ justifyContent: "flex-end", gap: 8, marginTop: 16 }}>
            {footer}
          </div>
        )}
      </div>
    </div>
  );
}
