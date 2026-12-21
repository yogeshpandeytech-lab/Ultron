import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  RECURRENCE_OPTIONS,
  createTask,
  deleteTask,
  listTasks,
  sortOrganizerTasks,
  todayDateString,
  updateTask,
  type OrganizerTask,
  type TaskRecurrence,
} from "../api/organizer";
import { errorMessage } from "../api/client";
import { Icon } from "../components/Icon";
import { useToast } from "../components/Toast";
import { useNexus } from "../hooks/NexusProvider";

/** Personal Tasks & Routines Organizer: daily schedule, recurring routines, and completion tracking. */
export function Tasks() {
  const toast = useToast();
  const nexus = useNexus();
  const [selectedDate, setSelectedDate] = useState<string>(() => todayDateString());
  const [tasks, setTasks] = useState<OrganizerTask[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [autoRunEnabled, setAutoRunEnabled] = useState<boolean>(() => {
    try {
      return window.localStorage.getItem("ultron_autorun_routines") === "1";
    } catch {
      return false;
    }
  });

  const [title, setTitle] = useState("");
  const [dueTime, setDueTime] = useState("");
  const [recurrence, setRecurrence] = useState<TaskRecurrence>("none");
  const [notes, setNotes] = useState("");

  const load = useCallback(
    async (date: string) => {
      setLoading(true);
      try {
        const items = await listTasks(date);
        setTasks(items);
      } catch (err) {
        toast.push("error", errorMessage(err, "Failed to load tasks"));
      } finally {
        setLoading(false);
      }
    },
    [toast],
  );

  useEffect(() => {
    void load(selectedDate);
  }, [load, selectedDate]);

  useEffect(() => {
    if (!autoRunEnabled || loading || selectedDate !== todayDateString()) return;
    if (nexus.task.status === "running") return;
    const now = new Date();
    const nowMinutes = now.getHours() * 60 + now.getMinutes();
    const nextRoutine = tasks.find((t) => {
      if (t.completed || t.recurrence === "none") return false;
      if (/\b(walk|workout|gym|dinner|checkup|appointment|doctor|bill|timesheet|triage)\b/i.test(t.title)) return false;
      if (t.due_time) {
        const [hh, mm] = t.due_time.split(":").map(Number);
        if (!Number.isNaN(hh) && !Number.isNaN(mm)) {
          const schedMin = hh * 60 + mm;
          // Do not retroactively auto-launch routines scheduled more than 15 minutes earlier or far in the future.
          if (Math.abs(nowMinutes - schedMin) > 15) return false;
        }
      }
      try {
        return window.sessionStorage.getItem(`ultron_autorun_done_${selectedDate}_${t.id}`) !== "1";
      } catch {
        return true;
      }
    });
    if (!nextRoutine) return;
    try {
      window.sessionStorage.setItem(`ultron_autorun_done_${selectedDate}_${nextRoutine.id}`, "1");
    } catch {
      // ignore
    }
    toast.push("info", `Auto-running routine: ${nextRoutine.title}`);
    nexus.runTask(nextRoutine.title);
  }, [autoRunEnabled, loading, nexus, selectedDate, tasks, toast]);

  const handleCreate = async (e: FormEvent) => {
    e.preventDefault();
    const cleanTitle = title.trim();
    if (!cleanTitle) return;
    setSaving(true);
    try {
      const created = await createTask({
        title: cleanTitle,
        due_date: selectedDate,
        due_time: dueTime.trim() || undefined,
        recurrence,
        notes: notes.trim() || undefined,
      });
      setTasks((prev) => sortOrganizerTasks([created, ...prev]));
      setTitle("");
      setDueTime("");
      setNotes("");
      setRecurrence("none");
      toast.push("ok", `Added "${created.title}"`);
    } catch (err) {
      toast.push("error", errorMessage(err, "Failed to create task"));
    } finally {
      setSaving(false);
    }
  };

  const handleToggle = async (task: OrganizerTask) => {
    const nextCompleted = !task.completed;
    try {
      const updated = await updateTask(task.id, {
        completed: nextCompleted,
        ...(task.recurrence !== "none" ? { target_date: selectedDate } : {}),
      });
      setTasks((prev) =>
        sortOrganizerTasks(prev.map((t) => (t.id === task.id ? updated : t))),
      );
    } catch (err) {
      toast.push("error", errorMessage(err, "Failed to update task"));
    }
  };

  const handleDelete = async (task: OrganizerTask) => {
    try {
      await deleteTask(task.id);
      setTasks((prev) => prev.filter((t) => t.id !== task.id));
      toast.push("info", `Deleted "${task.title}"`);
    } catch (err) {
      toast.push("error", errorMessage(err, "Failed to delete task"));
    }
  };

  const completedCount = tasks.filter((t) => t.completed).length;

  return (
    <section className="page">
      <header className="page-head">
        <div>
          <h2>Tasks &amp; Routines</h2>
          <p className="muted small" style={{ margin: "2px 0 0" }}>
            {completedCount} / {tasks.length} completed for {selectedDate}
          </p>
        </div>
        <div className="row wrap" style={{ gap: "8px" }}>
          <input
            type="date"
            aria-label="Select task date"
            value={selectedDate}
            onChange={(e) => setSelectedDate(e.target.value || todayDateString())}
          />
          <button
            type="button"
            className={autoRunEnabled ? "primary" : "ghost"}
            onClick={() => {
              const next = !autoRunEnabled;
              setAutoRunEnabled(next);
              try {
                window.localStorage.setItem("ultron_autorun_routines", next ? "1" : "0");
              } catch {
                // ignore
              }
              toast.push("info", next ? "Auto-Run Routines ON" : "Auto-Run Routines OFF");
            }}
            title="Automatically run pending recurring routines scheduled for today"
          >
            <Icon name="bolt" size={14} /> {autoRunEnabled ? "Auto-Run ON" : "Auto-Run OFF"}
          </button>
          <button title="Go to today's tasks"
            type="button"
            className="ghost"
            onClick={() => setSelectedDate(todayDateString())}
          >
            Today
          </button>
          <button
            type="button"
            className="ghost"
            onClick={() => void load(selectedDate)}
            title="Refresh tasks"
          >
            <Icon name="refresh" size={15} /> Refresh
          </button>
        </div>
      </header>

      <form className="card" onSubmit={(e) => void handleCreate(e)}>
        <h3>New Task or Routine</h3>
        <div className="row wrap" style={{ gap: "10px", marginTop: "8px" }}>
          <label className="field" style={{ flex: "2 1 220px" }}>
            <span>Title</span>
            <input
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="e.g. Morning standup prep"
              disabled={saving}
              required
            />
          </label>
          <label className="field" style={{ flex: "1 1 130px" }}>
            <span>Time (optional)</span>
            <input
              type="time"
              value={dueTime}
              onChange={(e) => setDueTime(e.target.value)}
              disabled={saving}
            />
          </label>
          <label className="field" style={{ flex: "1 1 160px" }}>
            <span>Recurrence</span>
            <select
              value={recurrence}
              onChange={(e) => setRecurrence(e.target.value as TaskRecurrence)}
              disabled={saving}
            >
              {RECURRENCE_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </label>
        </div>
        <div className="row wrap" style={{ gap: "10px", marginTop: "8px", alignItems: "flex-end" }}>
          <label className="field" style={{ flex: "1 1 260px" }}>
            <span>Notes (optional)</span>
            <input
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              placeholder="Context, checklist, or reminder notes"
              disabled={saving}
            />
          </label>
          <button title="Add this task to the selected day" type="submit" className="primary" disabled={saving || !title.trim()}>
            {saving ? "Adding..." : "Add Task"}
          </button>
        </div>
      </form>

      <div className="card">
        <h3>Schedule for {selectedDate}</h3>
        {loading && <p className="muted small">Loading tasks...</p>}
        {!loading && tasks.length === 0 && (
          <p className="muted small">No tasks or routines scheduled for {selectedDate}.</p>
        )}
        <div className="tasks-list">
          {tasks.map((task) => {
            const recLabel =
              RECURRENCE_OPTIONS.find((o) => o.value === task.recurrence)?.label ?? task.recurrence;
            return (
              <div
                key={task.id}
                className={`task-item-row${task.completed ? " completed" : ""}`}
              >
                <label className="task-item-main">
                  <input
                    type="checkbox"
                    checked={task.completed}
                    onChange={() => void handleToggle(task)}
                  />
                  <div>
                    <div className="row wrap" style={{ gap: "8px" }}>
                      <span className="task-item-title">{task.title}</span>
                      {task.due_time && <span className="cap-pill">{task.due_time}</span>}
                      {task.recurrence !== "none" && (
                        <span className="recurrence-badge">{recLabel}</span>
                      )}
                    </div>
                    {task.notes && (
                      <p className="muted small" style={{ margin: "4px 0 0" }}>
                        {task.notes}
                      </p>
                    )}
                  </div>
                </label>
                <div className="row" style={{ gap: "6px" }}>
                  <button
                    type="button"
                    className="ghost"
                    onClick={() => {
                      if (nexus.runTask(task.title)) {
                        toast.push("info", `Running "${task.title}"`);
                      }
                    }}
                    title={`Run ${task.title} now with ULTRON`}
                    aria-label={`Run ${task.title}`}
                  >
                    ▶ Run
                  </button>
                  <button
                    type="button"
                    className="ghost danger-btn"
                    onClick={() => void handleDelete(task)}
                    title={`Delete ${task.title}`}
                    aria-label={`Delete ${task.title}`}
                  >
                    <Icon name="trash" size={14} />
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </section>
  );
}
