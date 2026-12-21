import { defineConfig } from "cypress";

export default defineConfig({
  projectId: 'fqupdp',
  e2e: {
    baseUrl: "http://127.0.0.1:1420",
    supportFile: "cypress/support/e2e.ts",
    specPattern: "cypress/e2e/**/*.cy.ts",
    viewportWidth: 1280,
    viewportHeight: 800,
    video: false,
    screenshotOnRunFailure: true,
    defaultCommandTimeout: 10000,
  },
});
