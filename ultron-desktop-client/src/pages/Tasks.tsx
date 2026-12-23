import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useLocation } from "react-router-dom";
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

const RUN_STATUS_LABEL: Record<string, string> = {
  running: "Running",
  done: "Done",
  waiting: "Waiting for your approval",
  failed: "Failed",
};

/** Personal Tasks & Routines Organizer: daily schedule, recurring routines, and completion tracking. */
export function Tasks() {
  const toast = useToast();
  const nexus = useNexus();
  const [selectedDate, setSelectedDate] = useState<string>(() => todayDateString());
  const [tasks, setTasks] = useState<OrganizerTask[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [title, setTitle] = useState("");
  const [dueTime, setDueTime] = useState("");
  const [recurrence, setRecurrence] = useState<TaskRecurrence>("none");
  const [notes, setNotes] = useState("");
  const [autoRun, setAutoRun] = useState(false);
  const [openRunsId, setOpenRunsId] = useState<string | null>(null);
  // A clicked toast opens "/tasks#task-<id>": show that task's results.
  const { hash } = useLocation();
  useEffect(() => {
    if (hash.startsWith("#task-")) setOpenRunsId(hash.slice("#task-".length));
  }, [hash]);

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
        auto_run: autoRun,
      });
      setTasks((prev) => sortOrganizerTasks([created, ...prev]));
      setTitle("");
      setDueTime("");
      setNotes("");
      setRecurrence("none");
      setAutoRun(false);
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

  const handleAutoRun = async (task: OrganizerTask) => {
    try {
      const updated = await updateTask(task.id, { auto_run: !task.auto_run });
      setTasks((prev) => sortOrganizerTasks(prev.map((t) => (t.id === task.id ? updated : t))));
      toast.push("info", updated.auto_run ? `ULTRON will do "${task.title}" at its time` : `"${task.title}" will not run by itself`);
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
          <label className="row" style={{ gap: "6px" }} title="ULTRON does this task by itself at its time and saves the result under it">
            <input type="checkbox" checked={autoRun} onChange={(e) => setAutoRun(e.target.checked)} disabled={saving} />
            <span className="small">ULTRON does it by itself</span>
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
              <div key={task.id} id={`task-${task.id}`}>
              <div className={`task-item-row${task.completed ? " completed" : ""}`}>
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
                      {task.auto_run && <span className="cap-pill" title="ULTRON does it by itself">Auto</span>}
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
                    className={task.auto_run ? "primary" : "ghost"}
                    onClick={() => void handleAutoRun(task)}
                    title={task.auto_run ? "ULTRON does it at its time. Click to turn off" : "Let ULTRON do it by itself at its time"}
                    aria-label={`Auto run ${task.title}`}
                  >
                    <Icon name="bolt" size={14} />
                  </button>
                  <button
                    type="button"
                    className="ghost"
                    onClick={() => setOpenRunsId(openRunsId === task.id ? null : task.id)}
                    title="What happened when ULTRON ran it"
                    aria-label={`Results of ${task.title}`}
                  >
                    Results ({task.runs.length})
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
              {openRunsId === task.id && (
                <div className="task-runs">
                  {task.runs.length === 0 && <p className="muted small">ULTRON has not run this yet.</p>}
                  {[...task.runs].reverse().map((run) => (
                    <div key={run.date} className="task-run">
                      <span className="cap-pill">{run.date} {run.started ?? ""}{run.finished ? `-${run.finished}` : ""}</span>{" "}
                      <strong>{RUN_STATUS_LABEL[run.status] ?? run.status}</strong>
                      {run.summary && <p className="muted small" style={{ margin: "2px 0 0" }}>{run.summary}</p>}
                    </div>
                  ))}
                </div>
              )}
              </div>
            );
          })}
        </div>
      </div>
    </section>
  );
}
