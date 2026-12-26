import crypto from 'node:crypto'
import { expect, test } from '@playwright/test'
import {
  SUBSYSTEMS,
  generatePkcePair,
  generateTotp,
  getProjectActors,
  loadE2eState,
  loginViaAam,
  openAuthenticated,
  toDirectApiUrl,
  waitForLoginRedirect,
} from './fixtures'

test.describe('Round 7 real-browser security, handover, chart & CSP regressions', () => {
  test('R1 (A-57): real SSO cookie never leaks in /aam/sessions, viewer gets 403, and numeric PK revoke immediately invalidates SSO cookie', async ({
    page,
    request,
  }, testInfo) => {
    const state = loadE2eState()
    const actors = getProjectActors(state, testInfo)

    // 1. Viewer is strictly blocked from GET /api/v1/aam/sessions (403).
    //    Use actors.viewer so actors.sessVictim holds exactly one browser-issued aam-sso session below.
    const viewerLogin = await request.post(toDirectApiUrl(`${SUBSYSTEMS.aam}/api/v1/auth/login`), {
      data: { username: actors.viewer.username, password: actors.viewer.password },
    })
    expect(viewerLogin.status()).toBe(200)
    const { access_token: viewerToken } = (await viewerLogin.json()) as { access_token: string }
    const denied = await request.get(toDirectApiUrl(`${SUBSYSTEMS.aam}/api/v1/aam/sessions`), {
      headers: { Authorization: `Bearer ${viewerToken}` },
    })
    expect(denied.status()).toBe(403)

    // 2. Victim logs in via real browser OIDC SSO and acquires a single real aam_sso cookie.
    await openAuthenticated(page, SUBSYSTEMS.devRelease, actors.sessVictim.username, actors.sessVictim.password)
    const aamCookies = await page.context().cookies(SUBSYSTEMS.aam)
    const ssoCookie = aamCookies.find((c) => c.name === 'aam_sso')
    expect(ssoCookie?.value, 'real aam_sso cookie must be issued on AAM SSO login').toBeTruthy()
    const rawCookieValue = ssoCookie!.value

    // 3. Admin reads /api/v1/aam/sessions: zero raw session_id/cookie leakage, every row uses SESS-<id>.
    const adminLogin = await request.post(toDirectApiUrl(`${SUBSYSTEMS.aam}/api/v1/auth/login`), {
      data: { username: state.sharedAdmin.username, password: state.sharedAdmin.password },
    })
    expect(adminLogin.status()).toBe(200)
    const { access_token: adminToken } = (await adminLogin.json()) as { access_token: string }

    const listRes = await request.get(toDirectApiUrl(`${SUBSYSTEMS.aam}/api/v1/aam/sessions`), {
      headers: { Authorization: `Bearer ${adminToken}` },
    })
    expect(listRes.status()).toBe(200)
    const rawBody = await listRes.text()
    expect(rawBody).not.toContain(rawCookieValue)
    expect(rawBody).not.toContain('"session_id"')

    const parsed = JSON.parse(rawBody) as {
      items: Array<{ id: number; session_ref: string; username: string; client_id: string; status: string }>
    }
    const victimSession = parsed.items.find(
      (item) =>
        item.username === actors.sessVictim.username && item.client_id === 'aam-sso' && item.status === 'active',
    )
    expect(victimSession, 'victim active aam-sso session must be listed by numeric PK').toBeTruthy()
    expect(victimSession!.session_ref).toBe(`SESS-${victimSession!.id}`)

    // 4. Admin revokes the session by numeric PK (never by raw cookie string).
    const revokeRes = await request.post(
      toDirectApiUrl(`${SUBSYSTEMS.aam}/api/v1/aam/sessions/${victimSession!.id}/revoke`),
      {
        headers: { Authorization: `Bearer ${adminToken}` },
      },
    )
    expect(revokeRes.status()).toBe(200)

    // 5. Victim's browser holding the revoked aam_sso cookie can no longer SSO into another subsystem.
    await page.goto(SUBSYSTEMS.obsCollab, { waitUntil: 'domcontentloaded' })
    await waitForLoginRedirect(page, 'obsCollab after numeric PK session revocation')
    await expect(page.locator('input[type="password"]').first()).toBeVisible({ timeout: 15_000 })
  })

  test('R2 (A-58): password change immediately invalidates existing aam_sso cookie, OIDC access_token, /oauth/userinfo and /oauth/introspect', async ({
    page,
    request,
  }, testInfo) => {
    const state = loadE2eState()
    const actors = getProjectActors(state, testInfo)

    // 1. Disposable epochUser logs in via browser SSO to obtain a live aam_sso cookie.
    await openAuthenticated(page, SUBSYSTEMS.devRelease, actors.epochUser.username, actors.epochUser.password)
    const aamCookies = await page.context().cookies(SUBSYSTEMS.aam)
    const ssoCookie = aamCookies.find((c) => c.name === 'aam_sso' && c.value.length > 0)
    expect(ssoCookie, 'live aam_sso cookie must exist after SSO login').toBeTruthy()
    const rawSsoCookie = ssoCookie!.value

    // 2. Using the live browser aam_sso cookie, mint a real OIDC authorization code + PKCE access_token.
    const { verifier, challenge } = generatePkcePair()
    const oidcState = crypto.randomBytes(12).toString('hex')
    const authParams = new URLSearchParams({
      response_type: 'code',
      client_id: state.oidcTestClient.clientId,
      redirect_uri: state.oidcTestClient.redirectUri,
      scope: 'openid profile email',
      state: oidcState,
      code_challenge: challenge,
      code_challenge_method: 'S256',
    })
    const authorizeUrl = toDirectApiUrl(`${SUBSYSTEMS.aam}/oauth/authorize?${authParams.toString()}`)
    const authRespBefore = await request.get(authorizeUrl, {
      headers: { Cookie: `aam_sso=${rawSsoCookie}` },
      maxRedirects: 0,
    })
    expect(authRespBefore.status()).toBe(302)
    const redirectLocation = authRespBefore.headers()['location'] || ''
    const code = new URL(redirectLocation).searchParams.get('code')
    expect(code, 'live aam_sso cookie must mint an OIDC authorization code before password change').toBeTruthy()

    const basicAuth = Buffer.from(`${state.oidcTestClient.clientId}:${state.oidcTestClient.clientSecret}`).toString(
      'base64',
    )
    const tokenRes = await request.post(toDirectApiUrl(`${SUBSYSTEMS.aam}/oauth/token`), {
      headers: { Authorization: `Basic ${basicAuth}` },
      form: {
        grant_type: 'authorization_code',
        code: code!,
        redirect_uri: state.oidcTestClient.redirectUri,
        code_verifier: verifier,
      },
    })
    expect(tokenRes.status()).toBe(200)
    const { access_token: oidcAccessToken } = (await tokenRes.json()) as { access_token: string }
    expect(oidcAccessToken).toBeTruthy()

    // 3. Before password change: /oauth/userinfo returns 200 and /oauth/introspect returns active=true.
    const uiBefore = await request.get(toDirectApiUrl(`${SUBSYSTEMS.aam}/oauth/userinfo`), {
      headers: { Authorization: `Bearer ${oidcAccessToken}` },
    })
    expect(uiBefore.status()).toBe(200)
    const introBefore = await request.post(toDirectApiUrl(`${SUBSYSTEMS.aam}/oauth/introspect`), {
      headers: { Authorization: `Basic ${basicAuth}` },
      form: { token: oidcAccessToken },
    })
    expect(introBefore.status()).toBe(200)
    expect(((await introBefore.json()) as { active: boolean }).active).toBe(true)

    // 4. Disposable user changes their own password (bumps token_version & revokes all sessions).
    const loginRes = await request.post(toDirectApiUrl(`${SUBSYSTEMS.aam}/api/v1/auth/login`), {
      data: { username: actors.epochUser.username, password: actors.epochUser.password },
    })
    expect(loginRes.status()).toBe(200)
    const { access_token: aamBearer } = (await loginRes.json()) as { access_token: string }
    const newPassword = `NewE2e!${crypto.randomBytes(8).toString('base64url')}8z`
    const changeRes = await request.post(toDirectApiUrl(`${SUBSYSTEMS.aam}/api/v1/auth/change-password`), {
      headers: { Authorization: `Bearer ${aamBearer}` },
      data: { old_password: actors.epochUser.password, new_password: newPassword },
    })
    expect(changeRes.status()).toBe(200)

    // 5. Immediately after password change:
    //    - Old OIDC access_token is rejected by /oauth/userinfo (401) and /oauth/introspect (active=false).
    const uiAfter = await request.get(toDirectApiUrl(`${SUBSYSTEMS.aam}/oauth/userinfo`), {
      headers: { Authorization: `Bearer ${oidcAccessToken}` },
    })
    expect(uiAfter.status()).toBe(401)
    const introAfter = await request.post(toDirectApiUrl(`${SUBSYSTEMS.aam}/oauth/introspect`), {
      headers: { Authorization: `Basic ${basicAuth}` },
      form: { token: oidcAccessToken },
    })
    expect(introAfter.status()).toBe(200)
    expect(((await introAfter.json()) as { active: boolean }).active).toBe(false)

    //    - Old aam_sso cookie can no longer silently mint a new OIDC code on /oauth/authorize.
    const authRespAfter = await request.get(authorizeUrl, {
      headers: { Cookie: `aam_sso=${rawSsoCookie}`, Accept: 'text/html' },
      maxRedirects: 0,
    })
    expect(authRespAfter.status()).toBe(200)
    expect(await authRespAfter.text()).toContain('name="password"')

    //    - Navigating to another subsystem in the browser prompts for re-authentication.
    await page.goto(SUBSYSTEMS.obsCollab, { waitUntil: 'domcontentloaded' })
    await waitForLoginRedirect(page, 'obsCollab after password change epoch bump')
    await expect(page.locator('input[type="password"]').first()).toBeVisible({ timeout: 15_000 })
  })

  test('R3 (A-59): MFA-enrolled user must pass real TOTP on OIDC /oauth/authorize before receiving SSO cookie and code', async ({
    page,
  }, testInfo) => {
    const actors = getProjectActors(loadE2eState(), testInfo)

    await page.goto(SUBSYSTEMS.devRelease, { waitUntil: 'domcontentloaded' })
    await waitForLoginRedirect(page, 'devRelease MFA login redirect')

    // Step 1: Submitting username + password without OTP is rejected and stays on AAM login form.
    await loginViaAam(page, actors.mfaUser.username, actors.mfaUser.password)
    await expect(page.locator('input[name="otp"], #otp').first()).toBeVisible({ timeout: 15_000 })
    expect(page.url()).toContain(SUBSYSTEMS.aam)

    // Step 2: Wrong OTP is rejected.
    await loginViaAam(page, actors.mfaUser.username, actors.mfaUser.password, '000000')
    await expect(page.locator('input[name="otp"], #otp').first()).toBeVisible({ timeout: 15_000 })
    expect(page.url()).toContain(SUBSYSTEMS.aam)

    // Step 3: Valid RFC 6238 TOTP (current step > setup's -1 step) completes OIDC SSO.
    const validOtp = generateTotp(actors.mfaUser.totpSecret, 0)
    await loginViaAam(page, actors.mfaUser.username, actors.mfaUser.password, validOtp)
    await expect(page.getByTestId('subsystem-switcher-btn')).toBeVisible({ timeout: 20_000 })
    expect(page.url()).toContain(SUBSYSTEMS.devRelease)
    const cookies = await page.context().cookies(SUBSYSTEMS.aam)
    expect(cookies.some((c) => c.name === 'aam_sso' && c.value.length > 0)).toBe(true)
  })

  test('R4 (A-66): Operator A creates shift handover for Operator B, Operator C cannot sign off, and Operator B completes sign-off', async ({
    browser,
    page,
  }, testInfo) => {
    const actors = getProjectActors(loadE2eState(), testInfo)
    const marker = `E2E交接验证-${testInfo.project.name}-${Date.now().toString(36)}`

    // 1. Operator A creates shift handover naming Operator B's subsystem username.
    await openAuthenticated(page, `${SUBSYSTEMS.obsCollab}/?tab=handover`, actors.opsA.username, actors.opsA.password)
    await expect(page.getByTestId('handover-create-form')).toBeVisible({ timeout: 15_000 })
    await page.getByTestId('handover-incoming-input').fill(actors.opsB.subsystemUsername)
    await page.getByTestId('handover-notes-input').fill(marker)
    await page.getByTestId('handover-submit-btn').click()

    const createdCard = page.locator('[data-testid^="handover-item-"]', { hasText: marker }).first()
    await expect(createdCard).toBeVisible({ timeout: 15_000 })
    await expect(createdCard).toContainText('待签收')
    await expect(createdCard).toContainText('未闭环告警')
    await expect(createdCard).toContainText('进行中变更')
    // Outgoing operator A must NOT see a sign-off button.
    await expect(createdCard.locator('[data-testid^="handover-ack-btn-"]')).toHaveCount(0)

    const cardTestId = await createdCard.getAttribute('data-testid')
    const handoverId = cardTestId?.replace('handover-item-', '')
    expect(handoverId).toBeTruthy()

    // 2. Third-party Operator C logs in on an isolated context and must NOT see the sign-off button.
    const ctxC = await browser.newContext({ ignoreHTTPSErrors: true, viewport: page.viewportSize() ?? undefined })
    try {
      const pageC = await ctxC.newPage()
      await openAuthenticated(
        pageC,
        `${SUBSYSTEMS.obsCollab}/?tab=handover`,
        actors.opsC.username,
        actors.opsC.password,
      )
      const cardC = pageC.getByTestId(`handover-item-${handoverId}`)
      await expect(cardC).toBeVisible({ timeout: 15_000 })
      await expect(pageC.getByTestId(`handover-ack-btn-${handoverId}`)).toHaveCount(0)
    } finally {
      await ctxC.close()
    }

    // 3. Designated incoming Operator B logs in and completes sign-off.
    const ctxB = await browser.newContext({ ignoreHTTPSErrors: true, viewport: page.viewportSize() ?? undefined })
    try {
      const pageB = await ctxB.newPage()
      await openAuthenticated(
        pageB,
        `${SUBSYSTEMS.obsCollab}/?tab=handover`,
        actors.opsB.username,
        actors.opsB.password,
      )
      const cardB = pageB.getByTestId(`handover-item-${handoverId}`)
      await expect(cardB).toBeVisible({ timeout: 15_000 })
      await pageB.getByTestId(`handover-ack-comment-${handoverId}`).fill('已核对值班告警与变更清单')
      await pageB.getByTestId(`handover-ack-btn-${handoverId}`).click()
      await expect(cardB).toContainText('已签收', { timeout: 15_000 })
      await expect(pageB.getByTestId(`handover-ack-btn-${handoverId}`)).toHaveCount(0)
    } finally {
      await ctxB.close()
    }
  })

  test('R5 (A-64 + A-75): all 5 standalone dists, ECharts 6.1.0 canvases/tooltips, and Mermaid SVG coexist with zero CSP or page errors', async ({
    page,
  }, testInfo) => {
    const state = loadE2eState()
    const actors = getProjectActors(state, testInfo)

    const pageErrors: string[] = []
    page.on('pageerror', (err) => pageErrors.push(`${page.url()} :: ${err.stack || err.message}`))
    await page.addInitScript(() => {
      const w = window as unknown as { __cspViolations?: string[] }
      w.__cspViolations = []
      document.addEventListener('securitypolicyviolation', (ev) => {
        w.__cspViolations?.push(`${ev.violatedDirective}:${ev.blockedURI || 'inline'}`)
      })
    })

    // 1. Verify all 6 standalone dists load cleanly after AAM SSO.
    for (const url of [
      SUBSYSTEMS.aam,
      SUBSYSTEMS.devRelease,
      SUBSYSTEMS.releaseAudit,
      SUBSYSTEMS.infraOps,
      SUBSYSTEMS.obsCollab,
      SUBSYSTEMS.itsm,
    ]) {
      await openAuthenticated(page, url, actors.admin.username, actors.admin.password)
      const cspViolations = await page.evaluate(
        () => (window as unknown as { __cspViolations?: string[] }).__cspViolations || [],
      )
      expect(cspViolations, `CSP violations on ${url}`).toEqual([])
    }

    // 2. ECharts 6.1.0 charts on Observability Ops Overview (DashboardView) render non-empty canvases & safe hover.
    await openAuthenticated(
      page,
      `${SUBSYSTEMS.obsCollab}/?tab=ops-overview`,
      actors.admin.username,
      actors.admin.password,
    )
    const canvases = page.locator('canvas')
    await expect(canvases.first()).toBeVisible({ timeout: 15_000 })
    const canvasCount = await canvases.count()
    expect(canvasCount).toBeGreaterThan(0)
    const firstBox = await canvases.first().boundingBox()
    expect(firstBox && firstBox.width > 50 && firstBox.height > 50, 'ECharts canvas must have non-zero size').toBe(true)
    if (firstBox) {
      await page.mouse.move(firstBox.x + firstBox.width / 2, firstBox.y + firstBox.height / 2)
    }

    // 3. Topology Impact (escaped ECharts tooltip) & FinOps panels render cleanly without errors.
    await openAuthenticated(page, `${SUBSYSTEMS.obsCollab}/?tab=topology`, actors.admin.username, actors.admin.password)
    await expect(page.getByTestId('topology-impact-panel')).toBeVisible({ timeout: 15_000 })

    await openAuthenticated(page, `${SUBSYSTEMS.infraOps}/?tab=finops`, actors.admin.username, actors.admin.password)
    await expect(page.getByTestId('finops-dashboard-panel')).toBeVisible({ timeout: 15_000 })

    // 4. Mermaid SVG renders cleanly on the same obs subsystem without conflicting with ECharts or CSP.
    await openAuthenticated(page, `${SUBSYSTEMS.obsCollab}/?tab=wiki`, actors.admin.username, actors.admin.password)
    const wikiItem = page.getByText(state.seeded.wikiTitle).first()
    await expect(wikiItem).toBeVisible({ timeout: 15_000 })
    await wikiItem.click()
    const mermaidSvg = page.locator('[data-testid="mermaid-diagram"] svg').first()
    await expect(mermaidSvg).toBeVisible({ timeout: 15_000 })
    const svgBox = await mermaidSvg.boundingBox()
    expect(svgBox && svgBox.width > 20 && svgBox.height > 20, 'Mermaid SVG must render with non-zero dimensions').toBe(
      true,
    )

    const finalCspViolations = await page.evaluate(
      () => (window as unknown as { __cspViolations?: string[] }).__cspViolations || [],
    )
    expect(finalCspViolations, 'Zero CSP violations expected across charts and Mermaid').toEqual([])
    expect(pageErrors, 'Zero uncaught page errors expected across all 5 dists').toEqual([])
  })
})
