import { defineConfig } from '@playwright/test'

/**
 * Minimal E2E smoke suite config for the 5 standalone AETHER-OPS subsystems.
 *
 * Environment variables (with local defaults):
 *   AAM_URL            default http://127.0.0.1:8001
 *   DEV_RELEASE_URL    default http://127.0.0.1:8002
 *   RELEASE_AUDIT_URL  default http://127.0.0.1:8003
 *   INFRA_OPS_URL      default http://127.0.0.1:8004
 *   OBS_COLLAB_URL     default http://127.0.0.1:8005
 */
export default defineConfig({
  testDir: '.',
  timeout: 30_000,
  retries: 0,
  reporter: 'list',
  use: {
    headless: true,
    ignoreHTTPSErrors: true,
    trace: 'retain-on-failure',
  },
  projects: [
    {
      name: 'desktop',
      use: { viewport: { width: 1440, height: 900 } },
    },
    {
      name: 'mobile',
      use: { viewport: { width: 390, height: 844 } },
    },
  ],
})
