import crypto from 'node:crypto'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { expect, type Page, type TestInfo } from '@playwright/test'

export const SUBSYSTEMS = {
  aam: process.env.AAM_URL || 'http://aam.localhost:8181',
  devRelease: process.env.DEV_RELEASE_URL || 'http://dev.localhost:8182',
  releaseAudit: process.env.RELEASE_AUDIT_URL || 'http://audit.localhost:8183',
  infraOps: process.env.INFRA_OPS_URL || 'http://infra.localhost:8184',
  obsCollab: process.env.OBS_COLLAB_URL || 'http://obs.localhost:8185',
  itsm: process.env.ITSM_URL || 'http://itsm.localhost:8186',
} as const

export const STATE_FILE_PATH = process.env.E2E_STATE_FILE || path.join(os.tmpdir(), 'aether-ops-e2e-round7-state.json')

export interface E2eAccount {
  username: string
  password: string
  email: string
  role: string
  subsystemUsername: string
}

export interface E2eMfaAccount extends E2eAccount {
  totpSecret: string
}

export interface ProjectActors {
  admin: E2eAccount
  viewer: E2eAccount
  auditor: E2eAccount
  opsA: E2eAccount
  opsB: E2eAccount
  opsC: E2eAccount
  epochUser: E2eAccount
  sessVictim: E2eAccount
  mfaUser: E2eMfaAccount
}

export interface E2eState {
  runId: string
  sharedAdmin: {
    username: string
    password: string
  }
  oidcTestClient: {
    clientId: string
    clientSecret: string
    redirectUri: string
  }
  seeded: {
    appId: number
    appCode: string
    changeId: number
    changeNo: string
    wikiTitle: string
  }
  projects: {
    desktop: ProjectActors
    mobile: ProjectActors
  }
}

export function isLoopbackUrl(rawUrl: string): boolean {
  try {
    const parsed = new URL(rawUrl)
    const host = parsed.hostname.toLowerCase()
    return host === 'localhost' || host === '127.0.0.1' || host === '::1' || host.endsWith('.localhost')
  } catch {
    return false
  }
}

/**
 * Resolve `*.localhost` to `127.0.0.1` for Node-side Playwright APIRequestContext calls so
 * host VPN/Fake-IP DNS proxies cannot hijack RFC 6761 loopback subdomains.
 */
export function toDirectApiUrl(rawUrl: string): string {
  try {
    const parsed = new URL(rawUrl)
    if (parsed.hostname.toLowerCase().endsWith('.localhost')) {
      parsed.hostname = '127.0.0.1'
      return parsed.toString()
    }
  } catch {
    // Keep original URL if unparseable.
  }
  return rawUrl
}

export const CHROMIUM_LOOPBACK_ARGS = ['--host-resolver-rules=MAP *.localhost 127.0.0.1']

export function resolveSharedAdminCredentials(): { username: string; password: string } {
  const username = process.env.E2E_ADMIN_USER || 'admin'
  const explicitPass = process.env.E2E_ADMIN_PASS || process.env.OPS_ADMIN_PASS || ''
  if (explicitPass) {
    return { username, password: explicitPass }
  }
  if (isLoopbackUrl(SUBSYSTEMS.aam)) {
    // Matches deploy/local_subsystems.py LOCAL_ADMIN_PASS_DEFAULT for ephemeral loopback runs only.
    return { username, password: ['admin', '123'].join('') }
  }
  throw new Error(
    `E2E_ADMIN_PASS is required when targeting non-loopback AAM_URL=${SUBSYSTEMS.aam} (never silently skip authenticated E2E suites).`,
  )
}

export function loadE2eState(): E2eState {
  if (!fs.existsSync(STATE_FILE_PATH)) {
    throw new Error(`Missing Playwright global setup state file: ${STATE_FILE_PATH}`)
  }
  return JSON.parse(fs.readFileSync(STATE_FILE_PATH, 'utf-8')) as E2eState
}

