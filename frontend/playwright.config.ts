import { defineConfig } from '@playwright/test'
import { randomUUID } from 'node:crypto'
import { rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const serverOrigin = 'http://127.0.0.1:8010'
const externalOrigin = process.env.PAYOPS_BASE_URL
const localTls = externalOrigin && /^https:\/\/(127\.0\.0\.1|localhost)(:\d+)?\/?$/.test(externalOrigin)
const root = fileURLToPath(new URL('..', import.meta.url))
const configuredDatabase = process.env.PAYOPS_E2E_DATABASE_URL
const temporaryDatabase = !externalOrigin && !configuredDatabase
  ? join(tmpdir(), `payops-e2e-${randomUUID()}.sqlite3`)
  : undefined

if (temporaryDatabase) {
  process.once('exit', () => {
    for (const suffix of ['', '-shm', '-wal']) {
      try {
        rmSync(temporaryDatabase + suffix, { force: true })
      } catch (error) {
        console.warn('Could not remove the temporary Playwright database file.', error)
      }
    }
  })
}

export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  workers: 1,
  timeout: 45_000,
  expect: { timeout: 8_000 },
  reporter: 'list',
  use: {
    baseURL: externalOrigin ?? serverOrigin,
    ignoreHTTPSErrors: Boolean(localTls),
    viewport: { width: 1440, height: 1000 },
    launchOptions: process.env.PAYOPS_BROWSER_EXECUTABLE
      ? { executablePath: process.env.PAYOPS_BROWSER_EXECUTABLE }
      : undefined,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  webServer: externalOrigin ? undefined : {
    cwd: root,
    command: process.env.PAYOPS_E2E_START_COMMAND ??
      'python -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8010 --no-access-log',
    url: `${serverOrigin}/ready`,
    reuseExistingServer: false,
    timeout: 60_000,
    env: {
      PAYOPS_DATABASE_URL: configuredDatabase ?? temporaryDatabase!,
      PAYOPS_AI_PROVIDER: 'simulated',
      PAYOPS_AUTO_SEED: 'true',
      PAYOPS_DEMO_LOGIN: 'true',
      PAYOPS_ACCESS_MODE: 'local',
      PAYOPS_SECURE_COOKIE: 'false',
      PAYOPS_PUBLIC_ORIGIN: '',
      LEDGER_URL: '',
    },
  },
})
