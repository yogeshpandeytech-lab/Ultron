/// <reference types="cypress" />

function makeValidJwt(expOffsetSeconds = 3600): string {
  const header = btoa(JSON.stringify({ alg: "HS256", typ: "JWT" }));
  const payload = btoa(
    JSON.stringify({
      sub: "cypress-admin",
      UserId: "cypress-admin",
      role: 4,
      exp: Math.floor(Date.now() / 1000) + expOffsetSeconds,
    }),
  );
  return `${header}.${payload}.signature`;
}

describe("ULTRON Auth, Navigation & Negative Scenarios E2E", () => {
  const stubAuthenticatedShell = () => {
    cy.intercept("**/api/v1/**", { statusCode: 200, body: {} });
    cy.intercept("GET", "**/api/v1/health/live*", {
      statusCode: 200,
      body: { status: "ok", app: "ultron" },
    }).as("healthLive");
    cy.intercept("GET", "**/api/v1/ambient/briefing*", {
      statusCode: 200,
      body: {
        briefing: {
          window: "evening",
          generated_at: new Date().toISOString(),
          greeting: "Good evening, Operator. ULTRON systems nominal.",
          summary: "All pipelines online.",
          cards: [],
        },
      },
    }).as("getAmbient");
    cy.intercept("GET", "**/api/v1/organizer/tasks*", {
      statusCode: 200,
      body: { tasks: [] },
    }).as("getTasks");
    cy.intercept("GET", "**/api/v1/chat/conversations*", {
      statusCode: 200,
      body: { conversations: [] },
    }).as("getConversations");
    cy.intercept("GET", "**/api/v1/nexus/macros*", {
      statusCode: 200,
      body: { macros: [] },
    }).as("getMacros");
    cy.intercept("GET", "**/api/v1/admin/models/config*", {
      statusCode: 200,
      body: { pipelines: { chat: [], planner: [], vision: [], stt: [], tts: [], embeddings: [] } },
    }).as("getModels");
    cy.intercept("GET", "**/api/v1/admin/env*", {
      statusCode: 200,
      body: { entries: [] },
    }).as("getEnv");
    cy.intercept("GET", "**/api/v1/admin/mcp/servers*", {
      statusCode: 200,
      body: { servers: [], tools: [], statuses: {} },
    }).as("getMcp");
    cy.intercept("GET", "**/api/v1/contacts/upcoming*", {
      statusCode: 200,
      body: [],
    }).as("getUpcomingContacts");
    cy.intercept("GET", "**/api/v1/devices/activity*", {
      statusCode: 200,
      body: [],
    }).as("getDeviceActivity");
    cy.intercept("GET", "**/api/v1/devices*", {
      statusCode: 200,
      body: [],
    }).as("getDevices");
    cy.intercept("GET", "**/api/v1/admin/users*", {
      statusCode: 200,
      body: [],
    }).as("getAdminUsers");
  };

  it("Negative: Unauthenticated visits to /, /chat, /tasks, and /settings redirect to /login", () => {
    cy.clearLocalStorage();
    for (const protectedRoute of ["/", "/chat", "/tasks", "/settings"]) {
      cy.visit(protectedRoute);
      cy.location("pathname").should("eq", "/login");
      cy.get('input[name="username"]').should("be.visible");
      cy.get('input[name="password"]').should("be.visible");
    }
  });

  it("Negative: Invalid login credentials (401) displays .alert error and keeps user on /login", () => {
    cy.clearLocalStorage();
    cy.intercept("POST", "**/api/v1/auth/login", {
      statusCode: 401,
      body: { detail: "Invalid email or password" },
    }).as("loginFail");

    cy.visit("/login");
    cy.get('input[name="username"]').clear().type("wrong@ultron.local");
    cy.get('input[name="password"]').clear().type("bad-password");
    cy.get("form.auth button.primary").click();

    cy.wait("@loginFail");
    cy.get(".alert").should("be.visible").and("contain.text", "Invalid email or password");
    cy.location("pathname").should("eq", "/login");
    cy.window().then((win) => {
      expect(win.localStorage.getItem("nexus_token")).to.be.null;
    });
  });

  it("Positive: Valid login stores session, redirects to /, supports sidebar navigation, and signs out cleanly", () => {
    cy.clearLocalStorage();
    stubAuthenticatedShell();
    const token = makeValidJwt();

    cy.intercept("POST", "**/api/v1/auth/login", {
      statusCode: 200,
      body: {
        access_token: token,
        refresh_token: token,
        user: {
          id: 1,
          email: "operator@ultron.local",
          name: "Ultron Operator",
          unique_identity: "op-1",
          is_guest: false,
          role: 4,
        },
      },
    }).as("loginSuccess");

    cy.intercept("POST", "**/api/v1/auth/logout", {
      statusCode: 200,
      body: { status: "ok" },
    }).as("logoutSuccess");

    cy.visit("/login");
    cy.get('input[name="username"]').clear().type("operator@ultron.local");
    cy.get('input[name="password"]').clear().type("ValidPass123!");
    cy.get("form.auth button.primary").click();

    cy.wait("@loginSuccess");
    cy.location("pathname").should("eq", "/");
    cy.contains("h2", "Welcome back, Ultron Operator").should("be.visible");
    cy.window().then((win) => {
      expect(win.localStorage.getItem("nexus_token")).to.eq(token);
      expect(win.localStorage.getItem("user_role")).to.eq("admin");
      expect(win.localStorage.getItem("operator_email")).to.eq("operator@ultron.local");
    });

    // Positive: Sidebar navigation clicks between workspaces
    cy.get('aside.sidebar nav a[href="/chat"]').click();
    cy.location("pathname").should("eq", "/chat");
    cy.contains("h2", "Chat").should("be.visible");

    cy.get('aside.sidebar nav a[href="/tasks"]').click();
    cy.location("pathname").should("eq", "/tasks");
    cy.contains("h2", "Tasks & Routines").should("be.visible");

    cy.get('aside.sidebar nav a[href="/console"]').click();
    cy.location("pathname").should("eq", "/console");
    cy.contains("h2", "Voice & Tasks").should("be.visible");

    cy.get('aside.sidebar nav a[href="/settings"]').click();
    cy.location("pathname").should("eq", "/settings");
    cy.contains("h2", "Settings").should("be.visible");

    // Positive: Sign-out clears session and redirects back to /login
    cy.get("aside.sidebar").contains("button", /Sign out/i).click();
    cy.wait("@logoutSuccess");
    cy.location("pathname").should("eq", "/login");
    cy.window().then((win) => {
      expect(win.localStorage.getItem("nexus_token")).to.be.null;
      expect(win.localStorage.getItem("nexus_refresh_token")).to.be.null;
      expect(win.localStorage.getItem("user_id")).to.be.null;
      expect(win.localStorage.getItem("user_role")).to.be.null;
    });
  });

  it("Negative: 500 API error on task creation shows error toast cleanly without crashing the app", () => {
    stubAuthenticatedShell();
    cy.intercept("POST", "**/api/v1/organizer/tasks", {
      statusCode: 500,
      body: { detail: "Database write failed" },
    }).as("createTask500");

    cy.visit("/login");
    cy.seedUltronAdminSession();
    cy.visit("/tasks");
    cy.wait("@getTasks");

    cy.get('input[placeholder*="standup"]').first().type("Failing Task");
    cy.contains("button", /Add Task/i).click();

    cy.wait("@createTask500");
    cy.get(".toast.toast-error")
      .should("be.visible")
      .and("contain.text", "Database write failed");
    cy.contains("h2", "Tasks & Routines").should("be.visible");
    cy.get("aside.sidebar").should("be.visible");
  });
});