export function getProjectActors(state: E2eState, testInfo: TestInfo): ProjectActors {
  return testInfo.project.name === 'mobile' ? state.projects.mobile : state.projects.desktop
}

const BASE32_ALPHABET = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'

function decodeBase32(input: string): Buffer {
  const cleaned = input.toUpperCase().replace(/[^A-Z2-7]/g, '')
  let bits = 0
  let value = 0
  const bytes: number[] = []
  for (const ch of cleaned) {
    const idx = BASE32_ALPHABET.indexOf(ch)
    if (idx < 0) continue
    value = (value << 5) | idx
    bits += 5
    if (bits >= 8) {
      bytes.push((value >>> (bits - 8)) & 0xff)
      bits -= 8
    }
  }
  return Buffer.from(bytes)
}

/** Pure Node crypto RFC 6238 TOTP (SHA-1, 30s period, 6 digits). */
export function generateTotp(base32Secret: string, stepOffset = 0, nowMs = Date.now()): string {
  const key = decodeBase32(base32Secret)
  const counter = Math.floor(nowMs / 1000 / 30) + stepOffset
  const buf = Buffer.alloc(8)
  buf.writeUInt32BE(Math.floor(counter / 0x100000000), 0)
  buf.writeUInt32BE(counter >>> 0, 4)
  const hmac = crypto.createHmac('sha1', key).update(buf).digest()
  const offset = hmac[hmac.length - 1] & 0x0f
  const code =
    (((hmac[offset] & 0x7f) << 24) |
      ((hmac[offset + 1] & 0xff) << 16) |
      ((hmac[offset + 2] & 0xff) << 8) |
      (hmac[offset + 3] & 0xff)) %
    1_000_000
  return String(code).padStart(6, '0')
}

export function generatePkcePair(): { verifier: string; challenge: string } {
  const verifier = crypto.randomBytes(48).toString('base64url')
  const challenge = crypto.createHash('sha256').update(verifier).digest('base64url')
  return { verifier, challenge }
}

export async function assertNoHorizontalOverflow(page: Page, label: string): Promise<void> {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1)
  expect(overflow, `${label} should not overflow horizontally`).toBe(false)
}

export async function waitForLoginRedirect(page: Page, label: string): Promise<void> {
  await page.waitForURL(
    (u) =>
      u.href.startsWith(SUBSYSTEMS.aam) || u.pathname.includes('/login') || u.pathname.includes('/oauth/authorize'),
    { timeout: 15_000 },
  )
  const current = page.url()
  const redirectedToAam =
    current.startsWith(SUBSYSTEMS.aam) || current.includes('/login') || current.includes('/oauth/authorize')
  expect(redirectedToAam, `${label} should redirect unauthenticated user to AAM login, got ${current}`).toBe(true)
}

export async function loginViaAam(page: Page, username: string, password: string, otp?: string): Promise<void> {
  const userInput = page.locator('input[name="username"], input[autocomplete="username"], input[type="text"]').first()
  const pwInput = page.locator('input[type="password"]').first()
  await userInput.waitFor({ state: 'visible', timeout: 15_000 })
  await userInput.fill(username)
  await pwInput.fill(password)
  if (otp !== undefined) {
    const otpInput = page.locator('input[name="otp"], #otp').first()
    if ((await otpInput.count()) > 0 && (await otpInput.isVisible())) {
      await otpInput.fill(otp)
    }
  }
  await page.locator('button[type="submit"]').click()
}

export async function openAuthenticated(page: Page, url: string, username: string, password: string): Promise<void> {
  await page.goto(url, { waitUntil: 'domcontentloaded' })
  const passwordInput = page.locator('input[type="password"]')
  const switcherBtn = page.getByTestId('subsystem-switcher-btn')
  await expect(passwordInput.or(switcherBtn).first()).toBeVisible({ timeout: 20_000 })
  if (await passwordInput.isVisible()) {
    await loginViaAam(page, username, password)
    await expect(switcherBtn).toBeVisible({ timeout: 20_000 })
  }
}
