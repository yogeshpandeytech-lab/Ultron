import assert from "node:assert";
import {
  formatSomTooltip,
  parseSomBoxes,
  scaleSomBoxToPercent,
} from "../src/lib/somOverlay.ts";
import {
  RECURRENCE_OPTIONS,
  isValidRecurrence,
  normalizeOrganizerTask,
  normalizeTasksResponse,
  sortOrganizerTasks,
  todayDateString,
} from "../src/lib/organizerHelpers.ts";

console.log("Running Sprint 3 UI unit tests in tests/sprint3Ui.test.mjs...");

// -----------------------------------------------------------------------------
// 1. SoM Bounding-Box Scaling & Parsing Helpers
// -----------------------------------------------------------------------------
{
  // Normalized 0..1000 coordinates (ULTRON default)
  const rect1000 = scaleSomBoxToPercent([100, 200, 350, 450]);
  assert.deepStrictEqual(rect1000, {
    leftPct: 10,
    topPct: 20,
    widthPct: 25,
    heightPct: 25,
  });

  // Normalized 0..1 coordinates
  const rect1 = scaleSomBoxToPercent([0.1, 0.25, 0.6, 0.75]);
  assert.ok(Math.abs(rect1.leftPct - 10) < 1e-6);
  assert.ok(Math.abs(rect1.topPct - 25) < 1e-6);
  assert.ok(Math.abs(rect1.widthPct - 50) < 1e-6);
  assert.ok(Math.abs(rect1.heightPct - 50) < 1e-6);

  // Pixel coordinates (> 1000) with explicit image size
  const rectPx = scaleSomBoxToPercent([960, 540, 1920, 1080], { width: 1920, height: 1080 });
  assert.deepStrictEqual(rectPx, {
    leftPct: 50,
    topPct: 50,
    widthPct: 50,
    heightPct: 50,
  });

  // Out-of-bounds & inverted coordinates are clamped safely
  const clamped = scaleSomBoxToPercent([1200, -50, 800, 500], null, "norm1000");
  assert.deepStrictEqual(clamped, {
    leftPct: 80,
    topPct: 0,
    widthPct: 20,
    heightPct: 50,
  });

  // parseSomBoxes filters invalid entries and preserves valid ones
  const parsed = parseSomBoxes([
    { id: 1, label: "Submit", control_type: "Button", bbox: [100, 100, 200, 150] },
    { id: "bad", label: "Invalid", bbox: [0, 0] },
    null,
    { id: 2, label: "Search", bbox: [300, 50, 700, 90] },
  ]);
  assert.strictEqual(parsed.length, 2);
  assert.strictEqual(parsed[0].id, 1);
  assert.strictEqual(parsed[0].control_type, "Button");
  assert.strictEqual(parsed[1].control_type, undefined);

  assert.strictEqual(
    formatSomTooltip(parsed[0]),
    "[1] Submit • Button",
  );
  assert.strictEqual(
    formatSomTooltip(parsed[1]),
    "[2] Search",
  );
}

// -----------------------------------------------------------------------------
// 2. Organizer Helpers (Tasks & Recurrence)
// -----------------------------------------------------------------------------
{
  assert.strictEqual(RECURRENCE_OPTIONS.length, 4);
  assert.strictEqual(isValidRecurrence("daily"), true);
  assert.strictEqual(isValidRecurrence("weekdays"), true);
  assert.strictEqual(isValidRecurrence("weekly"), true);
  assert.strictEqual(isValidRecurrence("none"), true);
  assert.strictEqual(isValidRecurrence("yearly"), false);

  const dateStr = todayDateString(new Date(2026, 11, 5)); // Dec 5, 2026
  assert.strictEqual(dateStr, "2026-12-05");

  const valid = normalizeOrganizerTask({
    id: 42,
    title: "  Review PRs  ",
    due_date: "2026-12-12",
    due_time: "09:30",
    recurrence: "weekdays",
    completed: false,
  });
  assert.ok(valid);
  assert.strictEqual(valid.id, "42");
  assert.strictEqual(valid.title, "Review PRs");
  assert.strictEqual(valid.recurrence, "weekdays");

  const invalid = normalizeOrganizerTask({ id: "", title: "No ID" });
  assert.strictEqual(invalid, null);

  const normalizedList = normalizeTasksResponse({
    success: true,
    data: {
      tasks: [
        { id: "t2", title: "Evening wrap-up", due_time: "18:00", recurrence: "daily", completed: false },
        { id: "t1", title: "Standup", due_time: "09:00", recurrence: "weekdays", completed: true },
        { id: "t3", title: "Inbox zero", due_time: "08:30", recurrence: "invalid_val", completed: false },
      ],
    },
  });
  assert.strictEqual(normalizedList.length, 3);
  assert.strictEqual(normalizedList[2].recurrence, "none");

  const sorted = sortOrganizerTasks(normalizedList);
  assert.deepStrictEqual(
    sorted.map((t) => t.id),
    ["t3", "t2", "t1"],
  );
}

console.log("All Sprint 3 UI unit tests passed.");
