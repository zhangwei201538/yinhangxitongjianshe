import { defineConfig } from '@playwright/test'

/**
 * Deterministic E2E smoke & Round 7 regression suite for the 6 standalone AETHER-OPS subsystems.
 *
 * Environment variables (with local defaults matching deploy/local_subsystems.py):
 *   AAM_URL            default http://aam.localhost:8181
 *   DEV_RELEASE_URL    default http://dev.localhost:8182
 *   RELEASE_AUDIT_URL  default http://audit.localhost:8183
 *   INFRA_OPS_URL      default http://infra.localhost:8184
 *   OBS_COLLAB_URL     default http://obs.localhost:8185
 *   ITSM_URL           default http://itsm.localhost:8186
 */
export default defineConfig({
  testDir: '.',
  globalSetup: './global-setup.ts',
  timeout: 45_000,
  retries: 0,
  reporter: 'list',
  use: {
    headless: true,
    ignoreHTTPSErrors: true,
    trace: process.platform === 'win32' ? 'off' : 'retain-on-failure',
    launchOptions: {
      args: ['--host-resolver-rules=MAP *.localhost 127.0.0.1'],
    },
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
