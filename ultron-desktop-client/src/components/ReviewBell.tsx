import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Icon } from "./Icon";
import {
  REVIEW_OPEN_EVENT,
  REVIEW_REFRESH_EVENT,
  fetchReviewPending,
  markReviewSeen,
  type ReviewItem,
} from "../api/review";

const REFRESH_MS = 60_000;
const STATUS_COLOR: Record<string, string> = { failed: "var(--bad, #e5534b)", waiting: "var(--warn, #d4a72c)" };

/**
 * The bell in the header: how many things the owner has not reviewed yet (scheduled task results,
 * pending reply drafts), and the list itself. Opening an item marks it seen and goes to its page.
 * Opened by a click, or by the "review.show" voice answer (REVIEW_OPEN_EVENT).
 */
export function ReviewBell() {
  const navigate = useNavigate();
  const [items, setItems] = useState<ReviewItem[]>([]);
  const [open, setOpen] = useState(false);
  const boxRef = useRef<HTMLDivElement>(null);

  const refresh = useCallback(() => {
    void fetchReviewPending()
      .then((res) => setItems(res.items ?? []))
      .catch(() => {
        /* keep the last list; the bell is not worth an error toast */
      });
  }, []);

  useEffect(() => {
    refresh();
    const timer = window.setInterval(refresh, REFRESH_MS);
    const show = () => {
      refresh();
      setOpen(true);
    };
    window.addEventListener(REVIEW_OPEN_EVENT, show);
    window.addEventListener(REVIEW_REFRESH_EVENT, refresh);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener(REVIEW_OPEN_EVENT, show);
      window.removeEventListener(REVIEW_REFRESH_EVENT, refresh);
    };
  }, [refresh]);

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (boxRef.current && !boxRef.current.contains(e.target as Node)) setOpen(false);
    };
    window.addEventListener("mousedown", close);
    return () => window.removeEventListener("mousedown", close);
  }, [open]);

  const openItem = (item: ReviewItem) => {
    setItems((prev) => prev.filter((i) => i.id !== item.id));
    setOpen(false);
    void markReviewSeen([item.id]).catch(() => {});
    navigate(item.link);
  };

  const markAll = () => {
    const ids = items.map((i) => i.id);
    setItems([]);
    void markReviewSeen(ids).catch(() => {});
  };

  return (
    <div ref={boxRef} style={{ position: "relative" }}>
      <button
        className="ghost"
        title={items.length ? `${items.length} cheezein review ke liye` : "Review ke liye kuch nahi"}
        onClick={() => setOpen((v) => !v)}
        style={{ position: "relative", padding: "4px 8px", display: "inline-flex", alignItems: "center" }}
      >
        <Icon name="bell" size={16} />
        {items.length > 0 && (
          <span
            style={{
              position: "absolute", top: -4, right: -4, minWidth: 16, height: 16, borderRadius: 8, padding: "0 4px",
              background: "var(--bad, #e5534b)", color: "#fff", fontSize: 10, lineHeight: "16px", textAlign: "center",
            }}
          >
            {items.length > 99 ? "99+" : items.length}
          </span>
        )}
      </button>
      {open && (
        <div
          className="card"
          style={{
            position: "absolute", right: 0, top: "calc(100% + 6px)", width: 340, maxHeight: 420, overflowY: "auto",
            zIndex: 50, padding: 10, boxShadow: "0 8px 24px rgba(0,0,0,.35)",
          }}
        >
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
            <strong style={{ fontSize: 13 }}>Review ke liye</strong>
            {items.length > 0 && (
              <button className="ghost" style={{ fontSize: 11, padding: "2px 8px" }} onClick={markAll}>
                Sab dekh liya
              </button>
            )}
          </div>
          {items.length === 0 && <div style={{ fontSize: 12, color: "var(--muted)" }}>Abhi kuch baaki nahi hai.</div>}
          {items.map((item) => (
            <button
              key={item.id}
              className="ghost"
              onClick={() => openItem(item)}
              style={{ display: "block", width: "100%", textAlign: "left", padding: "8px", marginBottom: 6 }}
            >
              <div style={{ fontSize: 12, fontWeight: 600, color: STATUS_COLOR[item.status] ?? "inherit" }}>{item.title}</div>
              {item.detail && (
                <div style={{ fontSize: 11, color: "var(--muted)", marginTop: 2, whiteSpace: "normal" }}>
                  {item.detail.length > 140 ? `${item.detail.slice(0, 140)}…` : item.detail}
                </div>
              )}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
