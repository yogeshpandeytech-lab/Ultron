import { useCallback, useEffect, useState } from "react";
import { errorMessage } from "../api/client";
import {
  addLearnedRule,
  deleteLearnedRule,
  getLearnedRules,
  setLearnedRuleActive,
  type LearnedRule,
} from "../api/ultronSelf";
import { useToast } from "./Toast";

/** Rules ULTRON learned from the owner's chat and voice ("always answer in Hinglish", ...).
 *  The planner adds the active ones to every task, so the owner must be able to see, pause and delete them. */
export function LearnedRulesCard() {
  const toast = useToast();
  const [rules, setRules] = useState<LearnedRule[]>([]);
  const [loading, setLoading] = useState(true);
  const [newRule, setNewRule] = useState("");
  const [busyId, setBusyId] = useState<string | null>(null);

  const load = useCallback(() => {
    setLoading(true);
    void getLearnedRules()
      .then(setRules)
      .catch((err) => toast.push("error", errorMessage(err)))
      .finally(() => setLoading(false));
  }, [toast]);

  useEffect(load, [load]);

  const act = (id: string, work: () => Promise<void>, done: string) => {
    setBusyId(id);
    void work()
      .then(() => {
        toast.push("info", done);
        load();
      })
      .catch((err) => toast.push("error", errorMessage(err)))
      .finally(() => setBusyId(null));
  };

  return (
    <div className="card">
      <div className="row between" style={{ marginBottom: 8 }}>
        <div>
          <h3 style={{ margin: 0 }}>Learned Rules</h3>
          <p className="muted small" style={{ margin: "4px 0 0" }}>
            What ULTRON learned from your chat and voice. Active rules are followed in every task. Pause or delete any that are wrong.
          </p>
        </div>
        <button type="button" className="ghost" title="Load the rules again" onClick={load}>
          Refresh
        </button>
      </div>

      <div className="row wrap" style={{ gap: 8, marginBottom: 12 }}>
        <input
          type="text"
          value={newRule}
          onChange={(e) => setNewRule(e.target.value)}
          placeholder="New rule (e.g. Always reply in Hinglish)"
          style={{ flex: 1, minWidth: 240 }}
        />
        <button
          type="button"
          className="primary"
          title="Save this rule: ULTRON follows it from the next task"
          disabled={busyId === "new" || !newRule.trim()}
          onClick={() => {
            const text = newRule.trim();
            act("new", () => addLearnedRule(text).then(() => setNewRule("")), "Rule saved");
          }}
        >
          Add Rule
        </button>
      </div>

      {loading && rules.length === 0 ? (
        <p className="muted small">Loading...</p>
      ) : rules.length === 0 ? (
        <p className="muted small">ULTRON has not learned any rules yet.</p>
      ) : (
        <div className="stack" style={{ gap: 8 }}>
          {rules.map((r) => (
            <div
              key={r.id}
              data-testid="learned-rule"
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                gap: 12,
                padding: "8px 10px",
                borderRadius: 8,
                border: "1px solid var(--border)",
                background: "rgba(255,255,255,0.02)",
                opacity: r.active ? 1 : 0.55,
              }}
            >
              <div>
                <div style={{ fontSize: "0.85rem" }}>{r.rule}</div>
                <div className="muted small">
                  {r.learned_from === "manual" ? "Added by you" : `Learned from ${r.learned_from}`}
                  {r.active ? "" : " · paused"}
                </div>
              </div>
              <div className="row" style={{ gap: 6 }}>
                <button
                  type="button"
                  className="ghost"
                  style={{ fontSize: "0.75rem", padding: "3px 8px" }}
                  disabled={busyId === r.id}
                  title={r.active ? "Stop using this rule for now" : "Use this rule again"}
                  onClick={() => act(r.id, () => setLearnedRuleActive(r.id, !r.active), r.active ? "Rule paused" : "Rule active")}
                >
                  {r.active ? "Pause" : "Resume"}
                </button>
                <button
                  type="button"
                  className="ghost danger-btn"
                  style={{ fontSize: "0.75rem", padding: "3px 8px" }}
                  disabled={busyId === r.id}
                  title="Delete this rule"
                  onClick={() => act(r.id, () => deleteLearnedRule(r.id), "Rule deleted")}
                >
                  Delete
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
