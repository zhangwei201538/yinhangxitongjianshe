import { defineConfig } from '@playwright/test'

/**
 * Minimal E2E smoke suite config for the 5 standalone AETHER-OPS subsystems.
 *
 * Environment variables (with local defaults matching deploy/local_subsystems.py):
 *   AAM_URL            default http://127.0.0.1:8181
 *   DEV_RELEASE_URL    default http://127.0.0.1:8182
 *   RELEASE_AUDIT_URL  default http://127.0.0.1:8183
 *   INFRA_OPS_URL      default http://127.0.0.1:8184
 *   OBS_COLLAB_URL     default http://127.0.0.1:8185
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
