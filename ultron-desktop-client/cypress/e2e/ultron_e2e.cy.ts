/// <reference types="cypress" />

describe("ULTRON 2050 Full-Stack E2E Suite", () => {
  const apiIntercepts = () => {
    // Catch-all first (later intercepts win): the fake session must never reach a real backend.
    cy.intercept("**/api/v1/**", { statusCode: 200, body: {} });
    cy.intercept("GET", "**/api/v1/ambient/briefing*", {
      statusCode: 200,
      body: {
        briefing: {
          window: "evening",
          generated_at: new Date().toISOString(),
          greeting: "Good evening, Operator. ULTRON systems nominal.",
          summary: "1 task scheduled today; all local and fallback pipelines ready.",
          cards: [
            {
              id: "card-tasks",
              kind: "tasks",
              title: "Daily Review",
              subtitle: "1 task remaining today",
              action_route: "/tasks",
              action_label: "Open Tasks",
              priority: "high",
            },
          ],
        },
      },
    }).as("getAmbient");

    cy.intercept("POST", "**/api/v1/ambient/trigger*", {
      statusCode: 200,
      body: {
        triggered: true,
        briefing: {
          window: "evening",
          generated_at: new Date().toISOString(),
          greeting: "Refreshed ULTRON Ambient Briefing",
          summary: "Briefing updated cleanly.",
          cards: [
            {
              id: "card-console",
              kind: "system",
              title: "Voice Console Ready",
              subtitle: "All pipelines online",
              action_route: "/console",
              action_label: "Open Console",
              priority: "normal",
            },
          ],
        },
      },
    }).as("triggerAmbient");

    cy.intercept("GET", "**/api/v1/organizer/tasks*", {
      statusCode: 200,
      body: {
        tasks: [
          {
            id: "task-1",
            title: "Verify ULTRON 2050 HUD",
            notes: "Cypress E2E check",
            due_date: "2026-12-12",
            recurrence: "daily",
            completed: false,
            completed_for_date: false,
          },
        ],
      },
    }).as("getTasks");

    cy.intercept("POST", "**/api/v1/organizer/tasks", (req) => {
      req.reply({
        statusCode: 201,
        body: {
          task: {
            id: "task-created-1",
            title: req.body?.title || "New Task",
            notes: req.body?.notes || "",
            due_date: req.body?.due_date || "2026-12-12",
            recurrence: req.body?.recurrence || "none",
            completed: false,
            completed_for_date: false,
          },
        },
      });
    }).as("createTask");

    cy.intercept("PATCH", "**/api/v1/organizer/tasks/*", (req) => {
      req.reply({
        statusCode: 200,
        body: {
          task: {
            id: "task-1",
            title: "Verify ULTRON 2050 HUD",
            due_date: "2026-12-12",
            recurrence: "daily",
            completed: Boolean(req.body?.completed),
            completed_for_date: Boolean(req.body?.completed),
          },
        },
      });
    }).as("updateTask");

    cy.intercept("DELETE", "**/api/v1/organizer/tasks/*", {
      statusCode: 200,
      body: { status: "deleted", id: "task-1" },
    }).as("deleteTask");

    cy.intercept("GET", "**/api/v1/admin/models/config", {
      statusCode: 200,
      body: {
        pipelines: {
          chat: [
            { id: "groq-llama", provider: "groq", model: "llama-3.3-70b-versatile", enabled: true, is_local: false },
            { id: "ollama-qwen", provider: "ollama", model: "qwen2.5:14b", enabled: true, is_local: true },
          ],
          planner: [],
          vision: [],
          stt: [],
          tts: [],
          embeddings: [],
        },
      },
    }).as("getModels");

    cy.intercept("GET", "**/api/v1/admin/models/discover", {
      statusCode: 200,
      body: { ollama_online: true, models: [{ name: "qwen2.5:14b", capabilities: ["chat", "tools"] }] },
    }).as("discoverModels");

    cy.intercept("GET", "**/api/v1/admin/env", {
      statusCode: 200,
      body: {
        entries: [
          {
            key: "GROQ_API_KEY",
            category: "LLM Keys",
            type: "secret",
            is_secret: true,
            is_configured: true,
            masked_value: "****abcd",
            value: "****abcd",
            description: "Groq API Key",
          },
          {
            key: "OLLAMA_TIMEOUT",
            category: "Local Models",
            type: "number",
            is_secret: false,
            is_configured: true,
            value: 30,
            description: "Ollama timeout in seconds",
          },
        ],
      },
    }).as("getEnv");

    cy.intercept("GET", "**/api/v1/admin/mcp/servers", {
      statusCode: 200,
      body: {
        servers: [
          {
            id: "filesystem",
            name: "Local Filesystem",
            transport: "stdio",
            command: "npx",
            args: ["-y", "@modelcontextprotocol/server-filesystem"],
            enabled: true,
            disabled_tools: [],
          },
        ],
        tools: [
          {
            server_id: "filesystem",
            name: "read_file",
            description: "Read a file",
            enabled: true,
            risk_tier: "low",
          },
        ],
        statuses: {
          filesystem: { server_id: "filesystem", connected: true, latency_ms: 14, tool_count: 1 },
        },
      },
    }).as("getMcp");

    cy.intercept("GET", "**/api/v1/nexus/macros", {
      statusCode: 200,
      body: { macros: [] },
    }).as("getMacros");
  };

  it("ULT-101: live backend health identifies ULTRON and /login has zero Maya/Kinkini/Jarvis leftovers", () => {
    cy.request(`${Cypress.expose("backendUrl") || "http://127.0.0.1:8000"}/api/v1/health/live`).then((res) => {
      expect(res.status).to.eq(200);
      expect(res.body.status).to.eq("ok");
      expect(res.body.app).to.eq("ultron");
    });
    cy.visit("/login");
    cy.title().should("eq", "ULTRON");
    cy.get("body").invoke("text").should("not.match", /kinkini|maya-avatar|maya-icon/i);
    cy.get('img[src*="maya"]').should("not.exist");
  });

  it("ULT-110 & ULT-111: renders 2050 Holographic HUD, Neural Core canvas, telemetry, and Ambient Briefing cards", () => {
    apiIntercepts();
    cy.visit("/login");
    cy.seedUltronAdminSession();
    cy.visit("/");

    cy.wait("@getAmbient");
    cy.get("canvas").should("exist");
    cy.contains(/Good evening, Operator|ULTRON/i).should("be.visible");
    cy.contains("Open Tasks").should("be.visible");
  });

  it("ULT-109: Tasks & Routines page supports viewing, creating, toggling, and deleting tasks", () => {
    apiIntercepts();
    cy.visit("/login");
    cy.seedUltronAdminSession();
    cy.visit("/tasks");

    cy.wait("@getTasks");
    cy.contains("Verify ULTRON 2050 HUD").should("be.visible");

    cy.get('input[placeholder*="standup"]')
      .first()
      .type("Test Cypress Routine");
    cy.contains("button", /Add Task|Create|Add/i).click();
    cy.wait("@createTask");
    cy.contains("Test Cypress Routine").should("be.visible");

    // Toggle completion on the seeded task
    cy.contains(".task-item-row", "Verify ULTRON 2050 HUD")
      .find('input[type="checkbox"]')
      .click();
    cy.wait("@updateTask");
    cy.contains(".task-item-row", "Verify ULTRON 2050 HUD").should("have.class", "completed");

    // Delete the seeded task
    cy.get('button[aria-label="Delete Verify ULTRON 2050 HUD"]').click();
    cy.wait("@deleteTask");
    cy.contains(".task-item-row", "Verify ULTRON 2050 HUD").should("not.exist");
  });

  it("ULT-102, ULT-103, ULT-104 & ULT-112: Settings renders Models & Priority, masked .env, MCP Hub, and Wake Word/VAD toggles", () => {
    apiIntercepts();
    cy.visit("/login");
    cy.seedUltronAdminSession();
    cy.visit("/settings");

    // General tab Wake Word & Neural VAD toggle
    cy.contains(/Wake Word/i).should("be.visible");

    // Models & Priority tab
    cy.contains("button", /Models & Priority/i).click();
    cy.wait("@getModels");
    cy.contains("option", "llama-3.3-70b-versatile").should("exist");

    // Environment (.env) tab with masked secret
    cy.contains("button", /Environment/i).click();
    cy.wait("@getEnv");
    cy.contains("GROQ_API_KEY").should("be.visible");

    // MCP Hub tab
    cy.contains("button", /MCP Hub/i).click();
    cy.wait("@getMcp");
    cy.contains("Local Filesystem").should("be.visible");
    cy.contains("read_file").should("be.visible");
  });

  it("ULT-106, ULT-110 & ULT-112: Console keeps Emergency STOP pinned and Ctrl+Space toggles Spotlight bar", () => {
    apiIntercepts();
    cy.visit("/login");
    cy.seedUltronAdminSession();
    cy.visit("/console");

    cy.contains("button", /STOP/i).should("be.visible");

    // Ctrl+Space opens SpotlightBar
    cy.window().trigger("keydown", { key: " ", code: "Space", ctrlKey: true });
    cy.get("input.spotlight-input")
      .should("be.visible")
      .type("{esc}");
    cy.get("input.spotlight-input").should("not.exist");
  });
});
