import { defineConfig } from '@playwright/test'

const ui = 'http://127.0.0.1:4179'
const backend = 'http://127.0.0.1:8011'

export default defineConfig({
  testDir: './tests',
  testMatch: '**/*.spec.ts',
  workers: 1,
  timeout: 90_000,
  use: { baseURL: ui, channel: process.env.PW_CHANNEL, viewport: { width: 1280, height: 900 } },
  webServer: [
    {
      command: 'cd .. && uv run --locked python -m web.tests.backend',
      url: backend,
      timeout: 45_000,
      gracefulShutdown: { signal: 'SIGTERM', timeout: 8_000 },
    },
    {
      command: 'npm run preview -- --port 4179',
      url: ui,
      env: { DOCUMIND_API_TARGET: backend },
      gracefulShutdown: { signal: 'SIGTERM', timeout: 5_000 },
    },
  ],
})
