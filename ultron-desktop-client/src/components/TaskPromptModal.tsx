import { useState } from "react";
import { useLocation } from "react-router-dom";
import { useNexus } from "../hooks/NexusProvider";
import { Icon } from "./Icon";
import { Modal } from "./Modal";

/**
 * Centered task approval / clarification dialog shown across non-Console routes so
 * ambiguous tasks or sensitive confirmation requests (like sending an external email)
 * are immediately visible from Home, Contacts, Chat, Tasks, or Inbox.
 */
export function TaskPromptModal() {
  const n = useNexus();
  const { pathname } = useLocation();
  const [values, setValues] = useState<Record<string, string>>({});
  const [instruction, setInstruction] = useState("");

  // Console renders its own inline clarification/confirmation cards
  if (pathname === "/console") return null;

  if (n.confirmation) {
    const c = n.confirmation;
    return (
      <Modal
        open
        title={`Confirm ${c.action}`}
        subtitle={`Risk level: ${c.risk.toUpperCase()}`}
        onClose={() => n.decide(false)}
        maxWidth={520}
      >
        <p style={{ marginTop: 0 }}>{c.message}</p>
        <pre className="params">{JSON.stringify(c.parameters, null, 2)}</pre>
        <div className="row end gap" style={{ marginTop: 14 }}>
          <button title="Do not allow this step" type="button" className="ghost" onClick={() => n.decide(false)}>
            <Icon name="x" /> Decline
          </button>
          <button title="Allow this step and let ULTRON carry it out" type="button" className="primary" onClick={() => n.decide(true)}>
            <Icon name="check" /> Approve &amp; Run
          </button>
        </div>
      </Modal>
    );
  }

  if (n.clarification) {
    const c = n.clarification;
    const reply = (extra: Record<string, string>) => {
      n.answerClarification({ ...values, ...extra });
      setValues({});
      setInstruction("");
    };
    return (
      <Modal
        open
        title="ULTRON needs your input"
        onClose={() => void n.abortTask()}
        maxWidth={540}
      >
        <p style={{ marginTop: 0 }}>{c.question}</p>
        {c.params.map((p) => (
          <label key={p.name} className="field" style={{ marginBottom: 10 }}>
            <span>{p.description || p.name}</span>
            <input
              value={values[p.name] ?? ""}
              onChange={(e) => setValues({ ...values, [p.name]: e.target.value })}
            />
          </label>
        ))}
        {c.actions.length > 0 && (
          <div className="col gap">
            <input
              value={instruction}
              onChange={(e) => setInstruction(e.target.value)}
              placeholder="Optional custom instruction or reply text..."
            />
            <div className="row wrap gap">
              {c.actions.map((a) => (
                <button title="Continue the task with this option"
                  key={a.id}
                  type="button"
                  className={a.id === "cancel" ? "ghost danger-btn" : "primary mini"}
                  onClick={() => reply({ action: a.id, instruction })}
                >
                  {a.label}
                </button>
              ))}
              {instruction.trim() && (
                <button title="Continue the task with the instruction you typed"
                  type="button"
                  className="ghost mini"
                  onClick={() => reply({ action: "custom", instruction })}
                >
                  Run Custom Instruction
                </button>
              )}
            </div>
          </div>
        )}
        {c.params.length > 0 && c.actions.length === 0 && (
          <div className="row end gap" style={{ marginTop: 12 }}>
            <button title="Stop this task completely" type="button" className="ghost danger-btn" onClick={() => void n.abortTask()}>
              Cancel / Dismiss
            </button>
            <button title="Let the task carry on as it is" type="button" className="primary" onClick={() => reply({})}>
              Continue
            </button>
          </div>
        )}
      </Modal>
    );
  }

  return null;
}
