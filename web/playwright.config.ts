import { defineConfig } from '@playwright/test'

const ui = 'http://127.0.0.1:4179'
const backend = 'http://127.0.0.1:8011'
const releaseOrigin = process.env.WEB_RELEASE_ORIGIN
if (releaseOrigin && !/^http:\/\/127\.0\.0\.1:[0-9]+$/.test(releaseOrigin)) {
  throw new Error('WEB_RELEASE_ORIGIN must be the loopback origin of an isolated Compose project.')
}

export default defineConfig({
  testDir: './tests',
  testMatch: '**/*.spec.ts',
  workers: 1,
  timeout: 90_000,
  grep: releaseOrigin ? /native Bionic/ : /isolated FastAPI/,
  use: {
    baseURL: releaseOrigin ?? ui,
    channel: process.env.PW_CHANNEL,
    viewport: { width: 1280, height: 900 },
  },
  webServer: releaseOrigin ? undefined : [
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
