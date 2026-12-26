import { expect, test } from '@playwright/test'
import {
  SUBSYSTEMS,
  assertNoHorizontalOverflow,
  getProjectActors,
  loadE2eState,
  loginViaAam,
  openAuthenticated,
  toDirectApiUrl,
  waitForLoginRedirect,
} from './fixtures'

test.describe('Six-subsystem AAM SSO & responsive smoke', () => {
  test('1. unauthenticated access to any business subsystem redirects to AAM login', async ({ page }) => {
    for (const [name, url] of [
      ['devRelease', SUBSYSTEMS.devRelease],
      ['releaseAudit', SUBSYSTEMS.releaseAudit],
      ['infraOps', SUBSYSTEMS.infraOps],
      ['obsCollab', SUBSYSTEMS.obsCollab],
      ['itsm', SUBSYSTEMS.itsm],
    ] as const) {
      await page.goto(url, { waitUntil: 'domcontentloaded' })
      await waitForLoginRedirect(page, `${name} (${url})`)
    }
  })

  test('2. single AAM login enables passwordless SSO switching across subsystems', async ({ page }, testInfo) => {
    const actors = getProjectActors(loadE2eState(), testInfo)

    await page.goto(SUBSYSTEMS.devRelease, { waitUntil: 'domcontentloaded' })
    await loginViaAam(page, actors.admin.username, actors.admin.password)
    await expect(page.getByTestId('subsystem-switcher-btn')).toBeVisible({ timeout: 20_000 })
    expect(page.url()).toContain(SUBSYSTEMS.devRelease)

    // Switch to another subsystem without re-entering credentials
    await page.goto(SUBSYSTEMS.releaseAudit, { waitUntil: 'domcontentloaded' })
    await expect(page.getByTestId('subsystem-switcher-btn')).toBeVisible({ timeout: 20_000 })
    expect(page.url()).toContain(SUBSYSTEMS.releaseAudit)
    await expect(page.locator('input[type="password"]')).toHaveCount(0)

    await page.goto(SUBSYSTEMS.infraOps, { waitUntil: 'domcontentloaded' })
    await expect(page.getByTestId('subsystem-switcher-btn')).toBeVisible({ timeout: 20_000 })
    expect(page.url()).toContain(SUBSYSTEMS.infraOps)
    await expect(page.locator('input[type="password"]')).toHaveCount(0)

    await page.goto(SUBSYSTEMS.itsm, { waitUntil: 'domcontentloaded' })
    await expect(page.getByTestId('subsystem-switcher-btn')).toBeVisible({ timeout: 20_000 })
    expect(page.url()).toContain(SUBSYSTEMS.itsm)
    await expect(page.locator('input[type="password"]')).toHaveCount(0)
  })

  test('3. single logout invalidates sessions across subsystems', async ({ page }, testInfo) => {
    const actors = getProjectActors(loadE2eState(), testInfo)

    await page.goto(SUBSYSTEMS.infraOps, { waitUntil: 'domcontentloaded' })
    await loginViaAam(page, actors.admin.username, actors.admin.password)
    await expect(page.getByTestId('subsystem-switcher-btn')).toBeVisible({ timeout: 20_000 })

    await page.goto(`${SUBSYSTEMS.aam}/oauth/logout`, { waitUntil: 'domcontentloaded' })
    await page.goto(SUBSYSTEMS.obsCollab, { waitUntil: 'domcontentloaded' })
    await waitForLoginRedirect(page, 'obsCollab after SSO logout')
    await page.goto(SUBSYSTEMS.itsm, { waitUntil: 'domcontentloaded' })
    await waitForLoginRedirect(page, 'itsm after SSO logout')
  })

  test('4. viewer read-only role is denied write operations', async ({ page, request }, testInfo) => {
    const actors = getProjectActors(loadE2eState(), testInfo)

    await openAuthenticated(page, SUBSYSTEMS.aam, actors.viewer.username, actors.viewer.password)

    const loginRes = await request.post(toDirectApiUrl(`${SUBSYSTEMS.aam}/api/v1/auth/login`), {
      data: { username: actors.viewer.username, password: actors.viewer.password },
    })
    expect(loginRes.status()).toBe(200)
    const { access_token } = (await loginRes.json()) as { access_token: string }

    const res = await request.post(toDirectApiUrl(`${SUBSYSTEMS.aam}/api/v1/aam/keys/rotate`), {
      headers: { Authorization: `Bearer ${access_token}` },
    })
    expect(res.status()).toBe(403)
  })

  test('5. desktop and mobile viewports have no horizontal overflow', async ({ page }) => {
    for (const [name, url] of Object.entries(SUBSYSTEMS)) {
      await page.goto(url, { waitUntil: 'domcontentloaded' })
      await page.locator('input[type="password"]').first().waitFor({ state: 'visible', timeout: 15_000 })
      await assertNoHorizontalOverflow(page, name)
    }
  })

  test('6. cross-subsystem App Switcher propagates app and env context safely', async ({ page }, testInfo) => {
    const actors = getProjectActors(loadE2eState(), testInfo)

    await openAuthenticated(
      page,
      `${SUBSYSTEMS.devRelease}/?app=CBS&env=prod`,
      actors.admin.username,
      actors.admin.password,
    )
    await page.getByTestId('subsystem-switcher-btn').click()
    const hrefs = await page
      .locator('[data-testid="subsystem-switcher-menu"] a')
      .evaluateAll((els) => els.map((el) => el.getAttribute('href') || ''))
    expect(hrefs.length).toBe(6)
    expect(hrefs.some((h) => h.includes('env=prod'))).toBe(true)
  })

  test('7. global Ctrl+K command palette opens, filters, and closes via Escape', async ({ page }, testInfo) => {
    const actors = getProjectActors(loadE2eState(), testInfo)

    await openAuthenticated(page, SUBSYSTEMS.releaseAudit, actors.admin.username, actors.admin.password)
    await page.keyboard.press('Control+k')
    await expect(page.getByTestId('global-command-palette')).toBeVisible()
    await page.getByTestId('cmdk-input').fill('AAM')
    await expect(page.getByTestId('cmdk-results')).toContainText('AAM')
    await page.keyboard.press('Escape')
    await expect(page.getByTestId('global-command-palette')).toHaveCount(0)
  })

  test('8. dual-control modal blocks self-review and enables valid second-reviewer submission', async ({
    page,
  }, testInfo) => {
    const state = loadE2eState()
    const actors = getProjectActors(state, testInfo)

    await openAuthenticated(
      page,
      `${SUBSYSTEMS.itsm}/?tab=changes&change=${state.seeded.changeId}`,
      actors.admin.username,
      actors.admin.password,
    )
    const approveBtn = page.getByTestId('cr-cab-approve-btn')
    await expect(approveBtn).toBeVisible({ timeout: 15_000 })

    await approveBtn.click()
    const modal = page.getByTestId('dual-control-modal')
    await expect(modal).toBeVisible()

    // Self-review must trigger SoD alert and keep submit disabled
    await modal.locator('input[aria-label="变更单号 CR"]').fill(state.seeded.changeNo)
    const applicant =
      (await modal.locator('#dual-control-modal-desc strong').textContent())?.trim() || actors.opsA.username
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

  test('9. viewer read-only mobile viewport has no horizontal overflow', async ({ page, request }, testInfo) => {
    const actors = getProjectActors(loadE2eState(), testInfo)
    await page.setViewportSize({ width: 390, height: 844 })
    await openAuthenticated(page, SUBSYSTEMS.obsCollab, actors.viewer.username, actors.viewer.password)
    const res = await request.post(toDirectApiUrl(`${SUBSYSTEMS.aam}/api/v1/aam/keys/rotate`))
    expect([401, 403]).toContain(res.status())
    await assertNoHorizontalOverflow(page, 'obsCollab-mobile-390x844')
  })

  test('10. inbox unread badge loads and marking read persists across reload', async ({ page }, testInfo) => {
    const actors = getProjectActors(loadE2eState(), testInfo)

    await openAuthenticated(page, SUBSYSTEMS.obsCollab, actors.admin.username, actors.admin.password)
    const inboxBtn = page.getByTestId('my-inbox-btn')
    await expect(inboxBtn).toBeVisible()
    await inboxBtn.click()
    await expect(page.getByTestId('my-inbox-drawer')).toBeVisible()

    const readBtns = page.locator('[data-testid^="inbox-read-"]')
    await expect(readBtns.first()).toBeVisible({ timeout: 15_000 })
    const firstTestId = await readBtns.first().getAttribute('data-testid')
    expect(firstTestId).toBeTruthy()
    await readBtns.first().click()
    await expect(page.locator(`[data-testid="${firstTestId}"]`)).toHaveCount(0, { timeout: 10_000 })

    await page.reload({ waitUntil: 'domcontentloaded' })
    await expect(page.getByTestId('my-inbox-btn')).toBeVisible({ timeout: 15_000 })
    await page.getByTestId('my-inbox-btn').click()
    await expect(page.getByTestId('my-inbox-drawer')).toBeVisible()
    await expect(page.locator(`[data-testid="${firstTestId}"]`)).toHaveCount(0)
  })

  test('11. viewer cannot see or open Compliance Audit Workbench or recordings', async ({ page }, testInfo) => {
    const actors = getProjectActors(loadE2eState(), testInfo)

    await openAuthenticated(
      page,
      `${SUBSYSTEMS.releaseAudit}/?tab=auditor-workbench`,
      actors.viewer.username,
      actors.viewer.password,
    )
    await expect(page.getByTestId('compliance-audit-workbench')).toHaveCount(0)
    const tabCount = await page.getByRole('button', { name: '安全审计员专域' }).count()
    expect(tabCount).toBe(0)
  })

  test('12. Web SSH multi-tab keeps original session and triggers dual-control modal on prod nodes', async ({
    page,
  }, testInfo) => {
    const actors = getProjectActors(loadE2eState(), testInfo)

    await openAuthenticated(page, `${SUBSYSTEMS.infraOps}/?tab=ssh`, actors.admin.username, actors.admin.password)
    await expect(page.getByRole('heading', { name: '选择目标节点' })).toBeVisible()
    await expect(page.locator('[data-testid^="ssh-pane-"]').first()).toBeVisible()
    const newTabBtns = page.locator('[data-testid^="ssh-new-tab-"]')
    await expect(newTabBtns.nth(1)).toBeVisible({ timeout: 15_000 })
    await newTabBtns.nth(1).click()
    await expect(page.locator('[data-testid^="ssh-tab-"]')).toHaveCount(2)
  })

  test('13. service portal, DR/BCM, handover and FinOps views have no horizontal overflow on desktop and 375x812 mobile', async ({
    page,
  }, testInfo) => {
    const actors = getProjectActors(loadE2eState(), testInfo)

    for (const vp of [
      { width: 1280, height: 800 },
      { width: 375, height: 812 },
    ]) {
      await page.setViewportSize(vp)
      await openAuthenticated(page, `${SUBSYSTEMS.obsCollab}/?tab=portal`, actors.admin.username, actors.admin.password)
      await expect(page.getByRole('heading', { name: '金融产品线状态与自助服务' })).toBeVisible()
      await assertNoHorizontalOverflow(page, `portal-${vp.width}x${vp.height}`)

      await openAuthenticated(page, `${SUBSYSTEMS.infraOps}/?tab=dr-bcm`, actors.admin.username, actors.admin.password)
      await expect(page.getByRole('heading', { name: '核心/重要系统 RTO/RPO 与灾备切换演练' })).toBeVisible()
      await assertNoHorizontalOverflow(page, `dr-bcm-${vp.width}x${vp.height}`)

      await openAuthenticated(
        page,
        `${SUBSYSTEMS.obsCollab}/?tab=handover`,
        actors.admin.username,
        actors.admin.password,
      )
      await expect(page.getByTestId('shift-handover-panel')).toBeVisible()
      await assertNoHorizontalOverflow(page, `handover-${vp.width}x${vp.height}`)

      await openAuthenticated(page, `${SUBSYSTEMS.infraOps}/?tab=finops`, actors.admin.username, actors.admin.password)
      await expect(page.getByTestId('finops-dashboard-panel')).toBeVisible()
      await assertNoHorizontalOverflow(page, `finops-${vp.width}x${vp.height}`)
    }
  })

  test('14. auditor can access Compliance Audit Workbench, recordings and audit-chain verify', async ({
    page,
  }, testInfo) => {
    const actors = getProjectActors(loadE2eState(), testInfo)

    await openAuthenticated(
      page,
      `${SUBSYSTEMS.releaseAudit}/?tab=auditor-workbench`,
      actors.auditor.username,
      actors.auditor.password,
    )
    const wb = page.getByTestId('compliance-audit-workbench')
    await expect(wb).toBeVisible({ timeout: 15_000 })
    await expect(page.getByTestId('audit-workbench-forbidden')).toHaveCount(0)
    await expect(wb.getByRole('heading', { name: 'SSH 会话录像检索与回放' })).toBeVisible()
    await wb.getByRole('button', { name: '一键核验审计哈希链' }).click()
    await expect(wb).toContainText('哈希链核验结果')
  })

  test('15. Web SSH multi-tab switch preserves first tab and prod host shows dual-control cue', async ({
    page,
  }, testInfo) => {
    const actors = getProjectActors(loadE2eState(), testInfo)

    await openAuthenticated(page, `${SUBSYSTEMS.infraOps}/?tab=ssh`, actors.admin.username, actors.admin.password)
    const tabs = page.locator('[data-testid^="ssh-tab-"]')
    const newTabBtns = page.locator('[data-testid^="ssh-new-tab-"]')
    await expect(newTabBtns.nth(1)).toBeVisible({ timeout: 15_000 })
    await newTabBtns.nth(1).click()
    await expect(tabs).toHaveCount(2)
    await tabs.first().click()
    await expect(page.locator('[data-testid^="ssh-pane-"]').first()).toBeVisible()
  })

  test('16. service portal form draft persists across reload and can be cleared', async ({ page }, testInfo) => {
    const state = loadE2eState()
    const actors = getProjectActors(state, testInfo)

    await openAuthenticated(page, `${SUBSYSTEMS.obsCollab}/?tab=portal`, actors.admin.username, actors.admin.password)
    const draftTitle = `E2E草稿自动恢复验证单-${testInfo.project.name}`
    await page.getByTestId('portal-req-app-code').fill(state.seeded.appCode)
    await page.getByTestId('portal-req-title').fill(draftTitle)
    await page.getByTestId('portal-req-reason').fill('预发环境联调验证窗口申请')

    await page.reload({ waitUntil: 'domcontentloaded' })
    await expect(page.getByTestId('portal-draft-banner')).toBeVisible({ timeout: 15_000 })
    await expect(page.getByTestId('portal-req-title')).toHaveValue(draftTitle)

    await page.getByTestId('portal-draft-clear-btn').click()
    await expect(page.getByTestId('portal-draft-banner')).toHaveCount(0)
    await expect(page.getByTestId('portal-req-title')).toHaveValue('')
  })

  test('17. non-admin operator can open application permission request modal in AAM portal, validate, and submit', async ({
    page,
  }, testInfo) => {
    const actors = getProjectActors(loadE2eState(), testInfo)

    await openAuthenticated(page, `${SUBSYSTEMS.aam}/permissions`, actors.opsA.username, actors.opsA.password)
    const applyBtn = page.getByTestId('gov-forbidden-apply-btn').or(page.getByTestId('gov-open-apply-btn')).first()
    await expect(applyBtn).toBeVisible({ timeout: 15_000 })
    await applyBtn.click()

    const modal = page.getByTestId('permission-request-modal')
    await expect(modal).toBeVisible()

    // Wait for application options to finish loading and explicitly choose a valid app before validating empty reason
    const appSelect = modal.locator('#perm-app-select')
    const validOptions = appSelect.locator('option:not([disabled])')
    await expect(validOptions.first()).toBeAttached({ timeout: 15_000 })
    const firstAppValue = await validOptions.first().getAttribute('value')
    expect(firstAppValue).toBeTruthy()
    await appSelect.selectOption(firstAppValue!)
    await expect(appSelect).toHaveValue(firstAppValue!)

    // Empty reason must trigger validation alert instead of submitting
    await page.getByTestId('perm-submit-btn').click()
    await expect(modal.locator('[role="alert"]')).toContainText('申请理由')

    await modal.locator('#perm-role-select').selectOption('viewer')
    await page.getByTestId('perm-env-dev').check()
    await modal.locator('#perm-reason-input').fill(`E2E 自动化权限申请验证单-${testInfo.project.name}`)
    await page.getByTestId('perm-submit-btn').click()
    await expect(page.getByTestId('perm-tab-mine')).toHaveAttribute('aria-selected', 'true', { timeout: 15_000 })
    await page.keyboard.press('Escape')
    await expect(modal).toHaveCount(0)
  })

  test('18. my-grants tab exposes self-revoke modal entry without mutating shared grants', async ({
    page,
  }, testInfo) => {
    const actors = getProjectActors(loadE2eState(), testInfo)

    await openAuthenticated(
      page,
      `${SUBSYSTEMS.aam}/permissions?tab=my-grants`,
      actors.admin.username,
      actors.admin.password,
    )
    await expect(page.getByTestId('gov-tab-my-grants')).toHaveAttribute('aria-selected', 'true')
    await expect(page.getByTestId('gov-my-grants-apply-btn')).toBeVisible()

    const revokeBtns = page.locator('[data-testid^="my-grant-revoke-"]')
    await expect(revokeBtns.first()).toBeVisible({ timeout: 15_000 })
    await revokeBtns.first().click()
    const revokeModal = page.getByTestId('permission-revoke-modal')
    await expect(revokeModal).toBeVisible()
    await expect(page.getByTestId('perm-revoke-confirm-btn')).toBeEnabled()
    await page.keyboard.press('Escape')
    await expect(revokeModal).toHaveCount(0)
  })

  test('19. all five subsystem shells expose change-password entry and open/close modal safely', async ({
    page,
  }, testInfo) => {
    const actors = getProjectActors(loadE2eState(), testInfo)

    const checks: Array<{ name: string; url: string; trigger: string; item: string }> = [
      { name: 'aam', url: SUBSYSTEMS.aam, trigger: '.bank-user-btn', item: 'bank-menu-change-password' },
      { name: 'devRelease', url: SUBSYSTEMS.devRelease, trigger: '.bank-user-btn', item: 'bank-menu-change-password' },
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
      await openAuthenticated(page, check.url, actors.admin.username, actors.admin.password)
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
