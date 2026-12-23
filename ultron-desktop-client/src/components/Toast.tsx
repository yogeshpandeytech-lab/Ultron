import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";

/** Small pop-up messages ("toasts") at the corner of the app.
 *
 * - Each one hides by itself after HIDE_AFTER_MS.
 * - While the mouse is on it, it stays; when the mouse leaves, it goes.
 * - A toast can carry a link: clicking it opens that page and highlights the item it is about
 *   (e.g. "/inbox#draft-ab12" opens the Inbox and scrolls to the element with id "draft-ab12").
 *   Without a link a click just closes it.
 */

type Kind = "info" | "ok" | "error";
export interface ToastLink {
  /** App page, optionally with "#<element id>" of the item to show, e.g. "/tasks#task-123". */
  to: string;
}
interface ToastItem {
  id: number;
  kind: Kind;
  text: string;
  link?: ToastLink;
}
interface ToastApi {
  push: (kind: Kind, text: string, link?: ToastLink) => void;
}

export const HIDE_AFTER_MS = 5000;

const Ctx = createContext<ToastApi>({ push: () => {} });
export const useToast = () => useContext(Ctx);

let seq = 0;

// ToastProvider sits outside the router, so it cannot navigate itself. ToastNavigation (rendered
// inside the router) hands it the router's navigate function.
let navigateTo: ((to: string) => void) | null = null;

export function ToastNavigation() {
  const navigate = useNavigate();
  useEffect(() => {
    navigateTo = (to: string) => navigate(to);
    return () => {
      navigateTo = null;
    };
  }, [navigate]);
  return null;
}

/** After the page changes, wait for the item's element to appear, then scroll to it and flash it. */
function showItem(elementId: string) {
  const started = Date.now();
  const look = () => {
    const el = document.getElementById(elementId);
    if (el) {
      el.scrollIntoView({ behavior: "smooth", block: "center" });
      el.classList.add("toast-target");
      window.setTimeout(() => el.classList.remove("toast-target"), 2500);
    } else if (Date.now() - started < 4000) {
      window.setTimeout(look, 150); // the page may still be loading its list
    }
  };
  look();
}

export function openLink(link: ToastLink) {
  const [path, elementId] = link.to.split("#");
  if (navigateTo) navigateTo(path || "/");
  else window.location.assign(path || "/");
  if (elementId) showItem(elementId);
}

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const timers = useRef(new Map<number, number>());
  const shown = useRef<ToastItem[]>([]); // the toasts on screen, readable at once (state updates come later)

  const remove = useCallback((id: number) => {
    window.clearTimeout(timers.current.get(id));
    timers.current.delete(id);
    shown.current = shown.current.filter((t) => t.id !== id);
    setItems(shown.current);
  }, []);

  const startTimer = useCallback(
    (id: number) => {
      timers.current.set(id, window.setTimeout(() => remove(id), HIDE_AFTER_MS));
    },
    [remove],
  );

  const show = useCallback((next: ToastItem[]) => {
    shown.current = next;
    setItems(next);
  }, []);

  const push = useCallback(
    (kind: Kind, text: string, link?: ToastLink) => {
      const clean = text.trim();
      if (!clean || shown.current.some((t) => t.kind === kind && t.text === clean)) return;
      const id = ++seq;
      const dropped = shown.current.slice(0, -2); // at most 3 on screen
      dropped.forEach((old) => {
        window.clearTimeout(timers.current.get(old.id));
        timers.current.delete(old.id);
      });
      show([...shown.current.slice(-2), { id, kind, text: clean, link }]);
      startTimer(id);
    },
    [show, startTimer],
  );

  useEffect(() => {
    const all = timers.current;
    return () => all.forEach((timer) => window.clearTimeout(timer));
  }, []);

  const value = useMemo(() => ({ push }), [push]);
  return (
    <Ctx.Provider value={value}>
      {children}
      <div className="toasts" role="status" aria-live="polite">
        {items.map((t) => (
          <div
            key={t.id}
            className={`toast toast-${t.kind}${t.link ? " toast-link" : ""}`}
            title={t.link ? "Click to open" : "Click to close"}
            onMouseEnter={() => {
              const timer = timers.current.get(t.id);
              if (timer) window.clearTimeout(timer); // stays while the mouse is on it
              timers.current.delete(t.id);
            }}
            onMouseLeave={() => remove(t.id)}
            onClick={() => {
              remove(t.id);
              if (t.link) openLink(t.link);
            }}
          >
            {t.text}
            {t.link && <span className="toast-open"> Open ›</span>}
          </div>
        ))}
      </div>
    </Ctx.Provider>
  );
}
