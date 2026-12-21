import { Component, type ReactNode } from "react";

/** Keeps the sidebar and header (including STOP) usable when one page crashes or fails to load. */
export class ErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <div className="card" role="alert">
        <h3>This page hit a problem</h3>
        <p className="muted">The rest of ULTRON is still running. Reload to try again.</p>
        <button title="Reload the ULTRON window after this error" onClick={() => window.location.reload()}>Reload</button>
      </div>
    );
  }
}
