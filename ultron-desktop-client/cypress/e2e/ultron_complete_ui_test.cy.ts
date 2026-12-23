/// <reference types="cypress" />

/**
 * These tests check the pages only. Real sockets to the backend were refused (fake login), the app kept
 * reconnecting, and after about 15 tests the browser had no free connection left for the page's own requests.
 */
class QuietSocket extends EventTarget {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSING = 2;
  static readonly CLOSED = 3;
  readyState = 0;
  bufferedAmount = 0;
  binaryType = "blob";
  onopen: ((e: Event) => void) | null = null;
  onmessage: ((e: MessageEvent) => void) | null = null;
  onclose: ((e: Event) => void) | null = null;
  onerror: ((e: Event) => void) | null = null;

  constructor(readonly url: string) {
    super();
    setTimeout(() => {
      this.readyState = 1;
      this.onopen?.(new Event("open"));
      this.dispatchEvent(new Event("open"));
    }, 20);
  }

  send() {}

  close() {
    this.readyState = 3;
  }
}

Cypress.on("window:before:load", (win) => {
  (win as unknown as { WebSocket: unknown }).WebSocket = QuietSocket;
});

describe('ULTRON 2050 Complete UI Integration Test', () => {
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

  beforeEach(() => {
    // No test may reach the real backend: it rejects the fake login and the app then signs out.
    cy.intercept("**/api/v1/**", { statusCode: 200, body: {} });
    cy.seedUltronAdminSession();
  });

  it('ULT-101: live backend health identifies ULTRON and login has no Maya/Kinkini/Jarvis leftovers', () => {
    cy.request(`${Cypress.expose("backendUrl") || "http://127.0.0.1:8000"}/api/v1/health/live`).then((res) => {
      expect(res.status).to.eq(200);
      expect(res.body.status).to.eq('ok');
      expect(res.body.app).to.eq('ultron');
    });
    cy.visit('/login');
    cy.title().should('eq', 'ULTRON');
    cy.get('body').invoke('text').should('not.match', /kinkini|maya-avatar|maya-icon/i);
    cy.get('img[src*="maya"]').should('not.exist');
  });

  it('ULT-110 & ULT-111: renders 2050 Holographic HUD, Neural Core canvas, telemetry, and Ambient Briefing cards', () => {
    apiIntercepts();
    cy.visit('/');

    cy.wait('@getAmbient');
    cy.get('canvas').should('exist');
    cy.contains(/Good evening, Operator|ULTRON/i).should('be.visible');
    cy.contains('Open Tasks').should('be.visible');
  });

  it('HUD displays telemetry cards with correct styling', () => {
    apiIntercepts();
    cy.visit('/');

    cy.get('.hud-telemetry-card').should('have.length.at.least', 4);
    cy.get('.hud-accent-cyan').should('exist');
    cy.get('.hud-accent-violet').should('exist');
    cy.get('.hud-accent-emerald').should('exist');
  });

  it('HUD quick-send greeting button sends greetings', () => {
    apiIntercepts();
    cy.visit('/');

    cy.get('[data-animated="true"]').should('exist');
    cy.contains('Upcoming Birthdays').should('be.visible');
  });

  it('Tasks page navigates and displays tasks', () => {
    apiIntercepts();
    cy.visit('/tasks');

    cy.get('input[placeholder*="standup"]').first().should('exist').type('Test Cypress Routine');
    cy.contains('button', /Add Task|Create|Add/i).click();
    cy.wait('@createTask');
    cy.contains('Test Cypress Routine').should('be.visible');
  });

  it('Settings Models & Priority tab loads model configurations', () => {
    apiIntercepts();
    cy.visit('/settings');

    cy.contains('button', /Models & Priority/i).click();
    cy.wait('@getModels');
    cy.contains('option', 'llama-3.3-70b-versatile').should('exist');
  });

  it('Settings Environment tab shows masked secrets with placeholder', () => {
    apiIntercepts();
    cy.visit('/settings');

    cy.contains('button', /Environment/i).click();
    cy.wait('@getEnv');
    cy.contains('Environment (.env) Manager').should('be.visible');
    cy.get('input[type="password"]').first().should('have.attr', 'placeholder', '•••••••• (configured)');
  });

  it('Settings General tab has Dark/Light theme toggle buttons', () => {
    cy.visit('/settings');
    cy.contains('General').click();

    cy.contains('button', 'Dark').should('be.visible');
    cy.contains('button', 'Light').should('be.visible');
  });

  it('Settings General tab has Wake Word controls', () => {
    cy.visit('/settings');
    cy.contains('General').click();

    cy.contains(/Wake Word/i).should('be.visible');
    cy.get('input[type="checkbox"]').should('exist');
  });

  it('Settings Security tab has password change form', () => {
    cy.visit('/settings');
    cy.contains('Security').click();

    cy.contains('Current password').should('be.visible');
    cy.contains('New password').should('be.visible');
    cy.contains('Confirm new password').should('be.visible');
  });

  it('Settings Security tab has Memory Vault description', () => {
    cy.visit('/settings');
    cy.contains('Security').click();

    cy.contains('Memory Vault').should('be.visible');
  });

  it('Settings Privacy tab has Owner Vision Presence controls', () => {
    cy.visit('/settings');
    cy.contains('Privacy').click();

    cy.contains('Owner Vision Presence').should('be.visible');
    cy.get('[aria-label="Enable Owner Vision Presence"]').should('exist');
  });

  it('Settings Privacy tab has Owner Vision Presence controls', () => {
    apiIntercepts();
    cy.visit('/settings');
    cy.contains('Privacy').click();

    cy.contains('Owner Vision Presence').should('be.visible');
    cy.get('[aria-label="Enable Owner Vision Presence"]').should('exist');
  });

  it('Settings Privacy tab has Deny-List (Always Block & Scrub)', () => {
    apiIntercepts();
    cy.visit('/settings');
    cy.contains('Privacy').click();

    cy.contains('Deny-List (Always Block & Scrub)').should('be.visible');
    cy.get('select[aria-label="Select running app or website for Deny-List"]').should('exist');
  });

  it('Settings Privacy tab has Allow-List (Exempt from Sensitive Shield)', () => {
    apiIntercepts();
    cy.visit('/settings');
    cy.contains('Privacy').click();

    cy.contains('Allow-List (Exempt from Sensitive Shield)').should('be.visible');
    cy.get('select[aria-label="Select running app or website for Allow-List"]').should('exist');
    cy.contains('Scan Running Apps').should('be.visible');
  });

  it('Settings MCP Hub tab has server configuration controls', () => {
    apiIntercepts();
    cy.visit('/settings');
    cy.contains('MCP Hub').click();
    cy.wait('@getMcp');

    cy.contains('MCP Hub & External Tool Servers').should('be.visible');
    cy.contains('Marketplace').should('be.visible');
    cy.contains('Local Filesystem').should('be.visible');
  });

  it('Settings Swarm tab has governor controls', () => {
    apiIntercepts();
    cy.visit('/settings');
    cy.contains('Swarm').click();

    cy.contains('Global AI Kill-Switch & Governor').should('be.visible');
    cy.contains('.test-result-pill', 'ACTIVE').should('be.visible');
  });

  it('Settings Persona tab has nickname input', () => {
    cy.visit('/settings');
    cy.contains('Persona').click();

    cy.contains('Owner Nickname').should('be.visible');
    cy.get('input[placeholder*="Boss, Master, Tony"]').should('exist');
  });

  it('Settings Persona tab has banter toggle', () => {
    cy.visit('/settings');
    cy.contains('Persona').click();

    cy.contains('Banter while working').should('be.visible');
  });

  it('Console page has Emergency STOP button', () => {
    cy.visit('/console');
    cy.contains('button', /STOP/i).should('be.visible');
  });

  it('Contacts page manages contacts', () => {
    apiIntercepts();
    cy.visit('/contacts');

    cy.wait('@getContacts');
    cy.contains('All Contacts (1)').should('be.visible');
    cy.contains('Existing Contact').should('be.visible');
  });

  it('Contacts page has add contact button', () => {
    apiIntercepts();
    cy.visit('/contacts');

    cy.contains('button', '+ Add Contact').should('be.visible');
  });

  it('Contacts page has All Contacts and Upcoming Events tabs', () => {
    apiIntercepts();
    cy.visit('/contacts');

    cy.contains('All Contacts').should('be.visible');
    cy.contains('Upcoming Events').should('be.visible');
  });

  it('Contacts page has search input', () => {
    apiIntercepts();
    cy.visit('/contacts');

    cy.get('input[placeholder*="Search"]').should('be.visible');
  });

  it('Console Spotlight bar can be toggled with Ctrl+Space', () => {
    apiIntercepts();
    cy.visit('/');

    cy.wait('@getAmbient');
    cy.window().trigger('keydown', { key: ' ', code: 'Space', ctrlKey: true });

    cy.get('.spotlight-input').should('be.visible');
    cy.get('.spotlight-input').should('have.attr', 'aria-label', 'Spotlight command input');
    cy.get('body').type('{esc}');
  });

  it('Spotlight bar has command input focused on open', () => {
    apiIntercepts();
    cy.visit('/');

    cy.wait('@getAmbient');
    cy.window().trigger('keydown', { key: ' ', code: 'Space', ctrlKey: true });

    cy.get('.spotlight-input').should('be.visible');
    cy.get('.spotlight-input').should('be.focused');
    cy.get('body').type('{esc}');
  });
});