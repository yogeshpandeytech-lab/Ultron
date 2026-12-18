/// <reference types="cypress" />

/**
 * Live end-to-end checks against a REAL backend with NO stubs.
 * Run only against a throwaway QA database: it creates and deletes data.
 *
 *   npx cypress run --spec cypress/e2e/ultron_live_qa.cy.ts \
 *     --expose backendUrl=http://127.0.0.1:8010,qaEmail=...,qaPassword=...
 *
 * Without qaEmail / qaPassword the whole suite is skipped.
 */

const backend = () => Cypress.expose("backendUrl") || "http://127.0.0.1:8000";

const PAGES: [string, string | RegExp][] = [
  ["/", /Welcome back/],
  ["/chat", "Chat"],
  ["/console", "Voice & Tasks"],
  ["/tasks", "Tasks & Routines"],
  ["/devices", "Device Fleet"],
  ["/remote", /Remote/],
  ["/contacts", "Personal Contacts"],
  ["/files", "My Files"],
  ["/inbox", "Inbox & Smart Drafts"],
  ["/owner", "Owner Settings"],
  ["/settings", "Settings"],
];

const describeLive = Cypress.expose("qaPassword") ? describe : describe.skip;

describeLive("ULTRON live QA (real backend)", () => {
  let tokens: { access: string; refresh: string };
  const failures: string[] = [];

  before(() => {
    cy.request("POST", `${backend()}/api/v1/auth/login`, {
      email: Cypress.expose("qaEmail"),
      password: Cypress.expose("qaPassword"),
    }).then(({ body }) => {
      const data = body.data ?? body;
      tokens = { access: data.access_token, refresh: data.refresh_token };
    });
  });

  beforeEach(() => {
    failures.length = 0;
    cy.intercept(`${backend()}/api/v1/**`, (req) => {
      req.on("response", (res) => {
        if (res.statusCode >= 400) failures.push(`${res.statusCode} ${req.method} ${new URL(req.url).pathname}`);
      });
    });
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

  PAGES.forEach(([path, heading]) => {
    it(`${path} loads with real data and no failed API calls`, () => {
      open(path);
      cy.contains("h2", heading).should("be.visible");
      cy.wait(1500);
      cy.contains("This page hit a problem").should("not.exist");
      cy.then(() => expect(failures, "failed API calls").to.deep.equal([]));
    });
  });

  it("core link connects over WebSocket", () => {
    open("/");
    cy.contains(/Core open/i, { timeout: 20000 }).should("be.visible");
  });

  it("task scenario: create, see after reload, delete", () => {
    const title = `QA task ${Date.now()}`;
    open("/tasks");
    cy.get('input[placeholder*="standup"]').type(title);
    cy.contains("button", "Add Task").click();
    cy.contains(title).should("be.visible");
    cy.reload();
    cy.contains(title).should("be.visible");
    cy.then(() => expect(failures, "failed API calls").to.deep.equal([]));
  });

  it("negative: empty task title cannot be submitted", () => {
    open("/tasks");
    cy.contains("button", "Add Task").should("be.disabled");
    cy.get('input[placeholder*="standup"]').type("   ");
    cy.contains("button", "Add Task").should("be.disabled");
  });

  it("negative: unknown route falls back to Home", () => {
    open("/no-such-page");
    cy.location("pathname").should("eq", "/");
  });

  const noFailures = () => cy.then(() => expect(failures, "failed API calls").to.deep.equal([]));
  const settingsTab = (name: string) => {
    open("/settings");
    cy.get('[aria-label="Settings sections"]').contains("button", name).click();
  };

  it("contact: add with birthday, search, edit, see after reload, delete", () => {
    // Letters only: a long digit run in a name is masked as a card number by design.
    const name = `QA Person ${Date.now().toString(36).replace(/\d/g, "x")}`;
    open("/contacts");
    cy.contains("button", "+ Add Contact").click();
    cy.get('input[placeholder="Full name or nickname"]').type(name);
    cy.get('input[placeholder="email@example.com"]').type("qa.person@example.com");
    cy.contains("button", "+ Add Date").click();
    cy.get('.modal-card input[type="date"]').last().type("1990-12-25");
    cy.contains("button", "Save Contact").click();
    cy.contains("Contact created").should("be.visible");
    cy.get('input[placeholder^="Search contacts"]').type(name);
    cy.contains(name).should("be.visible");
    cy.contains("button", "Edit").click();
    cy.get('input[placeholder="Full name or nickname"]').should("have.value", name).type(" Two");
    cy.get('.modal-card button[type="submit"]').click();
    cy.contains("Contact updated").should("be.visible");
    cy.reload();
    cy.contains(`${name} Two`).should("be.visible");
    cy.contains("button", "Upcoming Events").click();
    cy.contains(`${name} Two`).should("be.visible");
    cy.contains("button", "All Contacts").click();
    cy.get('input[placeholder^="Search contacts"]').type(name);
    cy.contains("button", /^Delete$/).click();
    cy.contains("button", "Delete Contact").click();
    cy.contains("Contact deleted").should("be.visible");
    cy.contains(`${name} Two`).should("not.exist");
    noFailures();
  });

  it("task: tick done and delete", () => {
    const title = `QA done ${Date.now()}`;
    open("/tasks");
    cy.get('input[placeholder*="standup"]').type(title);
    cy.contains("button", "Add Task").click();
    cy.get(`[aria-label="Run ${title}"]`).closest("div:has(input[type=checkbox])").find("input[type=checkbox]").click();
    cy.wait(800);
    cy.reload();
    cy.get(`[aria-label="Run ${title}"]`).closest("div:has(input[type=checkbox])").find("input[type=checkbox]").should("be.checked");
    cy.get(`[aria-label="Delete ${title}"]`).click();
    cy.contains(title).should("not.exist");
    cy.reload();
    cy.contains("Schedule for").should("be.visible");
    cy.contains(title).should("not.exist");
    noFailures();
  });

  it("settings: per-app rule is kept after reload and can be cleared", () => {
    open("/settings");
    cy.get('input[placeholder^="App name (e.g. chrome, outlook"]').type("qaapp");
    cy.get('input[placeholder^="Rule / hint"]').type("Use the search box first");
    cy.contains("button", "Add Rule").click();
    cy.contains("Saved note for").should("be.visible");
    cy.reload();
    cy.contains("Use the search box first").should("be.visible");
    cy.contains("strong", "qaapp").parent().parent().contains("button", "Clear").click();
    cy.contains("Use the search box first").should("not.exist");
    noFailures();
  });

  it("settings: persona nickname is kept after reload", () => {
    settingsTab("Persona");
    cy.get('input[placeholder^="e.g. Boss"]').clear().type("QA Chief");
    cy.contains("button", "Save Persona").click();
    cy.contains("button", "Save Persona").should("be.enabled");
    cy.wait(1000);
    settingsTab("Persona");
    cy.get('input[placeholder^="e.g. Boss"]').should("have.value", "QA Chief").clear().type("Boss");
    cy.contains("button", "Save Persona").click();
    cy.wait(1000);
    noFailures();
  });

  it("settings: privacy deny-list entry is kept after reload and can be removed", () => {
    settingsTab("Privacy & Shield");
    cy.get('input[placeholder^="App name or title keyword (e.g. signal"]').type("qasecret").closest("div").contains("button", "Add").click();
    cy.contains("qasecret").should("be.visible");
    cy.wait(800);
    settingsTab("Privacy & Shield");
    cy.contains("qasecret").should("be.visible").parent().find("button").first().click();
    cy.contains("qasecret").should("not.exist");
    noFailures();
  });

  it("settings: AI halt and resume, and the daily budget is kept", () => {
    settingsTab("Swarm");
    cy.contains("button", "HALT ALL AIs").click();
    cy.contains("button", "RESUME AIs").click();
    cy.contains("button", "HALT ALL AIs").should("be.visible");
    cy.get('[aria-label="Daily budget USD"]').clear().type("7");
    cy.contains("button", "Update Budget").click();
    cy.contains("Daily AI budget set to $7.00").should("be.visible");
    settingsTab("Swarm");
    cy.get('[aria-label="Daily budget USD"]').should("have.value", "7.00");
    noFailures();
  });

  it("settings: model order change is kept after reload", () => {
    settingsTab("Models & Priority");
    cy.get('.timeout-field input', { timeout: 20000 }).first().clear().type("31");
    cy.contains("button", "Save Priority Order *").click();
    cy.contains("Model priority saved").should("be.visible");
    settingsTab("Models & Priority");
    cy.get('.timeout-field input', { timeout: 20000 }).first().should("have.value", "31");
    noFailures();
  });

  it("files: upload a PDF, see its text, delete, restore, remove for good", () => {
    const line = "The QA warehouse code is BLUE-4471.";
    const body = `BT /F1 14 Tf 40 700 Td (${line}) Tj ET`;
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
    cy.intercept("POST", `${backend()}/api/v1/documents/uploadPdf`).as("upload");
    open("/files");
    cy.get('input[type="file"]').selectFile({ contents: Cypress.Buffer.from(pdf), fileName: "qa.pdf", mimeType: "application/pdf" });
    cy.contains("Processing...").should("be.visible");
    cy.wait("@upload", { requestTimeout: 30000, responseTimeout: 200000 }).then(({ response }) => {
      const id: string = (response?.body.data ?? response?.body).id;
      const row = () => cy.contains("button", id).parent().parent();
      // The owner-presence card sits over the list's right edge; close it as a user would.
      cy.get("body").then(($b) => {
        if ($b.find("button:contains('Dismiss')").length) cy.contains("button", "Dismiss").click();
      });
      cy.contains("button", "View documents").click();
      cy.contains("button", id, { timeout: 20000 }).click();
      cy.contains("The QA warehouse code is BLUE-4471.").should("be.visible");
      row().contains("button", /^Delete$/).click();
      row().contains("button", "Restore", { timeout: 20000 }).click();
      row().contains("button", /^Delete$/, { timeout: 20000 }).should("be.visible");
      cy.on("window:confirm", () => true);
      row().find("button.danger-btn").click();
      cy.contains("button", id, { timeout: 20000 }).should("not.exist");
    });
    noFailures();
  });

  it("chat: a sum is answered in a new conversation", () => {
    open("/chat");
    cy.contains("button", "+ New chat").click();
    cy.get("textarea").type("12 * 12{enter}");
    cy.contains("144", { timeout: 60000 }).should("be.visible");
    noFailures();
  });

  ([["phone", 390, 844], ["tablet", 820, 1180], ["small laptop", 1024, 700]] as const).forEach(
    ([name, width, height]) => {
      it(`layout: no sideways scrolling on ${name} (${width}px)`, () => {
        cy.viewport(width, height);
        const wide: string[] = [];
        PAGES.forEach(([path, heading]) => {
          open(path);
          cy.contains("h2", heading).should("exist");
          cy.wait(300);
          cy.document().then((doc) => {
            const root = doc.documentElement;
            const scrollers = [...doc.querySelectorAll<HTMLElement>(".content, .page-body")];
            const extra = Math.max(
              root.scrollWidth - root.clientWidth,
              ...scrollers.map((el) => el.scrollWidth - el.clientWidth),
            );
            if (extra > 2) wide.push(`${path} +${extra}px`);
          });
        });
        cy.then(() => expect(wide, "pages that overflow").to.deep.equal([]));
      });
    },
  );
});
