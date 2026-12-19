/**
 * Cypress cannot drive a Tauri window, but on Windows that window is WebView2 (Edge), which speaks the
 * Chrome DevTools protocol. This harness starts the real ULTRON .exe, presses its real buttons, feeds
 * spoken WAV files to its microphone, and lets a test ask Windows itself what happened.
 *
 * The owner's data is kept out: the window gets its own browser profile, and the commands that read or
 * write the Windows password store are answered by a stand-in.
 */
import { spawn, execFileSync } from "node:child_process";
import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const CLIENT = path.resolve(HERE, "..");
const PYTHON = path.resolve(CLIENT, "../BotBackend/.venv/Scripts/python.exe");
export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** Ask Windows, not ULTRON. */
export function probe(...args) {
  const out = execFileSync(PYTHON, [path.join(HERE, "probe.py"), ...args], { encoding: "utf8", env: { ...process.env, PYTHONIOENCODING: "utf-8" } });
  return JSON.parse(out.trim().split("\n").pop());
}

export async function until(what, check, ms = 20000, every = 500) {
  const end = Date.now() + ms;
  let last;
  while (Date.now() < end) {
    last = await check();
    if (last) return last;
    await sleep(every);
  }
  throw new Error(`Not within ${Math.round(ms / 1000)} s: ${what}`);
}

// Runs inside the ULTRON window before its own code.
function inPage(seed) {
  for (const [k, v] of Object.entries(seed)) localStorage.setItem(k, v);
  const store = (window.__qaStore = { device_id: "ultron-win-qa-desktop", secrets: {} });
  const fake = {
    get_owner_login_credentials: () => null,
    set_owner_login_credentials: () => null,
    clear_owner_login_credentials: () => null,
    get_local_device_id: () => store.device_id,
    set_local_device_id: () => null,
    get_controller_device_id: () => null,
    get_device_secret: (a) => store.secrets[a.deviceId] ?? null,
    set_device_secret: (a) => void (store.secrets[a.deviceId] = a.secret),
    delete_device_secret: (a) => void delete store.secrets[a.deviceId],
  };
  window.__qaInvoke = (cmd, args, opts) =>
    cmd in fake ? Promise.resolve(fake[cmd](args ?? {}) ?? null) : window.__TAURI_INTERNALS__.invoke(cmd, args, opts);

  // A microphone that says what the test tells it to.
  const mics = new Set();
  navigator.mediaDevices.getUserMedia = async () => {
    const ctx = new AudioContext();
    await ctx.resume();
    const out = ctx.createMediaStreamDestination();
    const mic = { ctx, out };
    mics.add(mic);
    const track = out.stream.getAudioTracks()[0];
    const stop = track.stop.bind(track);
    track.stop = () => { mics.delete(mic); stop(); void ctx.close().catch(() => {}); };
    return out.stream;
  };
  window.__qaMics = () => mics.size;
  window.__qaSay = async (b64) => {
    const raw = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0)).buffer;
    let seconds = 0;
    for (const { ctx, out } of mics) {
      const src = ctx.createBufferSource();
      src.buffer = await ctx.decodeAudioData(raw.slice(0));
      src.connect(out);
      src.start();
      seconds = src.buffer.duration;
    }
    return seconds;
  };
}

function serve(dist, seed) {
  const types = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon" };
  const handler = (req, res) => {
    const rel = decodeURIComponent(new URL(req.url, "http://x").pathname);
    let file = path.join(dist, rel);
    if (!file.startsWith(path.resolve(dist)) || !fs.existsSync(file) || fs.statSync(file).isDirectory()) file = path.join(dist, "index.html");
    const ext = path.extname(file);
    let body = fs.readFileSync(file);
    if (ext === ".html") body = String(body).replace("<head>", () => `<head><script>(${inPage})(${JSON.stringify(seed)})</script>`);
    if (ext === ".js") body = String(body).replaceAll("window.__TAURI_INTERNALS__.invoke(", "window.__qaInvoke(");
    res.writeHead(200, { "Content-Type": types[ext] ?? "application/octet-stream", "Cache-Control": "no-store" });
    res.end(body);
  };
  // The page holds a test sign-in, so this is never opened to the network.
  return Promise.all(["127.0.0.1", "::1"].map((host) => new Promise((ok, bad) => {
    const s = http.createServer(handler).once("error", bad).listen(1420, host, () => ok(s));
  })));
}

