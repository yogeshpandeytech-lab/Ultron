/// <reference types="cypress" />

/** Screens for the demo video: every page with made-up people and data. Nothing reaches a real backend. */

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
    if (typeof raw === "string" && this.url.includes("/chat/ws/") && raw.includes("query")) {
      setTimeout(() => this.push({ type: "result", data: { answer: "Namaste! Main ULTRON hoon. Aap bolkar ya likhkar kaam de sakte hain: app kholna, gaana chalana, Notepad mein likhna, web search aur bahut kuch. Kaam ke baad main jaanch kar batata hoon ki hua ya nahi." } }), 200);
    }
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


  const apiIntercepts = () => {
    // Catch-all first (later intercepts win): the fake session must never reach a real backend.
    cy.intercept("**/api/v1/**", { statusCode: 200, body: {} });
    cy.intercept('GET', '**/api/v1/ambient/briefing*', {
      statusCode: 200,
      body: {
        briefing: {
          window: 'evening',
          generated_at: new Date().toISOString(),
          greeting: 'Good evening, Operator. ULTRON systems nominal.',
          summary: '1 task scheduled today; all local and fallback pipelines ready.',
          cards: [
            {
              id: 'card-tasks',
              kind: 'tasks',
              title: 'Daily Review',
              subtitle: '1 task remaining today',
              action_route: '/tasks',
              action_label: 'Open Tasks',
              priority: 'high',
            },
          ],
        },
      },
    }).as('getAmbient');

    cy.intercept('POST', '**/api/v1/ambient/trigger*', {
      statusCode: 200,
      body: {
        triggered: true,
        briefing: {
          window: 'evening',
          generated_at: new Date().toISOString(),
          greeting: 'Refreshed ULTRON Ambient Briefing',
          summary: 'Briefing updated cleanly.',
          cards: [],
        },
      },
    }).as('triggerAmbient');

    cy.intercept('GET', '**/api/v1/organizer/tasks*', {
      statusCode: 200,
      body: {
        tasks: [
          {
            id: 'task-1',
            title: 'Verify ULTRON 2050 HUD',
            notes: 'Cypress E2E check',
            due_date: '2026-12-12',
            recurrence: 'daily',
            completed: false,
            completed_for_date: false,
          },
        ],
      },
    }).as('getTasks');

    cy.intercept('POST', '**/api/v1/organizer/tasks', (req) => {
      req.reply({
        statusCode: 201,
        body: {
          task: {
            id: 'task-created-1',
            title: req.body?.title || 'New Task',
            notes: req.body?.notes || '',
            due_date: req.body?.due_date || '2026-12-12',
            recurrence: req.body?.recurrence || 'none',
            completed: false,
            completed_for_date: false,
          },
        },
      });
    }).as('createTask');

    cy.intercept('PATCH', '**/api/v1/organizer/tasks/*', (req) => {
      req.reply({
        statusCode: 200,
        body: {
          task: {
            id: 'task-1',
            title: 'Verify ULTRON 2050 HUD',
            due_date: '2026-12-12',
            recurrence: 'daily',
            completed: Boolean(req.body?.completed),
            completed_for_date: Boolean(req.body?.completed),
          },
        },
      });
    }).as('updateTask');

    cy.intercept('DELETE', '**/api/v1/organizer/tasks/*', {
      statusCode: 200,
      body: { status: 'deleted', id: 'task-1' },
    }).as('deleteTask');

    cy.intercept('GET', '**/api/v1/admin/models/config', {
      statusCode: 200,
      body: {
        pipelines: {
          chat: [
            { id: 'groq-llama', provider: 'groq', model: 'llama-3.3-70b-versatile', enabled: true, is_local: false },
            { id: 'ollama-qwen', provider: 'ollama', model: 'qwen2.5:14b', enabled: true, is_local: true },
          ],
          planner: [],
          vision: [],
          stt: [],
          tts: [],
          embeddings: [],
        },
      },
    }).as('getModels');

    cy.intercept('GET', '**/api/v1/admin/models/discover', {
      statusCode: 200,
      body: { ollama_online: true, models: [{ name: 'qwen2.5:14b', capabilities: ['chat', 'tools'] }] },
    }).as('discoverModels');

    cy.intercept('GET', '**/api/v1/admin/env*', {
      statusCode: 200,
      body: {
        entries: [
          {
            key: 'GROQ_API_KEY',
            category: 'LLM Keys',
            type: 'secret',
            is_secret: true,
            is_configured: true,
            masked_value: '****abcd',
            value: '****abcd',
            description: 'Groq API Key',
          },
          {
            key: 'OLLAMA_TIMEOUT',
            category: 'Local Models',
            type: 'number',
            is_secret: false,
            is_configured: true,
            value: 30,
            description: 'Ollama timeout in seconds',
          },
        ],
      },
    }).as('getEnv');

    cy.intercept('GET', '**/api/v1/admin/env/owner-vision', {
      statusCode: 200,
      body: { enabled: true, last_transition: '2026-12-15T10:00:00Z' },
    }).as('getOwnerVision');

    cy.intercept('GET', '**/api/v1/admin/mcp/servers', {
      statusCode: 200,
      body: {
        servers: [
          {
            id: 'filesystem',
            name: 'Local Filesystem',
            transport: 'stdio',
            command: 'npx',
            args: ['-y', '@modelcontextprotocol/server-filesystem'],
            enabled: true,
            disabled_tools: [],
          },
        ],
        tools: [
          {
            server_id: 'filesystem',
            name: 'read_file',
            description: 'Read a file',
            enabled: true,
            risk_tier: 'low',
          },
        ],
        statuses: {
          filesystem: { server_id: 'filesystem', connected: true, latency_ms: 14, tool_count: 1 },
        },
      },
    }).as('getMcp');

    cy.intercept('GET', '**/api/v1/nexus/macros', {
      statusCode: 200,
      body: { macros: [] },
    }).as('getMacros');

    cy.intercept('GET', '**/api/v1/contacts*', {
      statusCode: 200,
      // Same shape as the real API: a plain list.
      body: [
        {
          id: 1,
          user_id: 1,
          name: 'Existing Contact',
          primary_email: 'existing@example.com',
          relationship: 'friend',
          created_at: '2026-01-01T00:00:00Z',
          updated_at: '2026-01-01T00:00:00Z',
          dates: [],
        },
      ],
    }).as('getContacts');

    cy.intercept('GET', '**/api/v1/contacts/upcoming*', { statusCode: 200, body: [] }).as('getUpcoming');

    cy.intercept('POST', '**/api/v1/contacts*', (req) => {
      req.reply({
        statusCode: 201,
        body: {
          contact: {
            id: 'contact-new-' + Date.now(),
            name: req.body?.name || 'New Contact',
            email: req.body?.email || '',
            relationship: req.body?.relationship || 'friend',
            notification_days: req.body?.notification_days || 1,
          },
        },
      });
    }).as('createContact');

    cy.intercept('PATCH', '**/api/v1/contacts/*', {
      statusCode: 200,
      body: {
        contact: {
          id: 'contact-1',
          name: 'Updated Contact',
          email: 'updated@example.com',
          relationship: 'colleague',
        },
      },
    }).as('updateContact');
  };


