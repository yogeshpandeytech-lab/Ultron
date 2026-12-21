/// <reference types="cypress" />

/**
 * Real-world scenarios of 2026-12-20, from the Voice & Tasks page.
 *
 * Cypress can only drive ULTRON's own page, not Chrome or Notepad, and it has no Windows access. The backend is
 * therefore replaced by a scripted socket: each test checks that the command leaves the page as the user wrote it,
 * and that the page shows the outcome truthfully (Done / Failed / Stopped, with the reason). Whether the PC really
 * did the job is checked in the live runs, which the Excel report lists separately.
 *
 *   npx cypress run --spec cypress/e2e/ultron_real_world.cy.ts
 */

type Msg = Record<string, unknown>;
type Reply = Msg[];

class FakeSocket extends EventTarget {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSING = 2;
  static readonly CLOSED = 3;
  static nexus: FakeSocket | null = null;
  static sent: Msg[] = [];
  static script: (task: Msg) => Reply = () => [];

  readonly CONNECTING = 0;
  readonly OPEN = 1;
  readonly CLOSING = 2;
  readonly CLOSED = 3;
  readyState = 0;
  bufferedAmount = 0;
  binaryType = "blob";
  onopen: ((e: Event) => void) | null = null;
  onmessage: ((e: MessageEvent) => void) | null = null;
  onclose: ((e: Event) => void) | null = null;
  onerror: ((e: Event) => void) | null = null;

  constructor(readonly url: string) {
    super();
    const isNexus = url.includes("/ws/nexus");
    if (isNexus) FakeSocket.nexus = this;
    setTimeout(() => {
      this.readyState = 1;
      this.onopen?.(new Event("open"));
      if (isNexus) this.push({ type: "nexus.connected" });
    }, 20);
  }

  push(msg: Msg) {
    this.onmessage?.(new MessageEvent("message", { data: JSON.stringify(msg) }));
  }

  send(raw: unknown) {
    if (typeof raw !== "string" || this !== FakeSocket.nexus) return;
    const msg = JSON.parse(raw) as Msg;
    FakeSocket.sent.push(msg);
    if (msg.type === "nexus.task") {
      FakeSocket.script(msg).forEach((m, i) => setTimeout(() => this.push(m), 150 * (i + 1)));
    }
  }

  close() {
    this.readyState = 3;
  }
}

const step = (action: string, thought: string): Msg => ({
  type: "nexus.execution.step",
  step_number: 1,
  action,
  thought,
  status: "running",
});
const done = (summary: string, title = "Step"): Msg => ({
  type: "nexus.task.completed",
  summary,
  plan: { segments: [{ title, status: "completed" }] },
});
const failed = (error: string): Msg => ({ type: "nexus.task.failed", error });

const BOX = 'input[placeholder*="open notepad"]';

const openConsole = () => {
  FakeSocket.sent = [];
  FakeSocket.script = () => [];
  // Nothing may reach a real backend.
  cy.intercept("**/api/v1/**", { statusCode: 200, body: {} });
  cy.intercept("POST", "**/api/v1/organizer/tasks", { statusCode: 200, body: { id: "qa-task", title: "QA" } });
  cy.visit("/console", {
    onBeforeLoad(win) {
      const part = (v: unknown) => btoa(JSON.stringify(v));
      const token = `${part({ alg: "HS256" })}.${part({ UserId: "qa", role: 4, exp: Math.floor(Date.now() / 1000) + 3600 })}.x`;
      win.localStorage.setItem("nexus_token", token);
      win.localStorage.setItem("nexus_refresh_token", token);
      win.localStorage.setItem("user_id", "qa");
      win.localStorage.setItem("operator_name", "QA");
      win.localStorage.setItem("user_role", "admin");
      (win as unknown as { WebSocket: unknown }).WebSocket = FakeSocket;
    },
  });
  cy.contains(/Core open/i, { timeout: 25000 }).should("be.visible");
  cy.get(BOX).should("be.enabled");
};

