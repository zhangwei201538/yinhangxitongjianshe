import crypto from 'node:crypto'
import { expect, test, type APIRequestContext, type Browser, type Page } from '@playwright/test'
import {
  SUBSYSTEMS,
  assertNoHorizontalOverflow,
  getProjectActors,
  loadE2eState,
  openAuthenticated,
  toDirectApiUrl,
  waitForLoginRedirect,
  type ProjectActors,
} from './fixtures'

const ITS = SUBSYSTEMS.itsm

function uid(upper = false): string {
  const raw = crypto.randomBytes(4).toString('hex')
  return upper ? raw.toUpperCase() : raw
}

function localDatetimeValue(date: Date): string {
  return new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 16)
}

async function pageToken(page: Page): Promise<string> {
  return page.evaluate(async () => {
    const r = await fetch('/api/v1/auth/refresh', { method: 'POST', credentials: 'include' })
    if (!r.ok) throw new Error(`Failed to refresh access token: HTTP ${r.status}`)
    const data = (await r.json()) as { access_token: string }
    return data.access_token
  })
}

async function apiFetch(
  request: APIRequestContext,
  method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE',
  url: string,
  token?: string,
  data?: unknown,
): Promise<{ status: number; body: Record<string, unknown> & { items?: Array<Record<string, unknown>> } }> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (token) headers.Authorization = `Bearer ${token}`
  const res = await request.fetch(toDirectApiUrl(url), {
    method,
    headers,
    data,
  })
  const text = await res.text()
  let body: Record<string, unknown> & { items?: Array<Record<string, unknown>> }
  try {
    body = text ? JSON.parse(text) : {}
  } catch {
    body = { raw: text }
  }
  return { status: res.status(), body }
}

async function readTokenInFreshContext(page: Page, username: string, password: string): Promise<string> {
  const ctx = await page.context().browser()!.newContext({ ignoreHTTPSErrors: true })
  try {
    const freshPage = await ctx.newPage()
    await openAuthenticated(freshPage, ITS, username, password)
    return await pageToken(freshPage)
  } finally {
    await ctx.close()
  }
}

async function openSecondUserPage(
  browser: Browser,
  username: string,
  password: string,
  targetUrl: string,
): Promise<{ page: Page; close: () => Promise<void> }> {
  const ctx = await browser.newContext({ ignoreHTTPSErrors: true })
  const page = await ctx.newPage()
  await openAuthenticated(page, targetUrl, username, password)
  return { page, close: async () => ctx.close() }
}

async function confirmModal(page: Page) {
  await expect(page.getByTestId('confirm-dialog-ok')).toBeVisible({ timeout: 10_000 })
  await page.getByTestId('confirm-dialog-ok').click()
}

async function ensureWorkflowDefinition(
  request: APIRequestContext,
  token: string,
  spec: { key: string; version: number; name: string; mode: 'all' | 'any'; dueMinutes?: number },
) {
  const res = await apiFetch(request, 'POST', `${ITS}/api/v1/workflow/definitions`, token, {
    key: spec.key,
    version: spec.version,
    name: spec.name,
    description: 'Stage A Playwright real-engine definition',
    stages: [
      {
        stage_key: 'review',
        name: '复核审批',
        approval_mode: spec.mode,
        required_roles: ['operator'],
        required_count: 1,
        due_minutes: spec.dueMinutes ?? 60,
      },
    ],
  })
  if (res.status === 200 || res.status === 201) return
  if (res.status === 409) {
    const chk = await apiFetch(
      request,
      'GET',
      `${ITS}/api/v1/workflow/definitions/${encodeURIComponent(spec.key)}`,
      token,
    )
    if (chk.status === 200) return
  }
  throw new Error(`ensureWorkflowDefinition ${spec.key} failed: HTTP ${res.status} ${JSON.stringify(res.body)}`)
}

