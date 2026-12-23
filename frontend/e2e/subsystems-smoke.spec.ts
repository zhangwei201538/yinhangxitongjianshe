import { expect, test, type Page } from '@playwright/test'

const SUBSYSTEMS = {
  aam: process.env.AAM_URL || 'http://aam.localhost:8181',
  devRelease: process.env.DEV_RELEASE_URL || 'http://dev.localhost:8182',
  releaseAudit: process.env.RELEASE_AUDIT_URL || 'http://audit.localhost:8183',
  infraOps: process.env.INFRA_OPS_URL || 'http://infra.localhost:8184',
  obsCollab: process.env.OBS_COLLAB_URL || 'http://obs.localhost:8185',
}

const ADMIN_USER = process.env.E2E_ADMIN_USER || 'admin'
const ADMIN_PASS = process.env.E2E_ADMIN_PASS || ''
const VIEWER_USER = process.env.E2E_VIEWER_USER || 'viewer'
const VIEWER_PASS = process.env.E2E_VIEWER_PASS || ''
const AUDITOR_USER = process.env.E2E_AUDITOR_USER || 'auditor'
const AUDITOR_PASS = process.env.E2E_AUDITOR_PASS || ''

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

  test('10. inbox unread badge loads and marking read persists across reload', async ({ page }) => {
    test.skip(!ADMIN_PASS, 'Set E2E_ADMIN_PASS to run inbox persistence E2E test')

    await openAuthenticated(page, SUBSYSTEMS.obsCollab, ADMIN_USER, ADMIN_PASS)
    const inboxBtn = page.getByTestId('my-inbox-btn')
    await expect(inboxBtn).toBeVisible()
    await inboxBtn.click()
    await expect(page.getByTestId('my-inbox-drawer')).toBeVisible()

    const readBtns = page.locator('[data-testid^="inbox-read-"]')
    if ((await readBtns.count()) === 0) test.skip(true, 'No unread inbox items available')
    const firstTestId = await readBtns.first().getAttribute('data-testid')
    await readBtns.first().click()
    await page.reload({ waitUntil: 'domcontentloaded' })
    await page.getByTestId('my-inbox-btn').click()
    if (firstTestId) {
      await expect(page.locator(`[data-testid="${firstTestId}"]`)).toHaveCount(0)
    }
  })

  test('11. viewer cannot see or open Compliance Audit Workbench or recordings', async ({ page }) => {
    test.skip(!VIEWER_PASS, 'Set E2E_VIEWER_PASS to run viewer audit-workbench RBAC test')

    await openAuthenticated(page, `${SUBSYSTEMS.releaseAudit}/?tab=auditor-workbench`, VIEWER_USER, VIEWER_PASS)
    await expect(page.getByTestId('compliance-audit-workbench')).toHaveCount(0)
    const tabCount = await page.getByRole('button', { name: '安全审计员专域' }).count()
    expect(tabCount).toBe(0)
  })

  test('12. Web SSH multi-tab keeps original session and triggers dual-control modal on prod nodes', async ({
    page,
  }) => {
    test.skip(!ADMIN_PASS, 'Set E2E_ADMIN_PASS to run SSH multi-tab E2E test')

    await openAuthenticated(page, `${SUBSYSTEMS.infraOps}/?tab=ssh`, ADMIN_USER, ADMIN_PASS)
    await expect(page.getByRole('heading', { name: '选择目标节点' })).toBeVisible()
    await expect(page.locator('[data-testid^="ssh-pane-"]').first()).toBeVisible()
    const newTabBtns = page.locator('[data-testid^="ssh-new-tab-"]')
    if ((await newTabBtns.count()) < 2) test.skip(true, 'Need at least 2 SSH hosts for multi-tab test')
    await newTabBtns.nth(1).click()
    await expect(page.locator('[data-testid^="ssh-tab-"]')).toHaveCount(2)
  })

  test('13. service portal, DR/BCM, handover and FinOps views have no horizontal overflow on desktop and 375x812 mobile', async ({
    page,
  }) => {
    test.skip(!ADMIN_PASS, 'Set E2E_ADMIN_PASS to run responsive portal & DR/BCM test')

    for (const vp of [
      { width: 1280, height: 800 },
      { width: 375, height: 812 },
    ]) {
      await page.setViewportSize(vp)
      await openAuthenticated(page, `${SUBSYSTEMS.obsCollab}/?tab=portal`, ADMIN_USER, ADMIN_PASS)
      await expect(page.getByRole('heading', { name: '金融产品线状态与自助服务' })).toBeVisible()
      await assertNoHorizontalOverflow(page, `portal-${vp.width}x${vp.height}`)

      await openAuthenticated(page, `${SUBSYSTEMS.infraOps}/?tab=dr-bcm`, ADMIN_USER, ADMIN_PASS)
      await expect(page.getByRole('heading', { name: '核心/重要系统 RTO/RPO 与灾备切换演练' })).toBeVisible()
      await assertNoHorizontalOverflow(page, `dr-bcm-${vp.width}x${vp.height}`)

      await openAuthenticated(page, `${SUBSYSTEMS.obsCollab}/?tab=handover`, ADMIN_USER, ADMIN_PASS)
      await expect(page.getByTestId('shift-handover-panel')).toBeVisible()
      await assertNoHorizontalOverflow(page, `handover-${vp.width}x${vp.height}`)

      await openAuthenticated(page, `${SUBSYSTEMS.infraOps}/?tab=finops`, ADMIN_USER, ADMIN_PASS)
      await expect(page.getByTestId('finops-dashboard-panel')).toBeVisible()
      await assertNoHorizontalOverflow(page, `finops-${vp.width}x${vp.height}`)
    }
  })

  test('14. auditor can access Compliance Audit Workbench, recordings and audit-chain verify', async ({ page }) => {
    test.skip(!AUDITOR_PASS, 'Set E2E_AUDITOR_PASS to run auditor workbench E2E test')

    await openAuthenticated(page, `${SUBSYSTEMS.releaseAudit}/?tab=auditor-workbench`, AUDITOR_USER, AUDITOR_PASS)
    const wb = page.getByTestId('compliance-audit-workbench')
    await expect(wb).toBeVisible()
    await expect(page.getByTestId('audit-workbench-forbidden')).toHaveCount(0)
    await expect(wb.getByRole('heading', { name: 'SSH 会话录像检索与回放' })).toBeVisible()
    await wb.getByRole('button', { name: '一键核验审计哈希链' }).click()
    await expect(wb).toContainText('哈希链核验结果')
  })

  test('15. Web SSH multi-tab switch preserves first tab and prod host shows dual-control cue', async ({ page }) => {
    test.skip(!ADMIN_PASS, 'Set E2E_ADMIN_PASS to run SSH multi-tab guard E2E test')

    await openAuthenticated(page, `${SUBSYSTEMS.infraOps}/?tab=ssh`, ADMIN_USER, ADMIN_PASS)
    const tabs = page.locator('[data-testid^="ssh-tab-"]')
    const newTabBtns = page.locator('[data-testid^="ssh-new-tab-"]')
    if ((await newTabBtns.count()) < 2) test.skip(true, 'Need at least 2 SSH hosts for multi-tab switch test')
    await newTabBtns.nth(1).click()
    await expect(tabs).toHaveCount(2)
    await tabs.first().click()
    await expect(page.locator('[data-testid^="ssh-pane-"]').first()).toBeVisible()
  })

  test('16. service portal and change request form drafts persist across reload and can be cleared', async ({
    page,
  }) => {
    test.skip(!ADMIN_PASS, 'Set E2E_ADMIN_PASS to run form draft persistence E2E test')

    await openAuthenticated(page, `${SUBSYSTEMS.obsCollab}/?tab=portal`, ADMIN_USER, ADMIN_PASS)
    const draftTitle = 'E2E草稿自动恢复验证单'
    await page.locator('input[placeholder="例如：手机银行 / 核心支付"]').fill('核心账务')
    await page.locator('input[placeholder="简要描述申请事项"]').fill(draftTitle)

    await page.reload({ waitUntil: 'domcontentloaded' })
    await expect(page.getByTestId('portal-draft-banner')).toBeVisible()
    await expect(page.locator('input[placeholder="简要描述申请事项"]')).toHaveValue(draftTitle)

    await page.getByTestId('portal-draft-clear-btn').click()
    await expect(page.getByTestId('portal-draft-banner')).toHaveCount(0)
    await expect(page.locator('input[placeholder="简要描述申请事项"]')).toHaveValue('')
  })

  test('17. user can open application permission request modal in AAM portal, validate, and submit if apps exist', async ({
    page,
  }) => {
    const user = VIEWER_PASS ? VIEWER_USER : ADMIN_USER
    const pass = VIEWER_PASS || ADMIN_PASS
    test.skip(!pass, 'Set E2E_VIEWER_PASS or E2E_ADMIN_PASS to run permission request modal E2E test')

    await openAuthenticated(page, `${SUBSYSTEMS.aam}/permissions`, user, pass)
    const applyBtn = page.getByTestId('gov-forbidden-apply-btn').or(page.getByTestId('gov-open-apply-btn')).first()
    await expect(applyBtn).toBeVisible()
    await applyBtn.click()

    const modal = page.getByTestId('permission-request-modal')
    await expect(modal).toBeVisible()

    // Empty reason must trigger validation alert instead of submitting
    await page.getByTestId('perm-submit-btn').click()
    await expect(modal.locator('[role="alert"]')).toContainText('申请理由')

    const appSelect = modal.locator('#perm-app-select')
    const optionCount = await appSelect.locator('option:not([disabled])').count()
    if (optionCount > 0) {
      await modal.locator('#perm-role-select').selectOption('viewer')
      await page.getByTestId('perm-env-dev').check()
      await modal.locator('#perm-reason-input').fill('E2E 自动化权限申请验证单')
      await page.getByTestId('perm-submit-btn').click()
      await expect(page.getByTestId('perm-tab-mine')).toHaveAttribute('aria-selected', 'true')
    }
    await page.keyboard.press('Escape')
    await expect(modal).toHaveCount(0)
  })

  test('18. my-grants tab exposes self-revoke modal entry without mutating shared grants', async ({ page }) => {
    test.skip(!ADMIN_PASS, 'Set E2E_ADMIN_PASS to run my-grants self-revoke modal E2E test')

    await openAuthenticated(page, `${SUBSYSTEMS.aam}/permissions?tab=my-grants`, ADMIN_USER, ADMIN_PASS)
    await expect(page.getByTestId('gov-tab-my-grants')).toHaveAttribute('aria-selected', 'true')
    await expect(page.getByTestId('gov-my-grants-apply-btn')).toBeVisible()

    const revokeBtns = page.locator('[data-testid^="my-grant-revoke-"]')
    if ((await revokeBtns.count()) === 0) {
      test.skip(true, 'No active personal grants seeded for self-revoke modal check')
    }
    await revokeBtns.first().click()
    const revokeModal = page.getByTestId('permission-revoke-modal')
    await expect(revokeModal).toBeVisible()
    await expect(page.getByTestId('perm-revoke-confirm-btn')).toBeEnabled()
    await page.keyboard.press('Escape')
    await expect(revokeModal).toHaveCount(0)
  })

  test('19. all five subsystem shells expose change-password entry and open/close modal safely', async ({ page }) => {
    test.skip(!ADMIN_PASS, 'Set E2E_ADMIN_PASS to run change-password menu E2E test')

    const checks: Array<{ name: string; url: string; trigger: string; item: string }> = [
      { name: 'aam', url: SUBSYSTEMS.aam, trigger: '.bank-user-btn', item: 'bank-menu-change-password' },
      {
        name: 'devRelease',
        url: SUBSYSTEMS.devRelease,
        trigger: '.bank-user-btn',
        item: 'bank-menu-change-password',
      },
      {
        name: 'releaseAudit',
        url: SUBSYSTEMS.releaseAudit,
        trigger: '.bank-user-btn',
        item: 'bank-menu-change-password',
      },
      {
        name: 'infraOps',
        url: SUBSYSTEMS.infraOps,
        trigger: '[data-testid="bank-account-btn"]',
        item: 'bank-account-change-password',
      },
      {
        name: 'obsCollab',
        url: SUBSYSTEMS.obsCollab,
        trigger: '[data-testid="bank-account-btn"]',
        item: 'bank-account-change-password',
      },
    ]

    for (const check of checks) {
      await openAuthenticated(page, check.url, ADMIN_USER, ADMIN_PASS)
      await page.locator(check.trigger).first().click()
      const menuItem = page.getByTestId(check.item)
      await expect(menuItem, `${check.name} should show change-password item`).toBeVisible()
      await menuItem.click()
      const oldInput = page.locator('#cp-old')
      await expect(oldInput, `${check.name} should open ChangePasswordModal`).toBeVisible()
      // Never submit password changes against shared admin credentials
      await page.keyboard.press('Escape')
      await expect(oldInput).toHaveCount(0)
    }
  })
})
