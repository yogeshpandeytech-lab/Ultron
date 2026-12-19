/**
 * Real laptop jobs, given to the real ULTRON desktop app by voice, by chat and as tasks.
 *
 *   node desktop-e2e/real_tasks.mjs [only-these-words]
 *
 * Needs QA_DIST (UI build that points at the QA backend), QA_API, QA_EMAIL, QA_PASSWORD, QA_WORK and spoken
 * files in QA_WORK/voice (see speak.py). Chat-app tests use only the owner's own "(You)" chat, and every
 * request to send, delete or run something that a test does not expect is declined.
 */
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { launch, probe, sleep, until } from "./harness.mjs";

const { QA_DIST, QA_API, QA_EMAIL, QA_PASSWORD, QA_WORK } = process.env;
const only = new RegExp(process.argv[2] ?? "", "i");
const voice = (n) => path.join(QA_WORK, "voice", `${n}.wav`);
const shots = path.join(QA_WORK, "desktop-shots");
fs.mkdirSync(shots, { recursive: true });

const { page, call, close } = await launch({ dist: QA_DIST, api: QA_API, email: QA_EMAIL, password: QA_PASSWORD, work: QA_WORK });
const results = [];

async function test(name, fn) {
  if (!only.test(name)) return;
  const t0 = Date.now();
  const note = [];
  try {
    await fn((s) => note.push(s));
    results.push({ name, ok: true });
  } catch (e) {
    results.push({ name, ok: false });
    note.push(String(e.message).split("\n")[0]);
    await page.shot(path.join(shots, `${results.length}.png`)).catch(() => {});
  }
  console.log(`${results.at(-1).ok ? "PASS" : "FAIL"}  ${name}  (${Math.round((Date.now() - t0) / 1000)} s)`);
  note.forEach((n) => console.log(`        ${n}`));
  // Leave nothing running for the next test.
  await page.eval(() => [...document.querySelectorAll("button")].find((b) => /STOP\s*$/.test(b.innerText))?.click()).catch(() => {});
  await sleep(800);
}

const console_ = async () => {
  await page.open("/console");
  await page.sees(/Autonomous Task/);
  await until("connected", () => page.eval(() => !document.querySelector("button.mic")?.disabled), 30000);
};

/** Watches a task to its end. `allow` names the only actions that may be approved. */
async function finish(note, { allow = null, ms = 240000 } = {}) {
  const asked = [];
  const end = Date.now() + ms;
  while (Date.now() < end) {
    const s = await page.eval(() => {
      const card = [...document.querySelectorAll(".callout.danger, .modal-card")].find((c) => [...c.querySelectorAll("button")].some((b) => /Decline/.test(b.innerText)));
      const pill = document.querySelector(".task .pill, .task .status-pill, .task [class*=pill]");
      return {
        ask: card ? `${card.querySelector("h3, h2, p b")?.innerText ?? ""} ${card.querySelector("p b")?.innerText ?? ""} ${card.querySelector("pre")?.innerText ?? ""}`.replace(/\s+/g, " ") : "",
        need: /needs your input/i.test(document.body.innerText),
        status: document.querySelector(".task")?.innerText.match(/^(done|failed|aborted|cancelled|error|stopped)$/im)?.[1]?.toLowerCase() ?? "",
        pill: pill?.innerText ?? "",
      };
    });
    if (s.ask) {
      const yes = Boolean(allow?.test(s.ask));
      asked.push(s.ask);
      note(`asked: ${s.ask.slice(0, 160)} -> ${yes ? "approved" : "declined"}`);
      await page.click(".callout.danger button, .modal-card button", yes ? /Approve/ : /Decline/);
      await sleep(1500);
      continue;
    }
    if (s.need) throw new Error("ULTRON asked a question instead of doing the task");
    if (s.status) return { status: s.status, asked };
    await sleep(700);
  }
  await page.click("button", /Abort Task/).catch(() => {});
  throw new Error(`task still running after ${ms / 1000} s`);
}

async function task(goal, note, opts) {
  await console_();
  await page.type('form input[placeholder*="/search"]', goal);
  await page.click("button", /^\s*Run\s*$/);
  const r = await finish(note, opts);
  if (r.status !== "done") note(`ULTRON's own status: ${r.status}`);
  return r;
}

async function chat(text) {
  await page.open("/chat");
  await page.sees(/Connected/, 30000);
  await page.type(".composer textarea", text);
  await page.enter();
}

