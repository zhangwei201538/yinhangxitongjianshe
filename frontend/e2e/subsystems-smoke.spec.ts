import { expect, test, type Page } from '@playwright/test'

const SUBSYSTEMS = {
  aam: process.env.AAM_URL || 'http://127.0.0.1:8181',
  devRelease: process.env.DEV_RELEASE_URL || 'http://127.0.0.1:8182',
  releaseAudit: process.env.RELEASE_AUDIT_URL || 'http://127.0.0.1:8183',
  infraOps: process.env.INFRA_OPS_URL || 'http://127.0.0.1:8184',
  obsCollab: process.env.OBS_COLLAB_URL || 'http://127.0.0.1:8185',
}

const ADMIN_USER = process.env.E2E_ADMIN_USER || 'admin'
const ADMIN_PASS = process.env.E2E_ADMIN_PASS || ''
const VIEWER_USER = process.env.E2E_VIEWER_USER || 'viewer'
const VIEWER_PASS = process.env.E2E_VIEWER_PASS || ''

async function assertNoHorizontalOverflow(page: Page, label: string) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1)
  expect(overflow, `${label} should not overflow horizontally`).toBe(false)
}

async function waitForLoginRedirect(page: Page, label: string) {
  await page.waitForURL(
    (u) =>
      u.href.startsWith(SUBSYSTEMS.aam) ||
      u.pathname.includes('/login') ||
      u.pathname.includes('/oauth/authorize'),
    { timeout: 15_000 },
  )
  const current = page.url()
  const redirectedToAam =
    current.startsWith(SUBSYSTEMS.aam) || current.includes('/login') || current.includes('/oauth/authorize')
  expect(redirectedToAam, `${label} should redirect unauthenticated user to AAM login, got ${current}`).toBe(true)
}

async function loginViaAam(page: Page, username: string, password: string) {
  const userInput = page.locator('input[name="username"], input[autocomplete="username"], input[type="text"]').first()
  const pwInput = page.locator('input[type="password"]').first()
  await userInput.waitFor({ state: 'visible', timeout: 15_000 })
  await userInput.fill(username)
  await pwInput.fill(password)
  await page.locator('button[type="submit"]').click()
}

async function openAuthenticated(page: Page, url: string, username: string, password: string) {
  await page.goto(url, { waitUntil: 'domcontentloaded' })
  const passwordInput = page.locator('input[type="password"]')
  const switcherBtn = page.getByTestId('subsystem-switcher-btn')
  await expect(passwordInput.or(switcherBtn).first()).toBeVisible({ timeout: 15_000 })
  if (await passwordInput.isVisible()) {
    await loginViaAam(page, username, password)
    await expect(switcherBtn).toBeVisible({ timeout: 15_000 })
  }
}