const say = (command: string, reply: Reply) => {
  cy.then(() => {
    FakeSocket.script = () => reply;
  });
  cy.get(BOX).clear().type(command);
  cy.contains("button", "Run").click();
  cy.then(() => {
    const tasks = FakeSocket.sent.filter((m) => m.type === "nexus.task");
    expect(tasks, "one command is sent").to.have.length(1);
    expect(tasks[0].query, "the user's own words are sent").to.equal(command);
  });
};

/** The status text is lower case in the page; only CSS shows it with a capital. */
const pill = (label: string) => cy.contains(".pill", new RegExp(`^\\s*${label}\\s*$`, "i"));
const shot = (id: string) => cy.screenshot(id, { capture: "viewport", overwrite: true });

/** [id, what the user says, action, what the engine answers, expected outcome] */
const SCENARIOS: [string, string, string, string, "Done" | "Failed"][] = [
  ["RW01-subscribe", "is channel ko subscribe karo", "recipe.youtube_subscribe", "Subscribed to gropa.", "Done"],
  ["RW02-already-subscribed", "is channel ko subscribe karo", "recipe.youtube_subscribe", "This channel is already subscribed. Nothing was pressed.", "Done"],
  ["RW03-click-by-name", "is YouTube page mein Home par click karo", "ui.click_named", "Clicked 'Home'. The window now shows: YouTube - Google Chrome", "Done"],
  ["RW04-click-missing", "is YouTube page mein Tournament par click karo", "ui.click_named", "'Tournament' is not on this window, so nothing was clicked. I can see: Home, Shorts, Subscriptions.", "Failed"],
  ["RW05-play-song", "YouTube pe kesariya gaana chalao", "browser.open_url", "Started the first matching video in the YouTube tab", "Done"],
  ["RW06-pause-song", "gaana roko", "media.control", "Paused: Kesariya", "Done"],
  ["RW07-battery", "battery kitni hai", "system.battery", "Battery 80%", "Done"],
  ["RW08-notepad-write", "Notepad kholo aur usme ULTRON live test likho", "recipe.notepad_note", "Wrote it in Notepad. Saved as ULTRON Note.txt on the Desktop.", "Done"],
  ["RW09-desktop-no-reply", "notepad kholo", "app.open", "No reply from the desktop app for 'app.open', so I cannot confirm it ran.", "Failed"],
  ["RW10-all-models-busy", "Shorts par jaakar pehla video kholo", "ui.step", "No AI model answered, so the task was not finished.", "Failed"],
];

// The dev server sometimes leaves the page blank (2 of 4 runs on 2026-12-20), so a test may start once more.
describe("ULTRON real-world scenarios (page only, scripted engine)", { retries: { runMode: 1, openMode: 0 } }, () => {
  beforeEach(openConsole);

  SCENARIOS.forEach(([id, command, action, answer, outcome]) => {
    it(`${id}: "${command}" ends as ${outcome} with the engine's own words`, () => {
      say(command, [step(action, answer), outcome === "Done" ? done(answer) : failed(answer)]);
      cy.contains(answer).should("be.visible");
      pill(outcome).should("be.visible");
      pill(outcome === "Done" ? "Failed" : "Done").should("not.exist");
      cy.get(BOX).should("be.enabled");
      shot(id);
    });
  });

  it("RW11-abort: Abort Task sends a cancel and the page says Stopped, not Done", () => {
    say("YouTube kholo aur Shorts dikhao", [step("ui.step", "Looking for Shorts")]);
    cy.contains("button", "Abort Task").click();
    cy.then(() => {
      expect(FakeSocket.sent.some((m) => /cancel|abort|stop/i.test(String(m.type))), "a cancel message is sent").to.equal(true);
      FakeSocket.nexus!.push({ type: "nexus.task.cancelled", message: "Task cancelled" });
    });
    pill("Stopped").should("be.visible");
    pill("Done").should("not.exist");
    shot("RW11-abort");
  });

  it("RW12-empty: an empty or blank command cannot be sent", () => {
    cy.contains("button", "Run").should("be.disabled");
    cy.get(BOX).type("   ");
    cy.contains("button", "Run").should("be.disabled");
    cy.then(() => expect(FakeSocket.sent.filter((m) => m.type === "nexus.task")).to.have.length(0));
    shot("RW12-empty");
  });
});