const now = new Date().toISOString();
const ts = Math.floor(Date.now() / 1000) - 300;
const person = (id: number, name: string, relationship: string, mail: string, date: string) => ({
  id, user_id: 1, name, relationship, primary_email: mail, phone: null, notes: null, created_at: now, updated_at: now,
  dates: [{ id, contact_id: id, date_type: "birthday", date_value: date, reminder_days_before: 1 }],
});
const device = (id: number, name: string, platform: string, role: string, online: boolean) => ({
  id, user_id: 1, device_id: `demo-${id}`, device_name: name, platform, role, paired_connection_id: 1, status: "active", online,
  permissions: { view: true, control: true, files: false }, created_at: now, last_seen_at: now,
});

const open = (path: string) => {
  FakeSocket.sent = [];
  FakeSocket.script = () => [];
  apiIntercepts();
  const get = (url: string, body: unknown) => cy.intercept("GET", `**/api/v1/${url}`, { statusCode: 200, body: body as object });
  get("contacts?*", [person(1, "Demo Dost", "friend", "dost@example.com", "1995-12-24"), person(2, "Demo Colleague", "colleague", "colleague@example.com", "1990-01-05")]);
  get("contacts", [person(1, "Demo Dost", "friend", "dost@example.com", "1995-12-24"), person(2, "Demo Colleague", "colleague", "colleague@example.com", "1990-01-05")]);
  get("contacts/upcoming*", [{ contact_id: 1, contact_name: "Demo Dost", relationship: "friend", primary_email: "dost@example.com", has_email: true, date_type: "birthday", date_value: "1995-12-24", event_date: "2026-12-24", days_until: 4 }]);
  get("inbox", {
    notifications: [{ id: 1, app: "WhatsApp", title: "Demo Dost", body: "Kal shaam ko milte hain?", timestamp: ts }, { id: 2, app: "Microsoft Teams", title: "Demo Colleague", body: "Report kab tak milegi?", timestamp: ts }],
    drafts: [{ id: "d1", notification_id: 1, app: "WhatsApp", sender: "Demo Dost", message: "Kal shaam ko milte hain?", draft_reply: "Haan, kal shaam theek rahega. Kitne baje?", status: "pending", created_at: ts }],
  });
  get("devices", [device(1, "Mera Laptop", "windows", "target", true), device(2, "Mera Phone", "android", "controller", true)]);
  get("devices/activity*", []);
  get("documents/collection/**", { collection_name: "RagCollection", total_items: 2, items: [1, 2].map((n) => ({ type: "chunk", doc_id: "demo-guide.pdf", chunk_id: `c${n}`, chunk_serial_no: n, text: "Demo document ka text. ULTRON isi se sawaalon ke jawab dhoondhta hai.", word_count: 12, page_start: n, page_end: n })) });
  get("admin/users", []);
  const task = (id: string, title: string, notes: string, recurrence: string, finished: boolean) => ({ id, title, notes, due_date: now.slice(0, 10), recurrence, completed: finished, completed_for_date: finished });
  get("organizer/tasks*", { tasks: [task("t1", "Subah ki report padhna", "Har din 9 baje", "daily", true), task("t2", "Team meeting ki taiyari", "Notes aur slides", "none", false), task("t3", "Demo Dost ko birthday wish", "24 December", "none", false)] });
  cy.seedUltronAdminSession();
  cy.visit(path, {
    onBeforeLoad(win) {
      const part = (v: unknown) => btoa(JSON.stringify(v));
      const token = `${part({ alg: "HS256" })}.${part({ UserId: "qa", role: 4, exp: Math.floor(Date.now() / 1000) + 3600 })}.x`;
      for (const [k, v] of Object.entries({ nexus_token: token, nexus_refresh_token: token, user_id: "qa", operator_name: "Demo User", user_role: "admin" })) win.localStorage.setItem(k, v);
      (win as unknown as { WebSocket: unknown }).WebSocket = FakeSocket;
    },
  });
  cy.get("nav", { timeout: 25000 }).should("be.visible");
};
const shot = (id: string) => {
  cy.wait(1200); // charts and entry animations
  cy.screenshot(id, { capture: "viewport", overwrite: true });
};