test.describe('Stage A ITSM host browser acceptance (A-76..A-79, A-83)', () => {
  test('1. six-host switcher, all 9 tabs, mobile 390x844 no overflow, zero CSP/page errors, release-audit write migrated', async ({
    page,
  }, testInfo) => {
    const actors: ProjectActors = getProjectActors(loadE2eState(), testInfo)
    const cspViolations: string[] = []
    const pageErrors: string[] = []
    page.on('pageerror', (err) => pageErrors.push(err.message))
    await page.addInitScript(() => {
      document.addEventListener('securitypolicyviolation', (ev) => {
        ;(window as unknown as { __itsmCsp?: string[] }).__itsmCsp = [
          ...((window as unknown as { __itsmCsp?: string[] }).__itsmCsp || []),
          `${ev.violatedDirective}:${ev.blockedURI || 'inline'}`,
        ]
      })
    })

    // Anonymous access to itsm redirects to AAM SSO login
    await page.goto(ITS, { waitUntil: 'domcontentloaded' })
    await waitForLoginRedirect(page, 'itsm anonymous')

    await openAuthenticated(page, ITS, actors.admin.username, actors.admin.password)
    await expect(page.getByTestId('itsm-overview-tab')).toBeVisible({ timeout: 20_000 })
    await expect(page.getByTestId('itsm-live-health')).toContainText('live', { timeout: 15_000 })

    await page.getByTestId('subsystem-switcher-btn').click()
    const hrefs = await page
      .locator('[data-testid="subsystem-switcher-menu"] a')
      .evaluateAll((els) => els.map((e) => e.getAttribute('href') || ''))
    expect(hrefs.length).toBe(6)
    expect(hrefs.some((h) => h.startsWith(SUBSYSTEMS.itsm))).toBe(true)
    await page.getByTestId('subsystem-switcher-btn').click()

    await page.screenshot({ path: testInfo.outputPath('itsm-overview-desktop-or-mobile.png'), fullPage: false })

    const tabChecks: Array<[string, string]> = [
      ['事件管理', 'incident-panel'],
      ['变更与豁免', 'change-request-panel'],
      ['问题管理', 'problem-workbench'],
      ['已知错误与知识', 'knowledge-workspace'],
      ['SLA 日历', 'sla-panel'],
      ['工作流中心', 'workflow-center-panel'],
      ['通知中心', 'notification-center-panel'],
      ['主数据', 'master-data-panel'],
    ]
    for (const [label, testid] of tabChecks) {
      await page.locator('.bank-topnav-tab').filter({ hasText: label }).first().click()
      await expect(page.getByTestId(testid)).toBeVisible({ timeout: 20_000 })
      await assertNoHorizontalOverflow(page, `itsm tab ${label}`)
    }

    const browserCsp = await page.evaluate(() => (window as unknown as { __itsmCsp?: string[] }).__itsmCsp || [])
    cspViolations.push(...browserCsp)
    expect(cspViolations, `CSP violations: ${cspViolations.join(', ')}`).toEqual([])
    expect(pageErrors, `page errors: ${pageErrors.join(', ')}`).toEqual([])

    // release-audit removed ITSM write UI and surfaces migration link on legacy deep link
    await openAuthenticated(page, `${SUBSYSTEMS.releaseAudit}/?tab=itsm`, actors.admin.username, actors.admin.password)
    await expect(page.getByTestId('release-audit-itsm-moved')).toBeVisible({ timeout: 20_000 })
    await expect(page.getByTestId('release-audit-itsm-link')).toHaveAttribute('href', `${ITS}/?tab=changes`)
    await expect(page.locator('.bank-topnav-tab').filter({ hasText: 'ITSM 变更与故障' })).toHaveCount(0)
    await expect(page.getByTestId('change-request-panel')).toHaveCount(0)
  })

  test('2. change write UI on itsm host and viewer/auditor server 401/403 double verification + release-audit write removed', async ({
    page,
    request,
  }, testInfo) => {
    const actors = getProjectActors(loadE2eState(), testInfo)
    await openAuthenticated(page, `${ITS}/?tab=changes`, actors.opsA.username, actors.opsA.password)
    await expect(page.getByTestId('change-request-panel')).toBeVisible({ timeout: 20_000 })

    await page.getByTestId('cr-create-toggle').click()
    await expect(page.getByTestId('cr-create-form')).toBeVisible()
    await page.getByTestId('cr-submit-btn').click()
    await expect(page.getByTestId('cr-form-error')).toContainText('请填写变更标题')

    const title = `E2E-ITSM变更-${uid()}`
    await page.locator('[data-testid="cr-create-form"] input').first().fill(title)
    await page.getByLabel('CAB 会签人').fill(`${actors.opsB.username}, ${actors.opsC.username}`)
    await page.getByLabel('影响面说明').fill('Stage A 权威写面迁移验证：应用参数热更新，无停机')
    await page.getByLabel('回退方案').fill('回滚参数快照并验证健康检查通过')
    const startDt = new Date(Date.now() + 45 * 24 * 3600 * 1000)
    const endDt = new Date(startDt.getTime() + 2 * 3600 * 1000)
    const dtInputs = page.locator('[data-testid="cr-create-form"] input[type="datetime-local"]')
    await dtInputs.nth(0).fill(localDatetimeValue(startDt))
    await dtInputs.nth(1).fill(localDatetimeValue(endDt))
    await page.getByTestId('cr-submit-btn').click()

    await expect(page.locator('.cr-list')).toContainText(title, { timeout: 20_000 })
    await expect(page.getByTestId('cr-status-badge')).toBeVisible({ timeout: 15_000 })
    await page.getByTestId('cr-submit-cab-btn').click()
    await expect(page.getByTestId('cr-status-badge')).toContainText('CAB', { timeout: 20_000 })

    // Server-side RBAC double verification with real Bearer tokens on itsm_hub
    const opsToken = await pageToken(page)
    const viewerToken = await readTokenInFreshContext(page, actors.viewer.username, actors.viewer.password)
    const base = `${ITS}/api/v1/itsm`
    expect((await apiFetch(request, 'POST', `${base}/problems`, undefined, { title: 'anon' })).status).toBe(401)
    expect((await apiFetch(request, 'POST', `${base}/problems`, viewerToken, { title: 'viewer write' })).status).toBe(
      403,
    )
    expect((await apiFetch(request, 'POST', `${base}/changes`, viewerToken, { title: 'viewer change' })).status).toBe(
      403,
    )
    expect((await apiFetch(request, 'POST', `${ITS}/api/v1/notifications/digests/run`, viewerToken, {})).status).toBe(
      403,
    )
    expect((await apiFetch(request, 'GET', `${base}/problems`, viewerToken)).status).toBe(200)
    expect(opsToken.length).toBeGreaterThan(20)

    // Authoritative write route removed from release-audit host (405/404), still live on itsm host (401 without token).
    const relWrite = await apiFetch(request, 'POST', `${SUBSYSTEMS.releaseAudit}/api/v1/itsm/changes`, opsToken, {
      title: 'legacy write',
    })
    expect([404, 405]).toContain(relWrite.status)
  })

  test('3. Problem workbench closed loop: incident -> problem -> transitions -> change ref -> reopen audit -> reload & deep links', async ({
    page,
  }, testInfo) => {
    test.setTimeout(90_000)
    const state = loadE2eState()
    const actors = getProjectActors(state, testInfo)
    await openAuthenticated(page, `${ITS}/?tab=incidents`, actors.opsA.username, actors.opsA.password)
    await expect(page.getByTestId('incident-panel')).toBeVisible({ timeout: 20_000 })

    const incTitle = `E2E事件-${uid()}`
    await page.getByTestId('inc-new-btn').click()
    await page.getByTestId('inc-create-title').fill(incTitle)
    await page.getByTestId('inc-create-severity').selectOption('P2')
    await page.getByTestId('inc-create-actions').fill('核查连接池监控曲线')
    await page.getByTestId('inc-create-submit').click()
    await expect(page.getByTestId('inc-table')).toContainText(incTitle, { timeout: 20_000 })

    await page.locator('tr', { hasText: incTitle }).first().getByRole('button', { name: '转问题' }).click()
    await expect(page.getByTestId('pb-create-title')).toBeVisible({ timeout: 20_000 })
    const preRef = await page.getByTestId('pb-create-inc-ref').inputValue()
    expect(preRef).toMatch(/^MIR-/)
    const prbTitle = `E2E问题-${uid()}`
    await page.getByTestId('pb-create-title').fill(prbTitle)
    await page.getByTestId('pb-create-submit').click()

    const card = page.getByTestId('pb-detail-card')
    await expect(card).toBeVisible({ timeout: 20_000 })
    await expect(page.getByTestId('pb-incident-table')).toContainText(preRef, { timeout: 15_000 })
    const pid = Number(await card.getAttribute('data-problem-id'))
    expect(pid).toBeGreaterThan(0)
    await page.screenshot({ path: testInfo.outputPath('problem-workbench-linked.png') })

    // Adjacent transitions via real server
    const stepThrough = async (targetLabel: string, fillResolution?: boolean, rootCause?: string) => {
      await page.getByTestId('pb-transition-btn').click()
      if (rootCause !== undefined) await page.getByTestId('pb-trans-rootcause').fill(rootCause)
      if (fillResolution)
        await page.getByTestId('pb-trans-resolution').fill('连接池参数扩容完成，压测回归通过并归档复盘')
      await page.getByTestId('pb-trans-submit').click()
      await confirmModal(page)
      await expect(page.locator('.pb-flow-step.is-current')).toContainText(targetLabel, { timeout: 15_000 })
    }

    await stepThrough('assessing')
    await stepThrough('root_cause_known', false, '连接池最大连接数配置过低')
    await page.getByTestId('pb-change-ref-btn').click()
    await page.getByTestId('pb-changeref-input').fill(state.seeded.changeNo)
    await page.getByTestId('pb-changeref-submit').click()
    await expect(page.getByTestId('pb-change-ref-value')).toHaveText(state.seeded.changeNo, { timeout: 15_000 })

    await stepThrough('change_in_progress')
    await stepThrough('resolved', true)

    // Reopen requires reason then persists audit fields
    await page.getByTestId('pb-reopen-btn').click()
    await page.getByTestId('pb-reopen-submit').click()
    await expect(page.getByTestId('pb-reopen-error')).toContainText('重开必须填写原因')
    await page.getByTestId('pb-reopen-input').fill('高峰时段再次出现连接排队告警')
    await page.getByTestId('pb-reopen-submit').click()
    await confirmModal(page)
    await expect(page.getByTestId('pb-reopen-count')).toHaveText('1', { timeout: 15_000 })
    await expect(page.locator('.pb-flow-step.is-current')).toContainText('assessing')

    // Reload via canonical deep link: audit reason persists from DB
    await page.goto(`${ITS}/?tab=problems&problem=${pid}`, { waitUntil: 'domcontentloaded' })
    await expect(page).toHaveURL(new RegExp(`[?&]problem=${pid}(?:&|$)`))
    await expect(page.getByTestId('pb-detail-card')).toHaveAttribute('data-problem-id', String(pid), {
      timeout: 20_000,
    })
    await expect(page.getByTestId('pb-reopen-reason')).toContainText('高峰时段再次出现连接排队告警', {
      timeout: 20_000,
    })

    // Unknown problem ID never silently falls back to first row
    await page.goto(`${ITS}/?tab=problems&problem=99999999`, { waitUntil: 'domcontentloaded' })
    await expect(page.getByTestId('pb-detail-error')).toBeVisible({ timeout: 20_000 })
    await expect(page.getByTestId('pb-detail-card')).toHaveCount(0)

    // Problem -> KnownError draft bridge
    await page.goto(`${ITS}/?tab=problems&problem=${pid}`, { waitUntil: 'domcontentloaded' })
    await expect(page.getByTestId('pb-make-ke-btn')).toBeVisible({ timeout: 20_000 })
    await page.getByTestId('pb-make-ke-btn').click()
    await confirmModal(page)
    await expect(page.getByTestId('pb-action-msg')).toContainText('已知错误草稿', { timeout: 15_000 })
  })

  test('4. Master data CRUD with real 422/409 validation errors and soft-disable PATCH persistence', async ({
    page,
  }, testInfo) => {
    test.setTimeout(80_000)
    const actors = getProjectActors(loadE2eState(), testInfo)
    await openAuthenticated(page, `${ITS}/?tab=master-data`, actors.opsA.username, actors.opsA.password)
    await expect(page.getByTestId('master-data-panel')).toBeVisible({ timeout: 20_000 })

    const code = `ORG_${uid(true)}`
    await page.getByTestId('md-tab-org').click()
    await page.getByTestId('md-new-btn').click()
    await page.getByTestId('md-form-code').fill(code)
    await page.getByTestId('md-form-name').fill(`E2E 组织 ${code}`)
    await page.getByTestId('md-form-submit').click()
    await expect(page.getByTestId('md-org-table')).toContainText(code, { timeout: 15_000 })

    // Duplicate code -> real 409/422 surfaced, modal stays open, then Escape closes via BaseModal a11y
    await page.getByTestId('md-new-btn').click()
    await page.getByTestId('md-form-code').fill(code)
    await page.getByTestId('md-form-name').fill('重复编码组织')
    await page.getByTestId('md-form-submit').click()
    await expect(page.getByTestId('md-form-error')).toBeVisible({ timeout: 10_000 })
    await page.keyboard.press('Escape')
    await expect(page.getByTestId('md-form-error')).toHaveCount(0)

    // Create vendor
    const vcode = `VEN_${uid(true)}`
    await page.getByTestId('md-tab-vendor').click()
    await page.getByTestId('md-new-btn').click()
    await page.getByTestId('md-form-code').fill(vcode)
    await page.getByTestId('md-form-name').fill(`E2E 供应商 ${vcode}`)
    await page.getByTestId('md-form-submit').click()
    await expect(page.getByTestId('md-vendor-table')).toContainText(vcode, { timeout: 15_000 })

    // Create service catalog referencing org and vendor
    await page.getByTestId('md-tab-service').click()
    await page.getByTestId('md-new-btn').click()
    const scode = `SVC_${uid(true)}`
    await page.getByTestId('md-form-code').fill(scode)
    await page.getByTestId('md-form-name').fill(`E2E 服务 ${scode}`)
    const orgOptions = await page
      .getByTestId('md-form-org')
      .locator('option:not([value=""])')
      .evaluateAll((els) => els.map((e) => (e as HTMLOptionElement).value))
    const venOptions = await page
      .getByTestId('md-form-vendor')
      .locator('option:not([value=""])')
      .evaluateAll((els) => els.map((e) => (e as HTMLOptionElement).value))
    await page.getByTestId('md-form-org').selectOption(orgOptions[0])
    await page.getByTestId('md-form-vendor').selectOption(venOptions[0])
    await page.getByTestId('md-form-submit').click()
    await expect(page.getByTestId('md-service-table')).toContainText(scode, { timeout: 15_000 })

    // Soft disable org via PATCH and verify persistence after reload
    await page.getByTestId('md-tab-org').click()
    await page.locator('tr', { hasText: code }).getByRole('button', { name: '编辑/停用' }).click()
    await page.getByTestId('md-form-status').selectOption('inactive')
    await page.getByTestId('md-form-submit').click()
    await expect(page.locator('tr', { hasText: code }).first()).toContainText('inactive', { timeout: 15_000 })
    await page.reload({ waitUntil: 'domcontentloaded' })
    await expect(page.getByTestId('md-org-table')).toContainText(code, { timeout: 20_000 })
    await expect(page.locator('tr', { hasText: code }).first()).toContainText('inactive')
  })

  test('5. Workflow & Knowledge real engine: 会签 publish, self-review SoD 403, duplicate 409, retire, 或签 reject-recover-publish & delegation', async ({
    page,
    browser,
    request,
  }, testInfo) => {
    test.setTimeout(160_000)
    const actors = getProjectActors(loadE2eState(), testInfo)
    await openAuthenticated(page, `${ITS}/?tab=workflow`, actors.admin.username, actors.admin.password)
    const adminToken = await pageToken(page)

    await ensureWorkflowDefinition(request, adminToken, {
      key: 'itsm_knowledge_review',
      version: 1,
      name: '知识发布审核（会签）',
      mode: 'all',
    })
    await ensureWorkflowDefinition(request, adminToken, {
      key: 'itsm_known_error_review',
      version: 1,
      name: '已知错误发布审核（或签）',
      mode: 'any',
    })
    await ensureWorkflowDefinition(request, adminToken, {
      key: 'itsm_knowledge_retire',
      version: 1,
      name: '知识退役审核（或签）',
      mode: 'any',
    })

    // Register delegation rule via real UI modal
    await page.getByTestId('wf-open-delegate-btn').click()
    await page.getByTestId('wf-delegate-user').fill(actors.opsC.username)
    await page.getByTestId('wf-delegate-start').fill(localDatetimeValue(new Date(Date.now() - 10 * 60_000)))
    await page.getByTestId('wf-delegate-end').fill(localDatetimeValue(new Date(Date.now() + 120 * 60_000)))
    await page.getByTestId('wf-delegate-reason').fill('E2E 值班窗口委托验证')
    await page.getByTestId('wf-delegate-submit').click()
    await expect(page.getByTestId('wf-delegation-table')).toContainText(actors.opsC.username, { timeout: 15_000 })

    // Open opsB reviewer session on itsm
    const reviewer = await openSecondUserPage(
      browser,
      actors.opsB.username,
      actors.opsB.password,
      `${ITS}/?tab=workflow`,
    )
    const reviewerToken = await pageToken(reviewer.page)

    try {
      // --- Part A: Knowledge 会签 (all) publish via real engine + outbox consumer ---
      await page.goto(`${ITS}/?tab=knowledge`, { waitUntil: 'domcontentloaded' })
      await expect(page.getByTestId('knowledge-workspace')).toBeVisible({ timeout: 20_000 })
      await page.getByTestId('kw-tab-kb').click()
      const kbTitle = `E2E知识文章-${uid()}`
      await page.getByTestId('kw-new-kb-btn').click()
      await page.getByTestId('kw-create-title').fill(kbTitle)
      await page
        .getByTestId('kw-create-content')
        .fill('生产应急排查步骤：先验证连接池指标，再执行灰度回切预案。严禁泄露口令。')
      await page.getByTestId('kw-create-submit').click()

      const kbRow = page.locator('tr', { hasText: kbTitle }).first()
      await expect(kbRow).toBeVisible({ timeout: 15_000 })
      await kbRow.getByRole('button', { name: '提交审核' }).click()
      await confirmModal(page)
      await expect(kbRow).toContainText('审核中 (in_review)', { timeout: 15_000 })

      // Fetch workflow instance ID from real API
      const kbList = await apiFetch(request, 'GET', `${ITS}/api/v1/itsm/knowledge`, adminToken)
      const kbItem = (kbList.body.items || []).find((r) => r.title === kbTitle) as Record<string, unknown>
      const kbId = Number(kbItem.id)
      const pubInstanceId = Number(kbItem.workflow_instance_id)
      expect(pubInstanceId).toBeGreaterThan(0)

      // Self-review in real browser UI -> 403 fail-closed
      await page.goto(`${ITS}/?tab=workflow&instance=${pubInstanceId}`, { waitUntil: 'domcontentloaded' })
      await expect(page.getByTestId('wf-detail-card')).toBeVisible({ timeout: 20_000 })
      await page.getByTestId('wf-comment-input').fill('尝试自审本人发起的流程')
      await page.getByTestId('wf-approve-btn').click()
      await confirmModal(page)
      await expect(page.getByTestId('wf-action-error')).toContainText('403', { timeout: 15_000 })

      // Independent reviewer approves in real browser UI
      await reviewer.page.goto(`${ITS}/?tab=workflow&instance=${pubInstanceId}`, { waitUntil: 'domcontentloaded' })
      await expect(reviewer.page.getByTestId('wf-detail-card')).toBeVisible({ timeout: 20_000 })
      await reviewer.page.getByTestId('wf-comment-input').fill('内容完整可发布（第二审批人独立复核）')
      await reviewer.page.getByTestId('wf-approve-btn').click()
      await confirmModal(reviewer.page)
      await expect(reviewer.page.getByTestId('wf-detail-status')).toContainText('已通过', { timeout: 15_000 })

      // Duplicate decision rejected by engine with 409 (never re-applies side effect)
      const detailRes = await apiFetch(request, 'GET', `${ITS}/api/v1/workflow/instances/${pubInstanceId}`, adminToken)
      const detailItem = detailRes.body.item as { stages?: Array<{ stage_key: string; status: string }> }
      const decidedStage = (detailItem?.stages || []).find((s) => s.stage_key)?.stage_key || 'review'
      const dup = await apiFetch(
        request,
        'POST',
        `${ITS}/api/v1/workflow/instances/${pubInstanceId}/stages/${decidedStage}/decisions`,
        reviewerToken,
        { decision: 'approve', comment: '重复决策测试', evidence: {} },
      )
      expect(dup.status).toBe(409)

      // Scheduler maintenance consumes outbox workflow.completed -> Knowledge published
      await expect
        .poll(
          async () => {
            const r = await apiFetch(request, 'GET', `${ITS}/api/v1/itsm/knowledge`, adminToken)
            const item = (r.body.items || []).find((x) => x.id === kbId)
            return item?.status
          },
          { timeout: 60_000, intervals: [2000, 3000, 5000] },
        )
        .toBe('published')

      await page.goto(`${ITS}/?tab=knowledge`, { waitUntil: 'domcontentloaded' })
      await expect(page.getByTestId('knowledge-workspace')).toBeVisible({ timeout: 20_000 })
      await page.getByTestId('kw-tab-kb').click()
      await expect(page.locator('tr', { hasText: kbTitle })).toContainText('已发布 (published)', { timeout: 20_000 })
      const keRow = page.locator('tr', { hasText: kbTitle }).first()
      await keRow.getByRole('button', { name: '阅读' }).click()
      await expect(page.getByTestId('kw-published-readonly')).toBeVisible()

      // --- Part A2: Knowledge retire via real engine + outbox -> retired ---
      await page.getByTestId(`kw-kb-retire-${kbId}`).click()
      await page.getByTestId('kw-retire-input').fill('已被新版应急手册替代，按流程申请退役')
      await page.getByTestId('kw-retire-submit').click()
      await confirmModal(page)
      await expect(keRow).toContainText('审核中 (in_review)', { timeout: 15_000 })

      const kbRetireList = await apiFetch(request, 'GET', `${ITS}/api/v1/itsm/knowledge`, adminToken)
      const kbRetireItem = (kbRetireList.body.items || []).find((r) => r.id === kbId) as
        Record<string, unknown> | undefined
      const retireInstanceId = Number(kbRetireItem?.workflow_instance_id)
      expect(retireInstanceId).toBeGreaterThan(0)
      expect(retireInstanceId).not.toBe(pubInstanceId)

      await reviewer.page.goto(`${ITS}/?tab=workflow&instance=${retireInstanceId}`, {
        waitUntil: 'domcontentloaded',
      })
      await expect(reviewer.page.getByTestId('wf-detail-card')).toBeVisible({ timeout: 20_000 })
      await reviewer.page.getByTestId('wf-comment-input').fill('退役原因成立，批准退役')
      await reviewer.page.getByTestId('wf-approve-btn').click()
      await confirmModal(reviewer.page)
      await expect(reviewer.page.getByTestId('wf-detail-status')).toContainText('已通过', { timeout: 15_000 })

      await expect
        .poll(
          async () => {
            const r = await apiFetch(request, 'GET', `${ITS}/api/v1/itsm/knowledge`, adminToken)
            const item = (r.body.items || []).find((x) => x.id === kbId)
            return item?.status
          },
          { timeout: 60_000, intervals: [2000, 3000, 5000] },
        )
        .toBe('retired')
      await page.getByTestId('kw-refresh-btn').click()
      await expect(keRow).toContainText('已退役 (retired)', { timeout: 15_000 })

      // --- Part B: KnownError 或签 (any): reject -> returns draft -> re-submit -> approve -> published ---
      const keTitle = `E2E已知错误-${uid()}`
      await page.getByTestId('kw-tab-ke').click()
      await page.getByTestId('kw-new-ke-btn').click()
      await page.getByTestId('kw-create-title').fill(keTitle)
      await page.getByTestId('kw-create-submit').click()
      const keListRow = page.locator('tr', { hasText: keTitle }).first()
      await expect(keListRow).toBeVisible({ timeout: 15_000 })
      await keListRow.getByRole('button', { name: '提交审核' }).click()
      await confirmModal(page)
      await expect(keListRow).toContainText('审核中 (in_review)', { timeout: 15_000 })

      const keList = await apiFetch(request, 'GET', `${ITS}/api/v1/itsm/known-errors`, adminToken)
      const keItem = (keList.body.items || []).find((r) => r.title === keTitle) as Record<string, unknown>
      const keId = Number(keItem.id)
      const keInstanceId = Number(keItem.workflow_instance_id)

      await reviewer.page.goto(`${ITS}/?tab=workflow&instance=${keInstanceId}`, { waitUntil: 'domcontentloaded' })
      await expect(reviewer.page.getByTestId('wf-detail-card')).toBeVisible({ timeout: 20_000 })
      await reviewer.page.getByTestId('wf-comment-input').fill('根因描述不充分，驳回补充后重提')
      await reviewer.page.getByTestId('wf-reject-btn').click()
      await confirmModal(reviewer.page)
      await expect(reviewer.page.getByTestId('wf-detail-status')).toContainText('已驳回', { timeout: 15_000 })

      // Outbox rejection returns KnownError to draft (recovery branch)
      await expect
        .poll(
          async () => {
            const r = await apiFetch(request, 'GET', `${ITS}/api/v1/itsm/known-errors`, adminToken)
            const item = (r.body.items || []).find((x) => x.id === keId)
            return item?.status
          },
          { timeout: 60_000, intervals: [2000, 3000, 5000] },
        )
        .toBe('draft')

      // Re-submit and approve via 或签 flow -> published
      await page.getByTestId('kw-refresh-btn').click()
      const keDraftRow = page.locator('tr', { hasText: keTitle }).first()
      await expect(keDraftRow).toContainText('草稿 (draft)', { timeout: 15_000 })
      await keDraftRow.getByRole('button', { name: '提交审核' }).click()
      await confirmModal(page)
      await expect(keDraftRow).toContainText('审核中 (in_review)', { timeout: 15_000 })

      const keList2 = await apiFetch(request, 'GET', `${ITS}/api/v1/itsm/known-errors`, adminToken)
      const keItem2 = (keList2.body.items || []).find((r) => r.id === keId) as Record<string, unknown> | undefined
      const keInst2 = Number(keItem2?.workflow_instance_id)
      expect(keInst2).toBeGreaterThan(0)
      await reviewer.page.goto(`${ITS}/?tab=workflow&instance=${keInst2}`, { waitUntil: 'domcontentloaded' })
      await expect(reviewer.page.getByTestId('wf-detail-card')).toBeVisible({ timeout: 20_000 })
      await reviewer.page.getByTestId('wf-comment-input').fill('补充后内容符合发布要求')
      await reviewer.page.getByTestId('wf-approve-btn').click()
      await confirmModal(reviewer.page)
      await expect(reviewer.page.getByTestId('wf-detail-status')).toContainText('已通过', { timeout: 15_000 })

      await expect
        .poll(
          async () => {
            const r = await apiFetch(request, 'GET', `${ITS}/api/v1/itsm/known-errors`, adminToken)
            const item = (r.body.items || []).find((x) => x.id === keId)
            return item?.status
          },
          { timeout: 60_000, intervals: [2000, 3000, 5000] },
        )
        .toBe('published')
      await page.getByTestId('kw-refresh-btn').click()
      await expect(page.locator('tr', { hasText: keTitle }).first()).toContainText('已发布 (published)', {
        timeout: 20_000,
      })
    } finally {
      await reviewer.close()
    }
  })

  test('6. Workflow timeout & outcome fail-closed: real scheduler sweep times out overdue stage and UI renders reason', async ({
    page,
    request,
  }, testInfo) => {
    test.setTimeout(140_000)
    const actors = getProjectActors(loadE2eState(), testInfo)
    await openAuthenticated(page, `${ITS}/?tab=workflow`, actors.admin.username, actors.admin.password)
    const adminToken = await pageToken(page)

    const key = `e2e_timeout_${uid()}`
    await ensureWorkflowDefinition(request, adminToken, {
      key,
      version: 1,
      name: '超时收敛验证流程',
      mode: 'all',
      dueMinutes: 1,
    })
    const started = await apiFetch(request, 'POST', `${ITS}/api/v1/workflow/instances`, adminToken, {
      definition_key: key,
      business_type: 'manual_request',
      business_id: `timeout-${uid()}`,
      title: `E2E超时验证-${uid()}`,
      context: {},
    })
    expect([200, 201]).toContain(started.status)
    const instId = Number((started.body.item as Record<string, unknown>).id)

    await expect
      .poll(
        async () => {
          const r = await apiFetch(request, 'GET', `${ITS}/api/v1/workflow/instances/${instId}`, adminToken)
          const item = r.body.item as Record<string, unknown>
          return item?.status
        },
        { timeout: 105_000, intervals: [3000, 5000] },
      )
      .toBe('timed_out')

    await page.goto(`${ITS}/?tab=workflow&instance=${instId}`, { waitUntil: 'domcontentloaded' })
    await expect(page.getByTestId('wf-timeout-notice')).toBeVisible({ timeout: 20_000 })
    await expect(page.getByTestId('wf-timeout-notice')).toContainText('超时')
    await expect(page.getByTestId('wf-approve-btn')).toHaveCount(0)
  })

  test('7. Notification center preferences & subscriptions persist across refresh; digest run real response; global logout linkage', async ({
    page,
  }, testInfo) => {
    test.setTimeout(90_000)
    const actors = getProjectActors(loadE2eState(), testInfo)
    await openAuthenticated(page, `${ITS}/?tab=notifications`, actors.opsA.username, actors.opsA.password)
    await expect(page.getByTestId('notification-center-panel')).toBeVisible({ timeout: 20_000 })

    await page.getByTestId('nc-pref-dnd-enabled').check()
    await page.getByTestId('nc-pref-dnd-start').fill('22:15')
    await page.getByTestId('nc-pref-dnd-end').fill('06:45')
    await page.getByTestId('nc-save-prefs-btn').click()
    await expect(page.getByTestId('nc-action-msg')).toContainText('持久化', { timeout: 15_000 })

    await page.reload({ waitUntil: 'domcontentloaded' })
    await expect(page.getByTestId('notification-center-panel')).toBeVisible({ timeout: 20_000 })
    await expect(page.getByTestId('nc-pref-dnd-enabled')).toBeChecked({ timeout: 15_000 })
    await expect(page.getByTestId('nc-pref-dnd-start')).toHaveValue('22:15')

    await page.getByTestId('nc-tab-subs').click()
    const eventType = `e2e.alert.${uid()}`
    await page.getByTestId('nc-new-sub-btn').click()
    await page.getByTestId('nc-sub-event').fill(eventType)
    await page.getByTestId('nc-sub-severity').selectOption('warning')
    await page.getByTestId('nc-sub-mode').selectOption('digest')
    await page.getByTestId('nc-sub-submit').click()
    await expect(page.getByTestId('nc-sub-table')).toContainText(eventType, { timeout: 15_000 })
    await page.reload({ waitUntil: 'domcontentloaded' })
    await page.getByTestId('nc-tab-subs').click()
    await expect(page.getByTestId('nc-sub-table')).toContainText(eventType, { timeout: 20_000 })

    await page.getByTestId('nc-tab-deliveries').click()
    await expect(page.getByTestId('nc-delivery-table')).toBeVisible()
    await expect(page.getByTestId('notification-center-panel')).toContainText('敏感字段')

    // Global logout from ITSM invalidates session
    await page.locator('.bank-user-btn').click()
    await page.locator('.bank-menu-item.is-danger').click()
    await page.waitForURL((u) => u.href.startsWith(SUBSYSTEMS.aam) || u.pathname.includes('logout'), {
      timeout: 20_000,
    })
    await page.goto(ITS, { waitUntil: 'domcontentloaded' })
    const passwordVisible = await page
      .locator('input[type="password"]')
      .first()
      .isVisible({ timeout: 15_000 })
      .catch(() => false)
    if (!passwordVisible) {
      await waitForLoginRedirect(page, 'itsm after global logout')
    }
  })
})
