import { defineConfig } from '@playwright/test'

/** Runs against a started application: `make up`, then `make e2e`. Uses LLM_PROVIDER=fake. */
export default defineConfig({
  testDir: 'e2e',
  timeout: 60_000,
  retries: 0,
  workers: 1,
  reporter: 'list',
  use: {
    baseURL: process.env.E2E_BASE_URL ?? 'http://localhost:8080',
    locale: 'fr-FR',
    trace: 'retain-on-failure',
  },
})
