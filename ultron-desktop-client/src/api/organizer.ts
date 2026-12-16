import { api, unwrap } from "./client";
import {
  RECURRENCE_OPTIONS,
  isValidRecurrence,
  normalizeOrganizerTask,
  normalizeTasksResponse,
  sortOrganizerTasks,
  todayDateString,
  type CreateTaskPayload,
  type OrganizerTask,
  type TaskRecurrence,
  type UpdateTaskPayload,
} from "../lib/organizerHelpers";

export {
  RECURRENCE_OPTIONS,
  isValidRecurrence,
  normalizeOrganizerTask,
  normalizeTasksResponse,
  sortOrganizerTasks,
  todayDateString,
  type CreateTaskPayload,
  type OrganizerTask,
  type TaskRecurrence,
  type UpdateTaskPayload,
};

export async function listTasks(date?: string): Promise<OrganizerTask[]> {
  const res = await api.get("/organizer/tasks", {
    params: date ? { date } : undefined,
  });
  return sortOrganizerTasks(normalizeTasksResponse(res.data));
}

export async function createTask(payload: CreateTaskPayload): Promise<OrganizerTask> {
  const res = await api.post("/organizer/tasks", payload);
  const data = unwrap<unknown>(res.data);
  const normalized =
    normalizeOrganizerTask(data) ??
    normalizeOrganizerTask((data as { task?: unknown } | null)?.task);
  if (!normalized) {
    throw new Error("Invalid task response from server");
  }
  return normalized;
}

export async function updateTask(
  taskId: string,
  payload: UpdateTaskPayload,
): Promise<OrganizerTask> {
  const res = await api.patch(`/organizer/tasks/${encodeURIComponent(taskId)}`, payload);
  const data = unwrap<unknown>(res.data);
  const normalized =
    normalizeOrganizerTask(data) ??
    normalizeOrganizerTask((data as { task?: unknown } | null)?.task);
  if (!normalized) {
    throw new Error("Invalid task update response from server");
  }
  return normalized;
}

export async function deleteTask(taskId: string): Promise<void> {
  await api.delete(`/organizer/tasks/${encodeURIComponent(taskId)}`);
}
