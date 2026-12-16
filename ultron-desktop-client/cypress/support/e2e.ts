/// <reference types="cypress" />

const DEFAULT_PACE_MS = 2000;

function makeFakeJwt(): string {
  const header = btoa(JSON.stringify({ alg: "HS256", typ: "JWT" }));
  const payload = btoa(
    JSON.stringify({
      sub: "cypress-admin",
      UserId: "cypress-admin",
      role: 4,
      exp: Math.floor(Date.now() / 1000) + 3600,
    }),
  );
  return `${header}.${payload}.signature`;
}

declare global {
  namespace Cypress {
    interface Chainable {
      seedUltronAdminSession(): Chainable<void>;
      pace(label?: string): Chainable<void>;
    }
  }
}

Cypress.Commands.add("seedUltronAdminSession", () => {
  const token = makeFakeJwt();
  cy.window().then((win) => {
    win.localStorage.setItem("nexus_token", token);
    win.localStorage.setItem("nexus_refresh_token", token);
    win.localStorage.setItem("user_id", "cypress-admin");
    win.localStorage.setItem("operator_name", "Ultron Operator");
    win.localStorage.setItem("operator_email", "operator@ultron.local");
    win.localStorage.setItem("user_role", "admin");
  });
});

Cypress.Commands.add("pace", (label?: string) => {
  const ms = DEFAULT_PACE_MS;
  if (label) {
    cy.log(`⏳ ${label}`);
  }
  if (ms > 0) {
    cy.wait(ms);
  }
});

export {};