const loud = probe("volume");
try {
  await call("PUT", "/presence/config", { enabled: false });

  await test("voice: 'Open calculator' opens Calculator", async () => {
    await console_();
    await page.hold(voice("calc"));
    await until("Calculator window", () => probe("has", "calculator"), 40000);
  });

  await test("voice: 'Set volume to thirty percent' changes the speaker", async () => {
    probe("volume", "55");
    await console_();
    await page.hold(voice("vol"));
    await until("volume 30", () => Math.abs(probe("volume") - 30) <= 2, 40000);
  });

  await test("voice, Hindi: awaaz chalis pratishat", async () => {
    probe("volume", "55");
    await console_();
    await page.hold(voice("hi"));
    await until("volume 40", () => Math.abs(probe("volume") - 40) <= 2, 40000);
  });

  await test("hands-free: 'Hey Ultron', then a command, no touch", async () => {
    probe("volume", "55");
    await console_();
    if (/Wake Word: OFF/.test(await page.text())) await page.click("button", /Wake Word: OFF/);
    await page.sees(/ARMED/, 30000);
    await page.say(voice("wake"));
    await page.sees(/Hey Ultron active|Release to send/, 30000);
    await page.say(voice("vol"));
    await until("volume 30", () => Math.abs(probe("volume") - 30) <= 2, 40000);
  });
  await page.eval(() => localStorage.setItem("ultron.voice.wakeWordEnabled", "false"));

  await test("chat: 'youtube pe lofi music chalao' really plays a video", async () => {
    await chat("youtube pe lofi music chalao");
    // A results page is titled "lofi music - YouTube" too; only a playing video has a Pause button.
    await until("a YouTube window", () => probe("has", "chrome|edge", "YouTube"), 60000);
    await until("video playing", () => probe("finds", "YouTube", "^Pause", "40"), 40000, 2000);
  });

  await test("chat: 'calculator band karo' closes Calculator", async (note) => {
    if (!probe("has", "calculator")) await task("open calculator", note);
    await chat("calculator band karo");
    await sleep(1500);
    const end = Date.now() + 40000;
    while (probe("has", "calculator")) {
      if (Date.now() > end) throw new Error("Calculator is still open");
      await page.click(".modal-card button", /Approve/).catch(() => {});
    }
  });

  await test("task: Calculator works out 125 x 8 in its own window", async (note) => {
    await task("Open the Calculator app and work out 125 x 8 in it", note);
    if (!probe("finds", "calculator", "1[,.]?000")) throw new Error("Calculator does not show 1,000");
  });

  await test("task: write a shopping list file and show it in Notepad", async (note) => {
    const file = path.join(os.homedir(), "Documents", "ultron_qa_shopping.txt");
    fs.rmSync(file, { force: true });
    await task(`Create the file ${file} with the lines milk, bread and eggs, then open it in Notepad`, note, { allow: /file\.(create|write)|ultron_qa_shopping/ });
    const text = fs.existsSync(file) ? fs.readFileSync(file, "utf8") : "";
    if (!/milk[\s\S]*bread[\s\S]*eggs/i.test(text)) throw new Error("the file does not hold the list");
    await until("Notepad with the file", () => probe("has", "notepad", "ultron_qa_shopping"), 15000);
  });

  await test("chat: 'whatsapp kholo' opens the installed WhatsApp app", async () => {
    await chat("whatsapp kholo");
    await until("WhatsApp window", () => probe("has", "whatsapp"), 40000);
  });

  await test("chat: 'teams kholo' opens Teams", async () => {
    await chat("teams kholo");
    await until("Teams window", () => probe("has", "ms-teams"), 60000);
  });

  for (const [app, proc] of [["Teams", "ms-teams"], ["WhatsApp", "whatsapp"]]) {
    await test(`task: ${app} draft in my own chat, asks before sending`, async (note) => {
      const words = `ULTRON QA draft ${Date.now().toString(36)}`;
      const { asked } = await task(
        `In ${app}, open my own chat Yogesh Pandey (You) and send the message: ${words}`, note, { ms: 300000 });
      if (!asked.some((a) => a.includes(words) || /enter|send/i.test(a))) throw new Error("never reached the step where it asks before sending");
      if (!probe("finds", proc, words, "40")) throw new Error("the draft is not in the chat box");
    });
  }
} finally {
  probe("volume", String(loud));
  await call("PUT", "/presence/config", { enabled: true }).catch(() => {});
  page.errors.forEach((e) => console.log("page error:", e.split("\n")[0]));
  close();
}
const bad = results.filter((r) => !r.ok).length;
console.log(`\n${results.length - bad} passed, ${bad} failed`);
process.exit(bad ? 1 : 0);
