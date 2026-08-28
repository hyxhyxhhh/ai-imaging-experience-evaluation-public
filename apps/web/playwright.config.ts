import { defineConfig, devices } from '@playwright/test'

const formalApiPort = 8035

export default defineConfig({
  testDir: './tests',
  fullyParallel: false,
  workers: 1,
  forbidOnly: true,
  retries: 0,
  timeout: 60_000,
  expect: { timeout: 12_000 },
  outputDir: '../../tests/artifacts/web-mvp/playwright-output',
  snapshotPathTemplate:
    '{testDir}/__screenshots__/{projectName}/{testFilePath}/{arg}{ext}',
  reporter: [['list'], ['html', { outputFolder: '../../tests/artifacts/web-mvp/html-report', open: 'never' }]],
  use: {
    baseURL: 'http://127.0.0.1:5173',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    video: 'off',
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 900 } },
    },
  ],
  webServer: [
    {
      command: 'node tests/support/formal-api-supervisor.mjs',
      url: `http://127.0.0.1:${formalApiPort}/api/v1/health/ready`,
      reuseExistingServer: false,
      timeout: 180_000,
      env: { LOCAL_MVP_PORT: String(formalApiPort) },
    },
    {
      command: 'pnpm dev --host 127.0.0.1',
      url: 'http://127.0.0.1:5173/chat',
      reuseExistingServer: false,
      timeout: 120_000,
      env: { FORMAL_API_PORT: String(formalApiPort) },
    },
  ],
})
