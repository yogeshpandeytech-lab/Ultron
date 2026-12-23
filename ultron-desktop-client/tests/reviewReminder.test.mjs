// The idle "review ke liye hain, dikhaun?" reminder: when it may speak, and how a typed answer is read.
import assert from "node:assert/strict";
import { IDLE_MS, REMIND_EVERY_MS, parseReviewAnswer, shouldRemindReview } from "../src/lib/reviewReminder.ts";

const now = 10 * 3600_000;
const idle = { now, lastActivity: now - IDLE_MS, lastReminder: now - REMIND_EVERY_MS, busy: false, silent: false };
assert.equal(shouldRemindReview(idle), true);
assert.equal(shouldRemindReview({ ...idle, lastActivity: now - 60_000 }), false, "owner is active");
assert.equal(shouldRemindReview({ ...idle, lastReminder: now - 60_000 }), false, "reminded a minute ago");
assert.equal(shouldRemindReview({ ...idle, busy: true }), false, "a task or voice turn is running");
assert.equal(shouldRemindReview({ ...idle, silent: true }), false, "silent mode");

assert.equal(parseReviewAnswer("Haan, dikhao!"), true);
assert.equal(parseReviewAnswer("हाँ"), true);
assert.equal(parseReviewAnswer("abhi nahi"), false);
assert.equal(parseReviewAnswer("volume badhao"), null);
console.log("Review reminder tests passed.");