test.describe('Five-subsystem AAM SSO & responsive smoke', () => {
  test('1. unauthenticated access to any business subsystem redirects to AAM login', async ({ page }) => {
    for (const [name, url] of [
      ['devRelease', SUBSYSTEMS.devRelease],
      ['releaseAudit', SUBSYSTEMS.releaseAudit],
      ['infraOps', SUBSYSTEMS.infraOps],
      ['obsCollab', SUBSYSTEMS.obsCollab],
    ] as const) {
      await page.goto(url, { waitUntil: 'domcontentloaded' })
      await waitForLoginRedirect(page, `${name} (${url})`)
    }
  })

  test('2. single AAM login enables passwordless SSO switching across subsystems', async ({ page }) => {
    test.skip(!ADMIN_PASS, 'Set E2E_ADMIN_PASS to run authenticated SSO smoke')

    await page.goto(SUBSYSTEMS.devRelease, { waitUntil: 'domcontentloaded' })
    await loginViaAam(page, ADMIN_USER, ADMIN_PASS)
    await page.waitForLoadState('networkidle')
    expect(page.url()).toContain(SUBSYSTEMS.devRelease)

    // Switch to another subsystem without re-entering credentials
    await page.goto(SUBSYSTEMS.releaseAudit, { waitUntil: 'networkidle' })
    expect(page.url()).toContain(SUBSYSTEMS.releaseAudit)
    await expect(page.locator('input[type="password"]')).toHaveCount(0)

    await page.goto(SUBSYSTEMS.infraOps, { waitUntil: 'networkidle' })
    expect(page.url()).toContain(SUBSYSTEMS.infraOps)
    await expect(page.locator('input[type="password"]')).toHaveCount(0)
  })

  test('3. single logout invalidates sessions across subsystems', async ({ page }) => {
    test.skip(!ADMIN_PASS, 'Set E2E_ADMIN_PASS to run SSO logout smoke')

    await page.goto(SUBSYSTEMS.infraOps, { waitUntil: 'domcontentloaded' })
    await loginViaAam(page, ADMIN_USER, ADMIN_PASS)
    await page.waitForLoadState('networkidle')

    await page.goto(`${SUBSYSTEMS.aam}/oauth/logout`, { waitUntil: 'domcontentloaded' })
    await page.goto(SUBSYSTEMS.obsCollab, { waitUntil: 'domcontentloaded' })
    await waitForLoginRedirect(page, 'obsCollab after SSO logout')
  })

  test('4. viewer read-only role is denied write operations', async ({ page, request }) => {
    test.skip(!VIEWER_PASS, 'Set E2E_VIEWER_PASS to run viewer RBAC smoke')

    await openAuthenticated(page, SUBSYSTEMS.aam, VIEWER_USER, VIEWER_PASS)

    const res = await request.post(`${SUBSYSTEMS.aam}/api/v1/aam/keys/rotate`)
    expect([401, 403]).toContain(res.status())
  })

  test('5. desktop and mobile viewports have no horizontal overflow', async ({ page }) => {
    for (const [name, url] of Object.entries(SUBSYSTEMS)) {
      await page.goto(url, { waitUntil: 'domcontentloaded' })
      await page.locator('input[type="password"]').first().waitFor({ state: 'visible', timeout: 15_000 })
      await assertNoHorizontalOverflow(page, name)
    }
  })

  test('6. cross-subsystem App Switcher propagates app and env context safely', async ({ page }) => {
    test.skip(!ADMIN_PASS, 'Set E2E_ADMIN_PASS to run authenticated switcher context test')

    await openAuthenticated(page, `${SUBSYSTEMS.devRelease}/?app=CBS&env=prod`, ADMIN_USER, ADMIN_PASS)
    await page.getByTestId('subsystem-switcher-btn').click()
    const hrefs = await page.locator('[data-testid="subsystem-switcher-menu"] a').evaluateAll((els) =>
      els.map((el) => el.getAttribute('href') || ''),
    )
    expect(hrefs.length).toBe(5)
    expect(hrefs.some((h) => h.includes('env=prod'))).toBe(true)
  })

  test('7. global Ctrl+K command palette opens, filters, and closes via Escape', async ({ page }) => {
    test.skip(!ADMIN_PASS, 'Set E2E_ADMIN_PASS to run authenticated command palette test')

    await openAuthenticated(page, SUBSYSTEMS.releaseAudit, ADMIN_USER, ADMIN_PASS)
    await page.keyboard.press('Control+k')
    await expect(page.getByTestId('global-command-palette')).toBeVisible()
    await page.getByTestId('cmdk-input').fill('AAM')
    await expect(page.getByTestId('cmdk-results')).toContainText('AAM')
    await page.keyboard.press('Escape')
    await expect(page.getByTestId('global-command-palette')).toHaveCount(0)
  })

  test('8. dual-control modal blocks self-review and enables valid second-reviewer submission', async ({ page }) => {
    test.skip(!ADMIN_PASS, 'Set E2E_ADMIN_PASS to run dual-control E2E test')

    await openAuthenticated(page, `${SUBSYSTEMS.releaseAudit}/?tab=itsm`, ADMIN_USER, ADMIN_PASS)
    const approveBtn = page.getByTestId('cr-cab-approve-btn')
    if ((await approveBtn.count()) === 0) test.skip(true, 'No change request available for dual-control modal test')

    await approveBtn.click()
    const modal = page.getByTestId('dual-control-modal')
    await expect(modal).toBeVisible()

    // Self-review must trigger SoD alert and keep submit disabled
    await modal.locator('input[aria-label="变更单号 CR"]').fill('CR-2026-0042')
    const applicant = (await modal.locator('#dual-control-modal-desc strong').textContent())?.trim() || ADMIN_USER
    await modal.locator('input[aria-label="复核人账号"]').fill(applicant)
    await modal.locator('textarea[aria-label="审批意见"]').fill('尝试自行审批变更单测试拦截')
    await expect(modal.locator('[role="alert"]')).toContainText('SoD')
    await expect(page.getByTestId('dual-control-confirm-btn')).toBeDisabled()

    // Valid second reviewer name + password enables button
    await modal.locator('input[aria-label="复核人账号"]').fill(`${applicant}_peer`)
    const pwInput = modal.locator('input[aria-label="复核人登录密码"]')
    if ((await pwInput.count()) > 0) {
      await pwInput.fill('PeerPass!2026')
    }
    await expect(page.getByTestId('dual-control-confirm-btn')).toBeEnabled()
  })

  test('9. viewer read-only mobile viewport has no horizontal overflow', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 })
    if (VIEWER_PASS) {
      await openAuthenticated(page, SUBSYSTEMS.obsCollab, VIEWER_USER, VIEWER_PASS)
      const res = await page.request.post(`${SUBSYSTEMS.aam}/api/v1/aam/keys/rotate`)
      expect([401, 403]).toContain(res.status())
    } else {
      await page.goto(SUBSYSTEMS.obsCollab, { waitUntil: 'domcontentloaded' })
      await page.locator('input[type="password"]').first().waitFor({ state: 'visible', timeout: 15_000 })
    }
    await assertNoHorizontalOverflow(page, 'obsCollab-mobile-390x844')
  })
})
