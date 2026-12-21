import { useEffect, useState, type FormEvent } from "react";
import { sendContactGreeting } from "../api/contacts";
import { errorMessage } from "../api/client";
import { createTask, todayDateString, updateTask } from "../api/organizer";
import { useNexus } from "../hooks/NexusProvider";
import {
  defaultGreetingBody,
  defaultGreetingChannel,
  defaultGreetingSubject,
  type GreetingTarget,
} from "../lib/greetingHelpers";
import { useToast } from "./Toast";
import { Modal } from "./Modal";

export { fromUpcomingDate, type GreetingTarget } from "../lib/greetingHelpers";

/**
 * Shared greeting preview & delivery modal so clicking Send Greeting sends a real
 * verified SMTP email (or launches explicit desktop WhatsApp/Teams delivery) and never
 * fakes completion.
 */
export function GreetingModal({
  target,
  onClose,
}: {
  target: GreetingTarget | null;
  onClose: () => void;
}) {
  const nexus = useNexus();
  const toast = useToast();
  const [channel, setChannel] = useState<"email" | "whatsapp" | "teams">("email");
  const [subject, setSubject] = useState("");
  const [message, setMessage] = useState("");
  const [sending, setSending] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const hasEmail = Boolean(target?.has_email || target?.primary_email);
  const hasPhone = Boolean(target?.has_phone || target?.phone);

  useEffect(() => {
    if (!target) return;
    setChannel(defaultGreetingChannel(target));
    setSubject(defaultGreetingSubject(target.contact_name, target.date_type));
    setMessage(defaultGreetingBody(target.contact_name, target.date_type));
    setErr(null);
    setSending(false);
  }, [target]);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!target) return;
    const cleanMsg = message.trim();
    if (!cleanMsg) {
      setErr("Greeting message cannot be empty.");
      return;
    }
    setSending(true);
    setErr(null);
    try {
      const res = await sendContactGreeting(target.contact_id, {
        channel,
        date_type: target.date_type === "anniversary" || target.date_type === "custom" ? target.date_type : "birthday",
        subject: channel === "email" ? subject.trim() || undefined : undefined,
        message: cleanMsg,
      });

      if (res.sent) {
        const okMsg = res.summary || `Email greeting sent to ${target.contact_name}`;
        toast.push("ok", okMsg);
        void createTask({
          title: `Send ${target.date_type} email to ${target.contact_name}`,
          due_date: todayDateString(),
          recurrence: "none",
          notes: `Completed: ${okMsg}`,
        })
          .then((t) => updateTask(t.id, { completed: true, notes: `Completed: ${okMsg}` }))
          .catch(() => {});
        onClose();
        return;
      }

      if (res.requires_desktop_automation && res.recommended_task) {
        const started = nexus.runTask(res.recommended_task);
        if (started) {
          toast.push("info", `Opening ${channel === "teams" ? "Microsoft Teams" : "WhatsApp"} to send greeting...`);
          onClose();
        } else {
          setErr("ULTRON Core WebSocket is disconnected; could not launch desktop delivery.");
        }
        return;
      }

      setErr(res.error || "Greeting could not be delivered.");
    } catch (error: unknown) {
      const msg = errorMessage(error, "Greeting delivery failed");
      setErr(msg);
      toast.push("error", msg);
    } finally {
      setSending(false);
    }
  };

  return (
    <Modal
      open={Boolean(target)}
      title={target ? `Send Greeting to ${target.contact_name}` : "Send Greeting"}
      subtitle={
        target
          ? `${target.date_type === "anniversary" ? "Anniversary" : "Birthday"}${target.event_date ? ` • ${target.event_date}` : ""}`
          : undefined
      }
      onClose={onClose}
      maxWidth={540}
    >
      {target && (
        <form onSubmit={handleSubmit} className="col gap">
          <div className="row wrap" style={{ gap: 8 }}>
            <button
              type="button"
              className={channel === "email" ? "primary mini" : "ghost mini"}
              disabled={!hasEmail || sending}
              onClick={() => setChannel("email")}
              title={hasEmail ? `Send via Email (${target.primary_email ?? "configured"})` : "No email saved on contact"}
            >
              ✉ Email {hasEmail && target.primary_email ? `(${target.primary_email})` : "(Not saved)"}
            </button>
            <button
              type="button"
              className={channel === "whatsapp" ? "primary mini" : "ghost mini"}
              disabled={!hasPhone || sending}
              onClick={() => setChannel("whatsapp")}
              title={hasPhone ? `Send via WhatsApp (${target.phone ?? "configured"})` : "No phone saved on contact"}
            >
              💬 WhatsApp {hasPhone && target.phone ? `(${target.phone})` : "(No phone)"}
            </button>
            <button title="Send this greeting as a Teams message"
              type="button"
              className={channel === "teams" ? "primary mini" : "ghost mini"}
              disabled={sending}
              onClick={() => setChannel("teams")}
            >
              👥 Teams
            </button>
          </div>

          {channel === "email" && (
            <label className="field">
              Email Subject
              <input
                type="text"
                value={subject}
                onChange={(e) => setSubject(e.target.value)}
                required
              />
            </label>
          )}

          <label className="field">
            Greeting Message
            <textarea
              rows={4}
              value={message}
              onChange={(e) => setMessage(e.target.value)}
              required
            />
          </label>

          {err && (
            <p className="small" style={{ color: "var(--danger)", margin: 0 }}>
              {err}
            </p>
          )}

          <div className="row end gap" style={{ marginTop: 4 }}>
            <button title="Close without sending anything" type="button" className="ghost" onClick={onClose} disabled={sending}>
              Cancel
            </button>
            <button title="Send this greeting to the contact now" type="submit" className="primary" disabled={sending || (channel === "email" && !hasEmail)}>
              {sending ? "Sending..." : channel === "email" ? "Send Email Now" : `Launch ${channel === "teams" ? "Teams" : "WhatsApp"}`}
            </button>
          </div>
        </form>
      )}
    </Modal>
  );
}