describe("Demo tour", { viewportWidth: 1280, viewportHeight: 720, retries: { runMode: 1, openMode: 0 } }, () => {
  const PAGES: [string, string][] = [["home", "/"], ["tasks", "/tasks"], ["devices", "/devices"], ["remote", "/remote"], ["contacts", "/contacts"], ["files", "/files"], ["inbox", "/inbox"], ["owner", "/owner"], ["settings", "/settings"]];
  PAGES.forEach(([id, path]) => it(id, () => {
    open(path);
    if (id === "files") cy.contains("button", "View documents").click();
    shot(id);
  }));

  (["Models & Priority", "MCP Hub", "Privacy & Shield"] as const).forEach((label, i) => it(`settings ${label}`, () => {
    open("/settings");
    cy.contains("button", label).click();
    shot(`settings-${i + 1}`);
  }));

  it("chat", () => {
    open("/chat");
    cy.get('textarea[placeholder*="Message ULTRON"]').type("Tum kya kya kar sakte ho?{enter}");
    cy.contains("Main ULTRON hoon").should("be.visible");
    shot("chat");
  });

  const JOBS: [string, string, string, string, boolean][] = [
    ["song", "YouTube pe kesariya gaana chalao", "browser.open_url", "Started the first matching video in the YouTube tab", true],
    ["pause", "gaana roko", "media.control", "Paused: Kesariya", true],
    ["note", "Notepad kholo aur usme ULTRON live test likho", "recipe.notepad_note", "Wrote it in Notepad. Saved as ULTRON Note.txt on the Desktop.", true],
    ["missing", "is YouTube page mein Tournament par click karo", "ui.click_named", "'Tournament' is not on this window, so nothing was clicked. I can see: Home, Shorts, Subscriptions.", false],
  ];
  JOBS.forEach(([id, command, action, answer, ok]) => it(`job ${id}`, () => {
    open("/console");
    cy.get(BOX).should("be.enabled").type(command);
    shot(`job-${id}-1`);
    cy.then(() => { FakeSocket.script = () => [step(action, answer), ok ? done(answer) : failed(answer)]; });
    cy.contains("button", "Run").click();
    cy.contains(answer).should("be.visible");
    shot(`job-${id}-2`);
  }));
});
