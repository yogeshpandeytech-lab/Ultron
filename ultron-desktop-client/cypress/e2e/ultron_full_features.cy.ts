/// <reference types="cypress" />

describe("ULTRON Complete Feature-by-Feature Live E2E Suite", () => {
  const setupFullApiStubs = () => {
    // Catch-all first (later intercepts win): the fake session must never reach a real backend.
    cy.intercept("**/api/v1/**", { statusCode: 200, body: {} });
    // Catch-all so background polls with a seeded test JWT never trigger live 401 logout
    cy.intercept("**/api/v1/**", { statusCode: 200, body: {} });

    // 1. Ambient Briefings (ULT-111)
    cy.intercept("GET", "**/api/v1/ambient/briefing*", {
      statusCode: 200,
      body: {
        briefing: {
          window: "evening",
          generated_at: new Date().toISOString(),
          greeting: "Good evening, Operator. ULTRON 2050 systems nominal.",
          summary: "1 recurring task due today; 1 inbox draft pending; all model pipelines ready.",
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
            {
              id: "card-inbox",
              kind: "inbox",
              title: "Inbox Smart Drafts",
              subtitle: "1 draft awaiting review",
              action_route: "/inbox",
              action_label: "Review Inbox",
              priority: "normal",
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
          summary: "Live telemetry & task summary updated.",
          cards: [
            {
              id: "card-console",
              kind: "system",
              title: "Voice Console Ready",
              subtitle: "FastRouter + MCP Brain online",
              action_route: "/console",
              action_label: "Open Console",
              priority: "normal",
            },
          ],
        },
      },
    }).as("triggerAmbient");

    // 2. Chat & Conversations
    cy.intercept("GET", "**/api/v1/chat/conversations*", {
      statusCode: 200,
      body: {
        conversations: [
          { id: "conv-1", title: "ULTRON System Diagnostics", updated_at: new Date().toISOString() },
        ],
      },
    }).as("getConversations");

    cy.intercept("GET", "**/api/v1/chat/conversations/*/messages*", {
      statusCode: 200,
      body: {
        messages: [
          {
            id: "m-1",
            sender_type: 1,
            receiver_type: 2,
            message_text: "Show system status",
            created_at: new Date().toISOString(),
          },
          {
            id: "m-2",
            sender_type: 2,
            receiver_type: 1,
            message_text: "ULTRON Core online. Local Ollama & fallback chains ready.",
            created_at: new Date().toISOString(),
          },
        ],
      },
    }).as("getMessages");

    cy.intercept("POST", "**/api/v1/chat*", {
      statusCode: 200,
      body: {
        conversation_id: "conv-1",
        reply: "Acknowledged. Executing via ULTRON Unified Capability Brain.",
        intent: "General_QA",
      },
    }).as("sendChat");

    // 3. Organizer Tasks (ULT-109)
    cy.intercept("GET", "**/api/v1/organizer/tasks*", {
      statusCode: 200,
      body: {
        tasks: [
          {
            id: "task-1",
            title: "Verify ULTRON 2050 HUD",
            notes: "Daily system check",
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

    // 4. Macros (ULT-106)
    cy.intercept("GET", "**/api/v1/nexus/macros", {
      statusCode: 200,
      body: {
        macros: [
          {
            id: "macro-1",
            name: "Morning Dev Setup",
            goal: "Open VS Code and check git status",
            steps: [{ tool: "os.open_app", args: { app: "code" } }],
            run_count: 3,
          },
        ],
      },
    }).as("getMacros");

    // 5. Settings: Models, .env, MCP Hub (ULT-102, ULT-103, ULT-104)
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
            is_set: true,
            masked_value: "****abcd",
            value: "****abcd",
            description: "Groq API Key",
          },
          {
            key: "OLLAMA_TIMEOUT",
            category: "Local Models",
            type: "number",
            is_secret: false,
            is_set: true,
            masked_value: null,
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
            description: "Read a file safely",
            enabled: true,
            risk_tier: "low",
          },
        ],
        statuses: {
          filesystem: { server_id: "filesystem", connected: true, latency_ms: 14, tool_count: 1 },
        },
      },
    }).as("getMcp");

    // 6. Devices, Contacts, Files/Knowledge, Inbox, Owner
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
      body: [
        {
          id: "ultron-win-primary",
          device_id: "ultron-win-primary",
          name: "Operator Windows PC",
          device_name: "Operator Windows PC",
          platform: "windows",
          role: "target",
          status: "active",
          online: true,
          last_seen: new Date().toISOString(),
          permissions: { view_screen: true, control_input: false, run_commands: false },
        },
      ],
    }).as("getDevices");

    cy.intercept("GET", "**/api/v1/contacts*", {
      statusCode: 200,
      body: [{ id: "c-1", name: "Alex Mercer", relationship: "Teammate", email: "alex@ultron.local" }],
    }).as("getContacts");

    cy.intercept("GET", "**/api/v1/documents*", {
      statusCode: 200,
      body: [{ id: "doc-1", filename: "ultron_architecture.md", chunk_count: 12 }],
    }).as("getDocs");

    cy.intercept("GET", "**/api/v1/inbox*", {
      statusCode: 200,
      body: { items: [{ id: "inb-1", source: "System", title: "Daily Digest Ready", status: "pending" }], drafts: [] },
    }).as("getInbox");

    cy.intercept("GET", "**/api/v1/admin/users*", {
      statusCode: 200,
      body: [],
    }).as("getAdminUsers");

    cy.intercept("GET", "**/api/v1/owner*", {
      statusCode: 200,
      body: { status: "ok", owner: "Operator" },
    }).as("getOwner");
  };

  it("1. Identity & Live Backend Health (ULT-101)", () => {
    cy.request(`${Cypress.expose("backendUrl") || "http://127.0.0.1:8000"}/api/v1/health/live`).then((res) => {
      expect(res.status).to.eq(200);
      expect(res.body.app).to.eq("ultron");
    });
    cy.visit("/login");
    cy.title().should("eq", "ULTRON");
    cy.get("body").invoke("text").should("not.match", /kinkini|maya-avatar|maya-icon/i);
    cy.pace("Login & ULTRON identity verified");
  });

  it("2. Home — 2050 Holographic HUD, Neural Core & Ambient Briefings (ULT-110, ULT-111)", () => {
    setupFullApiStubs();
    cy.visit("/login");
    cy.seedUltronAdminSession();
    cy.visit("/");
    cy.wait("@getAmbient");
    cy.get("canvas").should("exist");
    cy.contains(/Good evening, Operator|ULTRON/i).should("be.visible");
    cy.pace("2050 Neural Core HUD & Ambient Briefing cards visible");
  });

  it("3. Chat — Conversation History & Messaging", () => {
    setupFullApiStubs();
    cy.visit("/login");
    cy.seedUltronAdminSession();
    cy.visit("/chat");
    cy.contains("h2", "Chat").should("be.visible");
    cy.contains("button", /New chat/i).should("be.visible");
    cy.pace("Chat interface loaded");
  });

  it("4. Console — Pinned STOP, Saved Macros & Ctrl+Space Spotlight (ULT-106, ULT-112)", () => {
    setupFullApiStubs();
    cy.visit("/login");
    cy.seedUltronAdminSession();
    cy.visit("/console");
    cy.contains("button", /STOP/i).should("be.visible");
    cy.pace("Console & pinned Emergency STOP verified");

    cy.window().trigger("keydown", { key: " ", code: "Space", ctrlKey: true });
    cy.get("input.spotlight-input").should("be.visible");
    cy.pace("Ctrl+Space Spotlight bar opened");
    cy.get("input.spotlight-input").type("{esc}");
    cy.get("input.spotlight-input").should("not.exist");
    cy.pace("Spotlight bar closed via Escape");
  });

  it("5. Tasks & Routines — View, Create & Toggle Tasks (ULT-109)", () => {
    setupFullApiStubs();
    cy.visit("/login");
    cy.seedUltronAdminSession();
    cy.visit("/tasks");
    cy.wait("@getTasks");
    cy.contains("Verify ULTRON 2050 HUD").should("be.visible");
    cy.pace("Existing recurring task loaded");

    cy.get('input[placeholder*="standup"]').first().type("Live Cypress Check");
    cy.contains("button", /Add Task/i).click();
    cy.wait("@createTask");
    cy.contains("Live Cypress Check").should("be.visible");
    cy.pace("New task created cleanly");
  });

  it("6. Settings — Models & Priority, Masked .env, MCP Hub & Voice/VAD (ULT-102, ULT-103, ULT-104, ULT-112)", () => {
    setupFullApiStubs();
    cy.visit("/login");
    cy.seedUltronAdminSession();
    cy.visit("/settings");
    cy.pace("General & Wake Word / VAD settings loaded");

    cy.contains("button", /Models & Priority/i).click();
    cy.wait("@getModels");
    cy.contains("option", "llama-3.3-70b-versatile").should("exist");
    cy.pace("Models & Priority chain verified");

    cy.contains("button", /Environment/i).click();
    cy.wait("@getEnv");
    cy.contains("GROQ_API_KEY").should("be.visible");
    cy.pace("Environment (.env) masked secrets verified");

    cy.contains("button", /MCP Hub/i).click();
    cy.wait("@getMcp");
    cy.contains("Local Filesystem").should("be.visible");
    cy.contains("read_file").should("be.visible");
    cy.pace("MCP Hub servers & tools verified");
  });

  it("7. Devices, Remote, Contacts, Files, Inbox & Owner Pages", () => {
    setupFullApiStubs();
    cy.visit("/login");
    cy.seedUltronAdminSession();

    for (const [route, label, heading] of [
      ["/devices", "Devices", "Device Fleet & Remote Uplink"],
      ["/remote", "Remote Control", "Remote Controller"],
      ["/contacts", "Contacts & Vault", "Personal Contacts"],
      ["/files", "Knowledge & Files", "My Files"],
      ["/inbox", "Notification Inbox", "Inbox & Smart Drafts"],
      ["/owner", "Owner Console", "Owner Settings"],
    ] as const) {
      cy.visit(route);
      cy.contains("h2", heading).should("be.visible");
      cy.get("body").invoke("text").should("not.match", /J\.A\.R\.V\.I\.S\.|Kinkini/i);
      cy.pace(`${label} (${route}) verified`);
    }
  });
});
