import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { useAuth } from "../AuthContext";
import { Icon } from "./Icon";
import {
  filterSpotlightSuggestions,
  isSpotlightShortcut,
  parseSpotlightInput,
} from "../lib/spotlightHelpers";

/**
 * Global 2050 ULTRON Spotlight Command Bar.
 * Opens from anywhere in the app via Ctrl+Space and closes via Escape or backdrop click.
 */
export function SpotlightBar() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const inputRef = useRef<HTMLInputElement | null>(null);
  const isAdmin = user?.role === "admin";

  const suggestions = useMemo(
    () => filterSpotlightSuggestions(query, isAdmin),
    [query, isAdmin],
  );

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (isSpotlightShortcut(e)) {
        e.preventDefault();
        setOpen((prev) => !prev);
      } else if (e.key === "Escape" && open) {
        e.preventDefault();
        setOpen(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open]);

  useEffect(() => {
    if (open) {
      window.setTimeout(() => inputRef.current?.focus(), 20);
    } else {
      setQuery("");
    }
  }, [open]);

  if (!open) return null;

  const executeQuery = (raw: string) => {
    const parsed = parseSpotlightInput(raw);
    if (parsed.kind === "empty") return;
    if (parsed.kind === "navigate") {
      setOpen(false);
      navigate(parsed.path);
      return;
    }
    window.dispatchEvent(
      new CustomEvent("ultron:spotlight-command", { detail: { command: parsed.text } }),
    );
    setOpen(false);
    navigate("/console");
  };

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    executeQuery(query);
  };

  return (
    <div
      className="spotlight-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="ULTRON Spotlight Command Bar"
      onClick={() => setOpen(false)}
    >
      <div className="spotlight-modal" onClick={(e) => e.stopPropagation()}>
        <form className="spotlight-form" onSubmit={handleSubmit}>
          <Icon name="bolt" size={18} />
          <input
            ref={inputRef}
            type="text"
            className="spotlight-input"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Command ULTRON or jump to /console, /tasks, /settings..."
            aria-label="Spotlight command input"
          />
          <kbd className="hud-kbd">Esc</kbd>
        </form>

        <div className="spotlight-list">
          {query.trim() && parseSpotlightInput(query).kind === "command" && (
            <button title="Send this text to ULTRON as a task"
              type="button"
              className="spotlight-item spotlight-item-primary"
              onClick={() => executeQuery(query)}
            >
              <span>Execute: &ldquo;{query.trim()}&rdquo;</span>
              <span className="muted small">Send to Console</span>
            </button>
          )}
          {suggestions.map((item) => (
            <button title="Open this page"
              key={item.path}
              type="button"
              className="spotlight-item"
              onClick={() => {
                setOpen(false);
                navigate(item.path);
              }}
            >
              <span>{item.label}</span>
              <span className="muted small">{item.path}</span>
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