class Page {
  constructor(ws) {
    this.ws = ws;
    this.n = 0;
    this.waiting = new Map();
    this.errors = [];
    ws.onmessage = (e) => {
      const m = JSON.parse(e.data);
      if (m.id) { this.waiting.get(m.id)?.(m); this.waiting.delete(m.id); }
      else if (m.method === "Runtime.exceptionThrown") this.errors.push(m.params.exceptionDetails.exception?.description ?? m.params.exceptionDetails.text);
    };
  }
  send(method, params = {}) {
    const id = ++this.n;
    return new Promise((ok, bad) => {
      this.waiting.set(id, (m) => (m.error ? bad(new Error(`${method}: ${m.error.message}`)) : ok(m.result)));
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }
  async eval(fn, ...args) {
    const r = await this.send("Runtime.evaluate", { expression: `(${fn})(...${JSON.stringify(args)})`, awaitPromise: true, returnByValue: true });
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description ?? r.exceptionDetails.text);
    return r.result.value;
  }
  async open(route) {
    await this.send("Page.navigate", { url: `http://localhost:1420${route}` });
    await until(`page ${route}`, () => this.eval((r) => document.readyState === "complete" && location.pathname === r && document.body.innerText.length > 20, route).catch(() => false));
  }
  text() { return this.eval(() => document.body.innerText); }
  async sees(re, ms = 20000) { return until(`text ${re}`, async () => re.test(await this.text()), ms); }
  /** Centre of the first visible, enabled match, scrolled into view: the real mouse goes there. */
  async spot(selector, re) {
    return until(`${selector} ${re ?? ""}`, () => this.eval((sel, src, flags) => {
      const rx = src ? new RegExp(src, flags) : null;
      const el = [...document.querySelectorAll(sel)].find((e) => (!rx || rx.test(e.innerText || e.value || "")) && e.getClientRects().length && !e.disabled);
      if (!el) return null;
      el.scrollIntoView({ block: "center" });
      const b = el.getBoundingClientRect();
      return { x: b.x + b.width / 2, y: b.y + b.height / 2 };
    }, selector, re?.source ?? null, re?.flags ?? ""));
  }
  mouse(type, p) { return this.send("Input.dispatchMouseEvent", { type, ...p, button: "left", buttons: type === "mouseReleased" ? 0 : 1, clickCount: 1 }); }
  async click(selector, re) {
    const p = await this.spot(selector, re);
    await this.mouse("mousePressed", p);
    await this.mouse("mouseReleased", p);
  }
  async type(selector, text) {
    await this.click(selector);
    await this.eval((s) => document.querySelector(s).select?.(), selector);
    await this.send("Input.insertText", { text });
  }
  async enter() {
    for (const type of ["keyDown", "keyUp"]) await this.send("Input.dispatchKeyEvent", { type, key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, text: type === "keyDown" ? "\r" : undefined });
  }
  async shot(file) {
    const r = await this.send("Page.captureScreenshot", { format: "png" });
    fs.writeFileSync(file, Buffer.from(r.data, "base64"));
  }
  async say(wav) {
    await until("microphone open", () => this.eval(() => window.__qaMics() > 0), 15000, 100);
    await sleep(250);
    const s = await this.eval((b) => window.__qaSay(b), fs.readFileSync(wav).toString("base64"));
    await sleep(s * 1000 + 250);
  }
  async hold(wav) {
    const p = await this.spot("button.mic");
    await this.mouse("mousePressed", p);
    await this.say(wav);
    await this.mouse("mouseReleased", p);
  }
}

export async function launch({ dist, api, email, password, work }) {
  const login = await (await fetch(`${api}/auth/login`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ email, password }) })).json();
  const t = login.data ?? login;
  if (!t.access_token) throw new Error("QA sign-in failed");
  const servers = await serve(dist, {
    nexus_token: t.access_token, nexus_refresh_token: t.refresh_token, user_id: "1", operator_name: "QA Owner", operator_email: email, user_role: "admin",
  });
  const port = 9333;
  const app = spawn(path.join(CLIENT, "src-tauri/target/debug/ultron-desktop-client.exe"), [], {
    stdio: "ignore",
    env: { ...process.env, WEBVIEW2_USER_DATA_FOLDER: path.join(work, "webview-profile"), WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS: `--remote-debugging-port=${port} --autoplay-policy=no-user-gesture-required` },
  });
  const close = () => { app.kill(); servers.forEach((s) => s.close()); };
  try {
    const page = await until("the ULTRON window", async () => {
      const list = await fetch(`http://127.0.0.1:${port}/json`).then((r) => r.json()).catch(() => []);
      for (const t of list.filter((x) => x.type === "page" && x.url.includes("localhost:1420"))) {
        const ws = new WebSocket(t.webSocketDebuggerUrl);
        await new Promise((ok, bad) => { ws.onopen = ok; ws.onerror = bad; });
        const p = new Page(ws);
        if ((await p.eval(() => window.__TAURI_INTERNALS__?.metadata?.currentWindow?.label).catch(() => "")) === "main") return p;
        ws.close();
      }
      return null;
    }, 60000);
    await page.send("Runtime.enable");
    const call = async (method, p, body) => (await fetch(`${api}${p}`, { method, headers: { Authorization: `Bearer ${t.access_token}`, "Content-Type": "application/json" }, body: body && JSON.stringify(body) })).json();
    return { page, call, close };
  } catch (e) {
    close();
    throw e;
  }
}
