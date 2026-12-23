/// <reference types="cypress" />

/**
 * Real-function checks: every option is used through the UI, then the result is read back
 * from the REAL backend (or after a reload). Nothing is stubbed except what would leave the
 * PC (greeting / reply sending) or show the owner's own notifications.
 *
 * Run only against a throwaway QA database, same flags as ultron_live_qa.cy.ts.
 */

const api = () => `${Cypress.expose("backendUrl") || "http://127.0.0.1:8000"}/api/v1`;
const describeLive = Cypress.expose("qaPassword") ? describe : describe.skip;
// Letters only: a long digit run is masked as a card number by design.
const tag = () => Date.now().toString(36).replace(/\d/g, (d) => "abcdefghij"[Number(d)]);

describeLive("ULTRON real functions through the UI", () => {
  let tokens: { access: string; refresh: string };

  const login = () =>
    cy
      .request("POST", `${api()}/auth/login`, { email: Cypress.expose("qaEmail"), password: Cypress.expose("qaPassword") })
      .then(({ body }) => {
        const d = body.data ?? body;
        return { access: d.access_token as string, refresh: d.refresh_token as string };
      });

  before(() => {
    login().then((t) => {
      tokens = t;
      // The "Owner Verified" card would cover buttons; it has its own check under Privacy.
      call("PUT", "/presence/config", { enabled: false });
    });
  });
  after(() => {
    call("PUT", "/presence/config", { enabled: true });
  });

  /** Call the real backend directly, to check what the UI action really did. */
  const call = (method: string, path: string, body?: object, headers: Record<string, string> = {}) =>
    cy.request({
      method,
      url: `${api()}${path}`,
      body,
      headers: { Authorization: `Bearer ${tokens.access}`, ...headers },
      failOnStatusCode: false,
      timeout: 120000,
    });

  const open = (path: string) =>
    cy.visit(path, {
      onBeforeLoad(win) {
        win.localStorage.setItem("nexus_token", tokens.access);
        win.localStorage.setItem("nexus_refresh_token", tokens.refresh);
        win.localStorage.setItem("user_id", "1");
        win.localStorage.setItem("operator_name", "QA Owner");
        win.localStorage.setItem("operator_email", Cypress.expose("qaEmail"));
        win.localStorage.setItem("user_role", "admin");
      },
    });

  const settings = (name: string) => {
    open("/settings");
    cy.get('[aria-label="Settings sections"]').contains("button", name).click();
  };
  const online = () => cy.contains(/Core open/i, { timeout: 30000 }).should("exist");
  const ask = (text: string) => {
    open("/chat");
    cy.contains("Connected", { timeout: 30000 }).should("be.visible");
    cy.contains("button", "+ New chat").click();
    cy.get(".composer textarea").type(`${text}{enter}`);
  };
  const answer = (text: RegExp, timeout = 90000) =>
    cy.contains(".msg.assistant:not(.pending)", text, { timeout }).should("exist");

  describe("Home", () => {
    it("engine filters narrow the list and Re-Warm really restarts the warm-up", () => {
      open("/");
      ["Infra & RAG", "STT Voice", "TTS Voice", "LLM & Vision", "All Stages"].forEach((f) => {
        cy.contains("button", f).click().should("have.class", "pipeline-chip-active");
      });
      cy.intercept("POST", "**/admin/models/warmup/trigger").as("warm");
      cy.contains("button", "Re-Warm Pipeline", { timeout: 120000 }).should("be.enabled").click();
      cy.wait("@warm").its("response.statusCode").should("be.lessThan", 300);
    });

    it("briefing counts today's open task, and can be dismissed", () => {
      const title = `QA briefing ${tag()}`;
      open("/tasks");
      cy.get('input[placeholder*="standup"]').type(title);
      cy.contains("button", "Add Task").click();
      cy.contains(title).should("be.visible");
      open("/");
      online();
      cy.contains("button", "Refresh Briefing").click();
      cy.contains(/Tasks due: [1-9]/, { timeout: 30000 }).should("be.visible");
      cy.get('button[title="Dismiss briefing"]').click();
      cy.contains("No active ambient briefing right now").should("be.visible");
      open("/tasks");
      cy.get(`[aria-label="Delete ${title}"]`).click();
      cy.contains(title).should("not.exist");
    });
  });

  describe("Tasks & Routines", () => {
    it("a daily routine shows today and tomorrow, and ticking today leaves tomorrow open", () => {
      const title = `QA routine ${tag()}`;
      const next = new Date(Date.now() + 86400000);
      const iso = new Date(next.getTime() - next.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
      const box = () => cy.get(`[aria-label="Run ${title}"]`).closest(".task-item-row").find("input[type=checkbox]");
      open("/tasks");
      cy.get('input[placeholder*="standup"]').type(title);
      cy.get('input[type="time"]').type("23:45");
      cy.contains("label", "Recurrence").find("select").select("daily");
      cy.get('input[placeholder^="Context, checklist"]').type("Carry the blue folder");
      cy.contains("button", "Add Task").click();
      cy.contains(".task-item-row", title).should("contain", "23:45").and("contain", "Carry the blue folder");
      box().click();
      box().should("be.checked");
      cy.get('[aria-label="Select task date"]').type(iso);
      cy.contains(`Schedule for ${iso}`).should("be.visible");
      cy.contains(".task-item-row", title, { timeout: 15000 }).should("be.visible");
      box().should("not.be.checked");
      cy.contains("button", "Today").click();
      cy.contains(".task-item-row", title).should("be.visible");
      box().should("be.checked");
      cy.get('button[title="Refresh tasks"]').click();
      cy.get(`[aria-label="Delete ${title}"]`).click();
      cy.contains(title).should("not.exist");
      call("GET", "/organizer/tasks").then((r) => expect(JSON.stringify(r.body)).not.to.contain(title));
    });

    it("A task's auto-run switch is saved on the backend, and its results open under it", () => {
      const title = `Cypress auto-run ${Date.now()}`;
      open("/tasks");
      cy.get('input[placeholder*="standup"]').type(title);
      cy.contains("button", "Add Task").click();
      cy.get(`[aria-label="Auto run ${title}"]`).click();
      cy.contains(`ULTRON will do "${title}" at its time`).should("be.visible");
      cy.reload();
      cy.contains(title).parents(".task-item-row").contains("Auto").should("be.visible");
      cy.get(`[aria-label="Results of ${title}"]`).click();
      cy.contains("ULTRON has not run this yet.").should("be.visible");
      cy.get(`[aria-label="Delete ${title}"]`).click();
      cy.contains(title).should("not.exist");
    });

    it("Run hands the task to ULTRON, which really does it", () => {
      const title = "Search the web for the capital of Australia";
      open("/tasks");
      online();
      cy.get('input[placeholder*="standup"]').type(title);
      cy.contains("button", "Add Task").click();
      cy.get(`[aria-label="Run ${title}"]`).first().click();
      cy.contains(`Running "${title}"`).should("be.visible");
      cy.get('nav a[href="/console"]').click();
      cy.get(".task .ok, .task .bad-text", { timeout: 150000 }).should("contain", "Canberra");
      cy.get('nav a[href="/tasks"]').click();
      cy.get(`[aria-label="Delete ${title}"]`).first().click();
    });
  });

  describe("Chat", () => {
    it("rename, search, collapse and delete a conversation", () => {
      const name = `QA talk ${tag()}`;
      ask("15 * 15");
      answer(/225/);
      cy.get('.chat-session-item.active [title="Rename session"]').click({ force: true });
      cy.get(".chat-session-item.active input").clear().type(`${name}{enter}`);
      cy.contains(".chat-session-title", name).should("be.visible");
      cy.reload();
      cy.contains(".chat-session-title", name, { timeout: 15000 }).should("be.visible");
      cy.get('[aria-label="Search chat sessions"]').type("zzz-nothing");
      cy.contains("No matching conversations.").should("be.visible");
      cy.get('[aria-label="Search chat sessions"]').clear().type(name);
      cy.get(".chat-session-item").should("have.length", 1);
      cy.get('[title="Collapse chat sidebar"]').click();
      cy.get(".chat-sidebar").should("not.exist");
      cy.get('[title="Show chat sessions"]').click();
      cy.contains(".chat-session-item", name).find('[title="Delete session"]').click({ force: true });
      cy.contains(".chat-session-title", name).should("not.exist");
      cy.reload();
      cy.contains("button", "+ New chat").should("be.visible");
      cy.contains(".chat-session-title", name).should("not.exist");
    });

    it("remembers what was said earlier in the same conversation", () => {
      ask("My parcel shelf is number 47. Just say OK.");
      cy.get(".msg.assistant .bubble:not(.pending)", { timeout: 90000 }).should("exist");
      cy.get(".dots", { timeout: 90000 }).should("not.exist");
      cy.get(".composer textarea").type("Which number is my parcel shelf?{enter}");
      cy.get(".msg.assistant .bubble:not(.pending)", { timeout: 90000 }).should("have.length.at.least", 2);
      cy.get(".dots", { timeout: 90000 }).should("not.exist");
      cy.get(".msg.assistant").last().should("contain", "47");
    });

    it("an attached picture is previewed, removable, and really understood", () => {
      const red = () => {
        const c = document.createElement("canvas");
        c.width = c.height = 240;
        const g = c.getContext("2d")!;
        g.fillStyle = "#ff0000";
        g.fillRect(0, 0, 240, 240);
        return Cypress.Buffer.from(c.toDataURL("image/png").split(",")[1], "base64");
      };
      const pick = () =>
        cy
          .get('.composer input[type="file"]')
          .selectFile({ contents: red(), fileName: "photo.png", mimeType: "image/png" }, { force: true });
      open("/chat");
      cy.contains("Connected", { timeout: 30000 });
      cy.contains("button", "+ New chat").click();
      pick();
      cy.get(".attach-preview img").should("be.visible");
      cy.get('.attach-preview [title="Remove"]').click();
      cy.get(".attach-preview").should("not.exist");
      pick();
      cy.get(".attach-preview img").should("be.visible");
      cy.get(".composer textarea").type("What single colour fills this image? Answer in English.{enter}");
      answer(/\bred\b/i, 120000);
    });
  });

  describe("Voice & Tasks", () => {
    it("voice and background switches flip and flip back", () => {
      open("/console");
      [/Zero-Cursor BG: (ON|OFF)/, /Voice On|Voice Muted/].forEach((label) => {
        cy.contains("button", label).then(($b) => {
          const old = $b.text();
          cy.wrap($b).click();
          cy.contains("button", label).should(($n) => expect($n.text()).not.to.equal(old));
          cy.contains("button", label).click();
          cy.contains("button", label).should("have.text", old);
        });
      });
    });

    it("/search runs a live web search and Clear Task empties the panel", () => {
      open("/console");
      online();
      cy.contains("button", "/search").click();
      cy.get('input[placeholder^="e.g. /search"]').should("have.value", "/search ").type("chemical symbol of gold{enter}");
      cy.get(".task .ok", { timeout: 150000 }).should("contain", "Au");
      cy.get(".task .links a").should("have.length.at.least", 1);
      cy.contains("button", "Clear Task").click();
      cy.get(".task-goal").should("not.exist");
    });

    it("STOP really ends a running task", () => {
      open("/console");
      online();
      cy.get('input[placeholder^="e.g. /search"]').type("deep research on the history of railways in India{enter}");
      cy.contains("button", "Abort Task", { timeout: 20000 }).should("be.visible");
      cy.get(".btn-emergency-stop").click();
      cy.contains("button", "Abort Task", { timeout: 20000 }).should("not.exist");
      cy.wait(6000);
      cy.contains("button", "Abort Task").should("not.exist");
      cy.get('input[placeholder^="e.g. /search"]').should("be.enabled");
    });

    it("a saved macro can be listed, replayed and deleted", () => {
      const name = `QA macro ${tag()}`;
      call("POST", "/nexus/macros", {
        name,
        goal: "Search the web for the boiling point of water",
        steps: [
          { action: "web.search", params: { query: "boiling point of water" } },
          { action: "web.search", params: { query: "boiling point of water celsius" } },
        ],
      })
        .its("status")
        .should("be.lessThan", 300);
      open("/console");
      online();
      cy.contains(".macro-row", name).contains("button", "Replay").click();
      cy.get(".task .ok, .task .bad-text", { timeout: 150000 }).should("contain", "100");
      cy.contains(".macro-row", name).find('[title^="Delete"]').click();
      cy.contains(".macro-row", name).should("not.exist");
      call("GET", "/nexus/macros").then((r) => expect(JSON.stringify(r.body)).not.to.contain(name));
    });

    it("Ctrl+Space Spotlight opens pages and closes with Esc", () => {
      open("/");
      cy.contains("h2", /Welcome back/);
      cy.get("body").trigger("keydown", { key: " ", code: "Space", ctrlKey: true, bubbles: true });
      cy.get('[aria-label="Spotlight command input"]').type("/tasks{enter}");
      cy.location("pathname").should("eq", "/tasks");
      cy.get("body").trigger("keydown", { key: " ", code: "Space", ctrlKey: true, bubbles: true });
      cy.get(".spotlight-modal").should("be.visible");
      cy.get("body").trigger("keydown", { key: "Escape", bubbles: true });
      cy.get(".spotlight-modal").should("not.exist");
    });
  });

  describe("Contacts", () => {
    it("mentor with phone and three kinds of dates is stored; greeting sends the edited text", () => {
      const name = `QA Mentor ${tag()}`;
      open("/contacts");
      cy.contains("button", "+ Add Contact").click();
      cy.get('input[placeholder="Full name or nickname"]').type(name);
      cy.contains("label", "Relationship").find("select").select("Other");
      cy.get('input[placeholder="e.g. Mentor, Neighbor"]').type("Mentor");
      cy.get('input[placeholder="email@example.com"]').type("qa.mentor@example.com");
      cy.get('input[placeholder="+1 555-0100"]').type("+91 98765 00000");
      ["birthday", "anniversary", "custom"].forEach((kind, i) => {
        cy.contains("button", "+ Add Date").click();
        cy.get(".dates-editor-container > div").eq(i).find("select").select(kind);
        cy.get(".dates-editor-container > div").eq(i).find('input[type="date"]').type(`1988-0${i + 3}-14`);
      });
      cy.get('input[placeholder^="Label (e.g."]').type("Joining day");
      cy.contains("button", "Save Contact").click();
      cy.contains("Contact created").should("be.visible");
      call("GET", `/contacts?search=${encodeURIComponent(name)}`).then(({ body }) => {
        const c = (body.data ?? body).find((x: { name: string }) => x.name === name);
        expect(c.relationship).to.eq("Mentor");
        expect(c.phone).to.contain("98765");
        expect(c.dates.map((d: { date_type: string }) => d.date_type).sort()).to.deep.eq(["anniversary", "birthday", "custom"]);
      });
      // Sending is stubbed: a test must not send a real email.
      cy.intercept("POST", "**/send-greeting", { sent: true, channel: "email", summary: "QA stub: greeting accepted" }).as("greet");
      cy.get('input[placeholder^="Search contacts"]').type(name);
      cy.contains("button", "Greet").click();
      cy.contains("label", /Message/i).find("textarea").clear().type("Happy birthday from the QA robot");
      cy.contains("button", "Send Email Now").click();
      cy.wait("@greet").its("request.body.message").should("eq", "Happy birthday from the QA robot");
      cy.contains("button", /^Delete$/).click();
      cy.contains("button", "Delete Contact").click();
      cy.contains("Contact deleted").should("be.visible");
    });

    it("a wrong vault passphrase is refused and the vault stays locked", () => {
      open("/contacts");
      cy.contains("button", "Vault Locked").click();
      cy.get('input[placeholder="Owner master passphrase"]').type("definitely-wrong-phrase");
      cy.contains("button", "Unlock Vault").click();
      cy.contains(".modal-card .alert", /invalid|locked/i, { timeout: 20000 }).should("be.visible");
      call("GET", "/owner/status").its("body.is_unlocked").should("eq", false);
    });
  });

  describe("My Files", () => {
    it("chat answers from an uploaded PDF, and from the corrected text after an edit", () => {
      const word = `ZEBRA${tag().toUpperCase()}`;
      const depot = `Depot ${tag().toUpperCase()}`; // its own name, so PDFs left by earlier runs cannot answer
      const body = `BT /F1 14 Tf 40 700 Td (The ${depot} loading bay is named ${word}.) Tj ET`;
      const objs = [
        "<</Type/Catalog/Pages 2 0 R>>",
        "<</Type/Pages/Kids[3 0 R]/Count 1>>",
        "<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
        `<</Length ${body.length}>>stream\n${body}\nendstream`,
        "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
      ];
      let pdf = "%PDF-1.4\n";
      const at = objs.map((o, i) => {
        const start = pdf.length;
        pdf += `${i + 1} 0 obj${o}endobj\n`;
        return start;
      });
      const xref = pdf.length;
      pdf += `xref\n0 6\n0000000000 65535 f \n${at.map((n) => `${String(n).padStart(10, "0")} 00000 n \n`).join("")}`;
      pdf += `trailer<</Size 6/Root 1 0 R>>\nstartxref\n${xref}\n%%EOF`;
      cy.intercept("POST", "**/documents/uploadPdf").as("upload");
      open("/files");
      cy.get('input[type="file"]').selectFile({ contents: Cypress.Buffer.from("hello"), fileName: "notes.txt", mimeType: "text/plain" });
      cy.contains("Only PDF files are supported").should("be.visible");
      cy.get('input[type="file"]').selectFile({ contents: Cypress.Buffer.from(pdf), fileName: "depot.pdf", mimeType: "application/pdf" });
      cy.wait("@upload", { requestTimeout: 30000, responseTimeout: 200000 }).then(({ response }) => {
        const id: string = (response?.body.data ?? response?.body).id;
        ask(`According to my uploaded PDF, what is the ${depot} loading bay named?`);
        answer(new RegExp(word), 120000);
        open("/files");
        cy.contains("button", "View documents").click();
        cy.contains("button", id, { timeout: 20000 }).click();
        cy.contains(".chunk button", "Edit").click();
        cy.get(".modal-body textarea").clear().type(`The ${depot} loading bay is named TIGERLILY.`);
        cy.contains(".modal-body button", "Save").click();
        cy.contains("Chunk updated", { timeout: 60000 }).should("be.visible");
        ask(`According to my uploaded PDF, what is the ${depot} loading bay named now?`);
        answer(/TIGERLILY/i, 120000);
        open("/files");
        cy.contains("button", "View documents").click();
        cy.on("window:confirm", () => true);
        cy.contains("button", id, { timeout: 20000 }).parent().parent().find("button.danger-btn").click();
        cy.contains("button", id, { timeout: 20000 }).should("not.exist");
      });
    });
  });

  describe("Inbox", () => {
    it("Deep Analyze drafts a reply, and the draft can be edited and dismissed", () => {
      const who = `Priya ${tag()}`;
      // Only the owner's own notifications are replaced; drafts and the analysis are real.
      cy.intercept("GET", "**/api/v1/inbox", (req) =>
        req.continue((res) => {
          res.body.notifications = [
            {
              id: `qa-${who}`,
              app: "Teams",
              title: who,
              body: "Urgent: can you please confirm the 4 pm client meeting today?",
              timestamp: Math.floor(Date.now() / 1000),
            },
          ];
          res.body.drafts = (res.body.drafts ?? []).filter((d: { sender: string }) => d.sender === who);
        }),
      );
      open("/inbox");
      cy.contains(who).should("be.visible");
      cy.contains("button", "Deep Analyze").click();
      cy.contains("Deep Summary", { timeout: 120000 }).should("be.visible");
      cy.contains("label", "Recommended Reply").find("textarea").invoke("val").should("have.length.greaterThan", 3);
      cy.contains("button", /^\s*Close\s*$/).click();
      cy.contains("button", "Send on My Order", { timeout: 15000 }).should("be.visible");
      cy.get(".card textarea").first().clear().type("Yes, 4 pm is confirmed.").should("have.value", "Yes, 4 pm is confirmed.");
      cy.get(".card").contains("button", /^\s*Dismiss\s*$/).click();
      cy.contains("button", "Send on My Order").should("not.exist");
    });
  });

  describe("Devices and Remote", () => {
    it("pair this browser with a PC by code, see it in Remote, then revoke both", () => {
      const pc = `qa-pc-${tag()}`;
      let secret = "";
      cy.on("window:confirm", () => true);
      open("/devices");
      cy.get(".this-device-actions button", { timeout: 15000 }).should("be.enabled").click();
      cy.get(".secret-dialog", { timeout: 15000 }).within(() => {
        cy.contains("button", "I Saved It").should("be.disabled");
        cy.get("input[type=checkbox]").check();
        cy.contains("button", "I Saved It").click();
      });
      cy.get('input[placeholder^="8-digit code"]').type("00000000");
      cy.contains("button", "Link to Target").click();
      cy.contains(/Pairing confirmation failed/).should("be.visible");
      call("POST", "/devices/register", {
        device_id: pc,
        device_name: "QA Test PC",
        platform: "windows",
        role: "target",
        permissions: { view_screen: false, control: false, files: false },
      }).then((r) => {
        secret = r.body.device_secret ?? r.body.data?.device_secret;
        expect(typeof secret, "target got a secret").to.eq("string");
        call("POST", "/devices/pair/start", { device_id: pc }, { "X-Device-Secret": secret }).then((p) => {
          cy.get('input[placeholder^="8-digit code"]').clear().type(p.body.code);
          cy.contains("button", "Link to Target").click();
          cy.contains(/pending target device approval/i, { timeout: 15000 }).should("be.visible");
        });
      });
      cy.get(".this-device-info .mono-badge")
        .invoke("text")
        .then((t) => {
          const mine = t.replace("ID:", "").trim();
          call("POST", "/devices/pair/approve", { controller_device_id: mine, target_device_id: pc }, { "X-Device-Secret": secret })
            .its("body.status")
            .should("eq", "active");
        });
      cy.get('[title="Refresh device fleet"]').click();
      cy.get(".this-device-actions").contains("ACTIVE", { timeout: 15000 }).should("be.visible");
      cy.contains("PAIRING_APPROVED").should("exist");
      open("/remote");
      cy.get("#target-select").should("contain", "QA Test PC").select(pc);
      cy.contains("button", "Connect Controller").click();
      cy.contains("button", "Disconnect", { timeout: 30000 }).should("be.visible");
      cy.get(".remote-task-input").type("open notepad");
      cy.contains("button", "Send Task").click();
      // The PC is switched off, so the user must be told instead of waiting for ever.
      cy.contains(".remote-task-status-row, .toast, .alert, .remote-error", /offline|not connected|unavailable|not online/i, {
        timeout: 30000,
      }).should("be.visible");
      cy.contains("button", "Disconnect").click();
      cy.contains("button", "Connect Controller").should("be.visible");
      open("/devices");
      cy.contains("tr", pc).contains("button", "Revoke").click();
      cy.contains("tr", pc).should("contain", "revoked");
      cy.contains("tr", "THIS DEVICE").contains("button", "Revoke").click();
      cy.contains("tr", "THIS DEVICE").should("contain", "revoked");
    });
  });

  describe("Owner Settings", () => {
    it("the chat feature switch is stored and survives a reload", () => {
      const isOn = () =>
        call("GET", "/features/getAllfeatures").then(
          (r) => r.body.data.find((f: { feature_name: string }) => f.feature_name === "nexus.chat").is_active,
        );
      const sw = () => {
        cy.contains(".tabs button", "Features").click();
        return cy.contains("label", "nexus.chat").find("input");
      };
      open("/owner");
      sw().should("be.checked").click();
      cy.contains("label", "nexus.chat").find("input").should("not.be.checked");
      isOn().should("eq", false);
      cy.reload();
      sw().should("not.be.checked").click();
      cy.contains("label", "nexus.chat").find("input").should("be.checked");
      isOn().should("eq", true);
    });

    it("chat logs show today's messages of the chosen user", () => {
      open("/owner");
      cy.contains(".tabs button", "Chat logs").click();
      cy.contains("button", "Load").should("be.disabled");
      cy.get(".card select").select("QA Owner");
      cy.contains("button", "Load").click();
      cy.get(".log-msg", { timeout: 20000 }).should("have.length.at.least", 1);
    });
  });

  describe("Settings", () => {
    it("General: theme and wake word are remembered, connection test answers, conversation resets", () => {
      open("/settings");
      cy.contains("button", "Light").click();
      cy.reload();
      cy.contains("button", "Light").should("have.class", "primary");
      cy.contains("button", "Dark").click().should("have.class", "primary");
      cy.contains("label", "Wake Word")
        .find("input")
        .then(($i) => {
          const was = $i.prop("checked");
          cy.wrap($i).click();
          cy.reload();
          cy.contains("label", "Wake Word").find("input").should(was ? "not.be.checked" : "be.checked").click();
        });
      cy.contains("button", "Test connection").click().parent().find(".muted").should("not.be.empty");
      cy.contains("button", "Reset conversation").click();
      cy.contains("Done. Open Chat").should("be.visible");
    });

    it("Security: mismatched and wrong passwords are refused", () => {
      settings("Security");
      const fill = (cur: string, n1: string, n2: string) => {
        cy.get('input[placeholder="Enter current password"]').clear().type(cur);
        cy.get('input[placeholder="Enter at least 8 characters"]').clear().type(n1);
        cy.get('input[placeholder="Repeat new password"]').clear().type(n2);
        cy.contains("button", "Update password").click();
      };
      fill("Wrong#Pass123", "Brand#New456", "Other#New456");
      cy.contains("do not match").should("be.visible");
      fill("Wrong#Pass123", "Brand#New456", "Brand#New456");
      cy.contains("do not match").should("not.exist");
      cy.get("form .alert", { timeout: 15000 }).should("be.visible");
      login().its("access").should("be.a", "string");
    });

    it("Privacy: allow-list entry is stored on the server; presence switch is kept", () => {
      const lists = () => call("GET", "/owner/privacy-settings").then((r) => JSON.stringify(r.body.allowlist));
      const presence = () => cy.get('[aria-label="Enable Owner Vision Presence"]', { timeout: 15000 });
      settings("Privacy & Shield");
      cy.get('input[placeholder="App name or title keyword"]').type("qaallowed").closest("div").contains("button", "Add").click();
      cy.contains("span", "qaallowed").should("be.visible");
      cy.wait(800);
      lists().should("contain", "qaallowed");
      cy.contains("span", "qaallowed").find("button").click();
      cy.wait(800);
      lists().should("not.contain", "qaallowed");
      presence().then(($i) => {
        const was = $i.prop("checked");
        cy.wrap($i).click();
        presence().should(was ? "not.be.checked" : "be.checked").and("be.enabled");
        call("GET", "/presence/status").its("body.enabled").should("eq", !was);
        presence().click();
        presence().should(was ? "be.checked" : "not.be.checked");
      });
    });

    it("Persona: presets are saved, a bad nickname is blocked, Reset Tone returns to serious", () => {
      const state = () => call("GET", "/owner/persona").then((r) => r.body.data ?? r.body);
      const save = () => {
        cy.contains("button", "Save Persona").click();
        cy.wait(1000);
      };
      settings("Persona");
      cy.contains("button", "Executive Assistant").click();
      save();
      state().should("include", { roast_level: 0, primary_language: "english", banter_while_working: false });
      cy.contains("button", "Friendly Companion").click();
      cy.contains("label", "Banter while working").find("input").should("be.checked").uncheck();
      save();
      state().should("include", { roast_level: 1, primary_language: "hinglish", banter_while_working: false });
      cy.get('input[placeholder^="e.g. Boss"]').clear().type("Bad@Name");
      cy.contains("button", "Save Persona").should("be.disabled");
      cy.get('input[placeholder^="e.g. Boss"]').clear().type("Boss");
      cy.contains("button", "Reset Tone").click();
      cy.wait(1000);
      state().its("roast_level").should("eq", 0);
    });

    it("Models: order, on/off and a custom model are saved and put back; Test really calls a model", () => {
      const chain = () =>
        call("GET", "/admin/models/config").then((r) => {
          const d = r.body.data ?? r.body;
          return (d.pipelines ?? d).chat as { model: string; enabled: boolean }[];
        });
      const names = (c: { model: string }[]) => c.map((m) => m.model);
      const save = () => {
        cy.contains("button", "Save Priority Order *").click();
        cy.contains("button", /^\s*Saved\s*$/, { timeout: 20000 }).should("be.visible");
      };
      const row = (i: number) => cy.get(".priority-row").eq(i);
      settings("Models & Priority");
      cy.get(".priority-row", { timeout: 20000 }).should("have.length.at.least", 2);
      chain().then((before) => {
        row(1).find('[title="Move Up"]').click();
        row(1).contains("label", "Enabled").find("input").click();
        save();
        chain().then((now) => {
          expect(now[0].model).to.eq(before[1].model);
          expect(now[1].enabled).to.eq(!before[0].enabled);
        });
        row(1).contains("label", "Enabled").find("input").click();
        row(0).find('[title="Move Down"]').click();
        save();
        chain().then((now) => expect(names(now)).to.deep.eq(names(before)));
        row(0).contains("button", "Test").click();
        row(0).find(".test-result-pill", { timeout: 60000 }).should("contain", "OK (");

        cy.get("#custom-provider").select("ollama");
        cy.get("body").then(($b) => {
          if ($b.find("#custom-model-select").length) cy.get("#custom-model-select").select("__custom__");
        });
        cy.get("#custom-model-id").clear().type("qa-model:none");
        cy.contains("button", "+ Add to chat").click();
        const mine = () => cy.contains(".priority-row", "qa-model:none");
        mine().contains("button", "Test").click();
        mine().find(".test-result-pill", { timeout: 60000 }).should("have.class", "bad");
        save();
        chain().then((now) => expect(names(now)).to.include("qa-model:none"));
        mine().find('[title="Remove"]').click();
        save();
        chain().then((now) => expect(names(now)).to.deep.eq(names(before)));
      });
      ["Planner & Tools", "Vision", "Speech-to-Text", "Text-to-Speech", "Embeddings"].forEach((p) => {
        cy.get('[aria-label="Model pipelines"]').contains("button", p).click().should("have.attr", "aria-pressed", "true");
      });
    });

    it("Environment: a key is created, changed and deleted in .env", () => {
      const key = `QA_VAR_${tag().toUpperCase()}`;
      // Returns "" when the key is not there. Never touches a real .env.
      const value = () =>
        call("GET", "/admin/env").then((r) => {
          const d = r.body.data ?? r.body;
          expect(d.env_path, "QA copy of .env").to.contain("be_copy");
          return String(d.entries.find((e: { key: string }) => e.key === key)?.value ?? "");
        });
      const save = () => {
        cy.contains("button", /Save & Hot-Reload \.env \(1\)/).click();
        cy.contains("button", /^\s*Save & Hot-Reload \.env\s*$/, { timeout: 20000 }).should("be.disabled");
      };
      value().should("eq", "");
      settings("Environment");
      cy.get("#new-env-key", { timeout: 20000 }).type(key);
      cy.get("#new-env-val").type("first-value");
      cy.contains("button", "+ Add Variable").click();
      save();
      value().should("eq", "first-value");
      cy.get("#env-search-input").clear().type(key);
      cy.get(".env-row").should("have.length", 1).find("input").clear().type("second-value");
      save();
      value().should("eq", "second-value");
      cy.on("window:confirm", () => true);
      cy.get(".env-row").contains("button", "Delete").click();
      cy.contains("No environment variables match").should("be.visible");
      value().should("eq", "");
      cy.get("#env-search-input").clear();
      cy.get('[aria-label="Environment categories"]').contains("button", "Email").click();
      cy.get(".env-row").should("have.length.at.least", 1);
    });

    it("Plugins: test a server, inspect and switch a tool, add / edit / delete a server", () => {
      const name = `QA Plugin ${tag()}`;
      const all = () => call("GET", "/admin/mcp/servers").then((r) => JSON.stringify(r.body));
      const time = () => cy.contains(".mcp-server-card", "mcp_server_time", { timeout: 20000 });
      const mine = () => cy.contains(".mcp-server-card", name, { timeout: 60000 });
      settings("MCP Hub");
      time().contains("button", "Test Connection").click();
      time().contains("connected (", { timeout: 60000 }).should("exist");
      time().contains(".mcp-tool-chip-title", "get_current_time").click();
      cy.contains("Parameters Schema").should("be.visible");
      cy.contains("button", /^\s*Close\s*$/).click();
      time().find('[aria-label="Toggle get_current_time"]').click();
      cy.contains("get_current_time disabled").should("be.visible");
      time().find('[aria-label="Toggle get_current_time"]').should("not.be.checked").click();
      cy.contains("get_current_time enabled").should("be.visible");

      call("GET", "/admin/env").then((r) => expect((r.body.data ?? r.body).env_path).to.contain("be_copy"));
      cy.get("#mcp-srv-name").type(name);
      cy.get("#mcp-srv-cmd").type("qa-command-that-does-not-exist");
      cy.contains("button", "+ Add Env Var").click();
      cy.get('input[placeholder="ENV_KEY"]').type("QA_PLUGIN_TOKEN");
      cy.get('input[placeholder="ENV_KEY"]').parent().find('input[placeholder="Value"]').type("qa-secret-9911");
      cy.contains("button", "+ Add MCP Server").click();
      mine().should("exist");
      all().should("not.contain", "qa-secret-9911");
      call("GET", "/admin/env").then((r) => {
        const keys = (r.body.data ?? r.body).entries.map((e: { key: string }) => e.key);
        expect(keys.includes("QA_PLUGIN_TOKEN"), "plugin key is saved in .env").to.eq(true);
      });
      mine().contains("button", "Test Connection").click();
      mine().find(".bad-text", { timeout: 60000 }).should("be.visible");
      mine().contains("button", "Edit").click();
      cy.get("#mcp-srv-timeout").clear().type("12");
      cy.contains("button", "Save Server Changes").click();
      cy.contains("button", "+ Add MCP Server", { timeout: 60000 }).should("be.visible");
      all().should("contain", name);
      cy.on("window:confirm", () => true);
      mine().find('[title^="Remove"]').click();
      cy.contains(".mcp-server-card", name, { timeout: 30000 }).should("not.exist");
      all().should("not.contain", name);
      cy.get('input[placeholder^="Search plugins on internet"]').clear().type("github{enter}");
      cy.contains("button", /\+ Connect|Reconnect/, { timeout: 40000 }).should("exist");
    });

    it("Swarm: privacy lock, halt, custom agent, and a real delegation in the ledger", () => {
      const state = () => call("GET", "/admin/swarm/agents").then((r) => r.body);
      const name = `QA Auditor ${tag()}`;
      const card = () => cy.contains("strong", name).closest(".swarm-agent-grid > div");
      call("PUT", "/admin/governor/policy", { privacy_mode: "balanced" });
      settings("Swarm");
      cy.contains("button", "Local-Only Lock").click();
      cy.contains("Local-Only Lock enabled").should("be.visible");
      state().its("governor.privacy_mode").should("eq", "local_only");
      cy.contains("button", "Balanced").click();
      cy.contains("Balanced privacy mode enabled").should("be.visible");
      cy.get('[aria-label="Halt reason"]').type("QA drill");
      cy.contains("button", "HALT ALL AIs").click();
      cy.contains("QA drill").should("be.visible");
      cy.get('[aria-label="Swarm test goal"]').type("List three safe uses of a hammer");
      cy.contains("button", "Run Swarm").should("be.disabled");
      cy.contains("button", "RESUME AIs").click();

      cy.contains("button", "+ Add Custom A2A Agent").click();
      cy.get('input[placeholder="e.g. Security Auditor"]').type(name);
      cy.contains("button", "Save Custom Agent").click();
      card().find("input[type=checkbox]").click();
      cy.contains(`${name} disabled`).should("be.visible");
      state().then((b) => expect(b.agents.find((a: { name: string }) => a.name === name).enabled).to.eq(false));
      cy.on("window:confirm", () => true);
      card().find('[title^="Remove"]').click();
      cy.contains("strong", name).should("not.exist");
      state().then((b) => expect(b.agents.map((a: { name: string }) => a.name)).not.to.include(name));

      cy.contains("button", "Run Swarm").should("be.enabled").click();
      cy.contains("Cross-AI Verifier:", { timeout: 180000 }).should("be.visible");
      cy.get(".swarm-subtask-item").should("have.length.at.least", 1);
      cy.get(".swarm-ledger-table").should("contain", "hammer");
    });
  });

  describe("Sign in and out", () => {
    it("wrong password is refused; right password signs in; sign out locks the app", () => {
      cy.visit("/login");
      cy.get('input[type="email"]').clear().type(Cypress.expose("qaEmail"));
      cy.get('input[type="password"]').clear().type("Wrong#Pass123");
      cy.contains("button", "Sign in").click();
      cy.get(".alert", { timeout: 15000 }).should("be.visible");
      cy.location("pathname").should("eq", "/login");
      cy.get('input[type="password"]').clear().type(Cypress.expose("qaPassword"), { log: false });
      cy.contains("label", "Remember password").find("input").uncheck();
      cy.contains("button", "Sign in").click();
      cy.contains("h2", /Welcome back/, { timeout: 20000 }).should("be.visible");
      cy.contains("button", "Sign out").click();
      cy.location("pathname").should("eq", "/login");
      cy.visit("/contacts");
      cy.location("pathname").should("eq", "/login");
    });

    it("forgot password gives a neutral answer for an unknown email", () => {
      cy.visit("/login");
      cy.contains("a", "Forgot password?").click();
      cy.get('input[type="email"]').type("nobody.qa@example.com");
      cy.contains("button", "Send reset link").click();
      cy.get(".ok", { timeout: 20000 }).should("be.visible");
      cy.contains("a", "Back to sign in").click();
      cy.location("pathname").should("eq", "/login");
    });
  });
});
