import crypto from 'node:crypto'
import fs from 'node:fs'
import { chromium, request as playwrightRequest, type APIRequestContext, type Browser } from '@playwright/test'
import {
  CHROMIUM_LOOPBACK_ARGS,
  STATE_FILE_PATH,
  SUBSYSTEMS,
  generateTotp,
  loginViaAam,
  resolveSharedAdminCredentials,
  toDirectApiUrl,
  type E2eAccount,
  type E2eMfaAccount,
  type E2eState,
  type ProjectActors,
} from './fixtures'

function randomPassword(): string {
  return `E2e!${crypto.randomBytes(9).toString('base64url')}9aZ`
}

async function apiJson<T>(
  ctx: APIRequestContext,
  method: 'GET' | 'POST' | 'PUT' | 'DELETE',
  url: string,
  options?: { token?: string; data?: unknown; allowedStatuses?: number[] },
): Promise<{ status: number; body: T }> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (options?.token) headers.Authorization = `Bearer ${options.token}`
  const targetUrl = toDirectApiUrl(url)
  const res = await ctx.fetch(targetUrl, {
    method,
    headers,
    data: options?.data,
  })
  const allowed = options?.allowedStatuses ?? [200, 201]
  const text = await res.text()
  if (!allowed.includes(res.status())) {
    throw new Error(`${method} ${url} failed with HTTP ${res.status()}: ${text.slice(0, 400)}`)
  }
  const body = (text ? JSON.parse(text) : {}) as T
  return { status: res.status(), body }
}

async function loginAamToken(ctx: APIRequestContext, username: string, password: string): Promise<string> {
  const { body } = await apiJson<{ access_token: string }>(ctx, 'POST', `${SUBSYSTEMS.aam}/api/v1/auth/login`, {
    data: { username, password },
  })
  return body.access_token
}

async function createDisposableUser(
  ctx: APIRequestContext,
  adminToken: string,
  spec: { username: string; fullName: string; email: string; role: string },
): Promise<E2eAccount> {
  const password = randomPassword()
  await apiJson(ctx, 'POST', `${SUBSYSTEMS.aam}/api/v1/users`, {
    token: adminToken,
    data: {
      username: spec.username,
      password,
      full_name: spec.fullName,
      email: spec.email,
      role: spec.role,
    },
  })
  return {
    username: spec.username,
    password,
    email: spec.email,
    role: spec.role,
    subsystemUsername: spec.username,
  }
}

async function provisionOidcAndReadToken(
  browser: Browser,
  subsystemUrl: string,
  account: E2eAccount,
): Promise<{ subsystemUsername: string; accessToken: string }> {
  const context = await browser.newContext({ ignoreHTTPSErrors: true })
  try {
    const page = await context.newPage()
    await page.goto(subsystemUrl, { waitUntil: 'domcontentloaded' })
    const pwInput = page.locator('input[type="password"]').first()
    await pwInput.waitFor({ state: 'visible', timeout: 20_000 })
    await loginViaAam(page, account.username, account.password)
    await page.getByTestId('subsystem-switcher-btn').waitFor({ state: 'visible', timeout: 20_000 })

    const payload = await page.evaluate(async () => {
      const resp = await fetch('/api/v1/auth/refresh', { method: 'POST', credentials: 'include' })
      if (!resp.ok) {
        throw new Error(`Refresh after OIDC login failed with HTTP ${resp.status}`)
      }
      return (await resp.json()) as {
        access_token: string
        user: { username: string; role: string }
      }
    })
    return {
      subsystemUsername: payload.user.username,
      accessToken: payload.access_token,
    }
  } finally {
    await context.close()
  }
}

async function promoteOidcAuditor(
  ctx: APIRequestContext,
  adminToken: string,
  auditorEmail: string,
  subsystemUsername: string,
): Promise<void> {
  const { body } = await apiJson<Array<{ id: number; username: string; email: string; role: string }>>(
    ctx,
    'GET',
    `${SUBSYSTEMS.aam}/api/v1/users?limit=1000`,
    { token: adminToken },
  )
  const target = body.find(
    (u) => u.username === subsystemUsername || (u.email === auditorEmail && u.role !== 'auditor'),
  )
  if (!target) {
    throw new Error(`Could not find OIDC-provisioned auditor row for ${subsystemUsername} (${auditorEmail})`)
  }
  if (target.role !== 'auditor') {
    await apiJson(ctx, 'PUT', `${SUBSYSTEMS.aam}/api/v1/users/${target.id}`, {
      token: adminToken,
      data: { role: 'auditor' },
    })
  }
}

async function enrollAndConfirmMfa(ctx: APIRequestContext, account: E2eAccount): Promise<E2eMfaAccount> {
  const token = await loginAamToken(ctx, account.username, account.password)
  const { body: enroll } = await apiJson<{ secret: string }>(ctx, 'POST', `${SUBSYSTEMS.aam}/api/v1/aam/mfa/enroll`, {
    token,
    data: {},
  })
  const code = generateTotp(enroll.secret, -1)
  await apiJson(ctx, 'POST', `${SUBSYSTEMS.aam}/api/v1/aam/mfa/verify`, {
    token,
    data: { code },
  })
  return { ...account, totpSecret: enroll.secret }
}

async function seedPersonalGrant(
  ctx: APIRequestContext,
  adminToken: string,
  actor: E2eAccount,
  appId: number,
  tag: string,
): Promise<void> {
  const actorToken = await loginAamToken(ctx, actor.username, actor.password)
  const { body: created } = await apiJson<{ id: number }>(
    ctx,
    'POST',
    `${SUBSYSTEMS.aam}/api/v1/permissions/requests`,
    {
      token: actorToken,
      data: {
        app_id: appId,
        role: 'viewer',
        envs: ['dev'],
        duration_days: 30,
        reason: `E2E deterministic personal grant seed (${tag})`,
      },
    },
  )
  await apiJson(ctx, 'POST', `${SUBSYSTEMS.aam}/api/v1/permissions/requests/${created.id}/review`, {
    token: adminToken,
    data: { action: 'approve', comment: `E2E setup approved (${tag})`, duration_days: 30 },
  })
}

async function createProjectActors(
  ctx: APIRequestContext,
  adminToken: string,
  runId: string,
  project: 'desktop' | 'mobile',
): Promise<ProjectActors> {
  const prefix = `e2e_${project[0]}_${runId}`
  const mk = (suffix: string, role: string, fullName: string) =>
    createDisposableUser(ctx, adminToken, {
      username: `${prefix}_${suffix}`,
      fullName: `${fullName}-${project}`,
      email: `${prefix}_${suffix}@bank.local`,
      role,
    })

  const admin = await mk('adm', 'admin', 'E2E管理员')
  const viewer = await mk('vw', 'viewer', 'E2E观察员')
  const auditor = await mk('aud', 'auditor', 'E2E审计员')
  const opsA = await mk('opa', 'operator', 'E2E交班操作员A')
  const opsB = await mk('opb', 'operator', 'E2E接班操作员B')
  const opsC = await mk('opc', 'operator', 'E2E第三人操作员C')
  const epochUser = await mk('ep', 'operator', 'E2E会话失效用户')
  const sessVictim = await mk('sv', 'viewer', 'E2E会话隔离用户')
  const mfaBase = await mk('mfa', 'operator', 'E2E多因素用户')
  const mfaUser = await enrollAndConfirmMfa(ctx, mfaBase)

  return { admin, viewer, auditor, opsA, opsB, opsC, epochUser, sessVictim, mfaUser }
}

export default async function globalSetup(): Promise<void> {
  const runId = `${Date.now().toString(36).slice(-5)}${crypto.randomBytes(2).toString('hex')}`
  const sharedAdmin = resolveSharedAdminCredentials()
  const apiCtx = await playwrightRequest.newContext({ ignoreHTTPSErrors: true })

  try {
    const adminToken = await loginAamToken(apiCtx, sharedAdmin.username, sharedAdmin.password)

    // 1. Create isolated disposable user pools for desktop and mobile (never mutate shared admin).
    const desktop = await createProjectActors(apiCtx, adminToken, runId, 'desktop')
    const mobile = await createProjectActors(apiCtx, adminToken, runId, 'mobile')

    // 2. Register a disposable confidential OIDC test client for A-58 token/userinfo/introspect sequence.
    const oidcTestClient = {
      clientId: `e2e-oidc-check-${runId}`,
      clientSecret: `e2e_sec_${crypto.randomBytes(18).toString('base64url')}`,
      redirectUri: 'http://127.0.0.1:18199/e2e-oidc-cb',
    }
    await apiJson(apiCtx, 'POST', `${SUBSYSTEMS.aam}/api/v1/aam/clients`, {
      token: adminToken,
      data: {
        client_id: oidcTestClient.clientId,
        client_name: `E2E OIDC 校验客户端 ${runId}`,
        app_code: 'E2E-OIDC',
        client_secret: oidcTestClient.clientSecret,
        redirect_uris: [oidcTestClient.redirectUri],
        scopes: 'openid profile email',
        require_pkce: true,
        token_ttl_minutes: 30,
        owner: 'E2E 自动化验证',
      },
    })

    // 3. Provision OIDC bindings on business subsystems and promote auditor OIDC bindings to 'auditor'.
    const browser = await chromium.launch({ headless: true, args: CHROMIUM_LOOPBACK_ARGS })
    let infraAdminToken = ''
    let obsAdminToken = ''
    let itsmOpsAToken = ''
    try {
      const desktopAdminOidc = await provisionOidcAndReadToken(browser, SUBSYSTEMS.releaseAudit, desktop.admin)
      desktop.admin.subsystemUsername = desktopAdminOidc.subsystemUsername

      const mobileAdminOidc = await provisionOidcAndReadToken(browser, SUBSYSTEMS.releaseAudit, mobile.admin)
      mobile.admin.subsystemUsername = mobileAdminOidc.subsystemUsername

      const desktopAudOidc = await provisionOidcAndReadToken(browser, SUBSYSTEMS.releaseAudit, desktop.auditor)
      desktop.auditor.subsystemUsername = desktopAudOidc.subsystemUsername
      await promoteOidcAuditor(apiCtx, adminToken, desktop.auditor.email, desktopAudOidc.subsystemUsername)

      const mobileAudOidc = await provisionOidcAndReadToken(browser, SUBSYSTEMS.releaseAudit, mobile.auditor)
      mobile.auditor.subsystemUsername = mobileAudOidc.subsystemUsername
      await promoteOidcAuditor(apiCtx, adminToken, mobile.auditor.email, mobileAudOidc.subsystemUsername)

      // ITSM authoritative writes moved to the itsm host in Stage A; seed the
      // CAB ChangeRequest through its own subsystem SSO binding.
      itsmOpsAToken = (await provisionOidcAndReadToken(browser, SUBSYSTEMS.itsm, desktop.opsA)).accessToken

      const desktopOpsBOidc = await provisionOidcAndReadToken(browser, SUBSYSTEMS.obsCollab, desktop.opsB)
      desktop.opsB.subsystemUsername = desktopOpsBOidc.subsystemUsername

      const mobileOpsBOidc = await provisionOidcAndReadToken(browser, SUBSYSTEMS.obsCollab, mobile.opsB)
      mobile.opsB.subsystemUsername = mobileOpsBOidc.subsystemUsername

      const infraSession = await provisionOidcAndReadToken(browser, SUBSYSTEMS.infraOps, desktop.admin)
      infraAdminToken = infraSession.accessToken
      const obsSession = await provisionOidcAndReadToken(browser, SUBSYSTEMS.obsCollab, desktop.admin)
      obsAdminToken = obsSession.accessToken
    } finally {
      await browser.close()
    }

    // 4. Ensure at least one application exists and seed personal grants for desktop & mobile admins.
    const { body: allApps } = await apiJson<Array<{ id: number; code: string }>>(
      apiCtx,
      'GET',
      `${SUBSYSTEMS.aam}/api/v1/apps?scope=all`,
      { token: adminToken },
    )
    let appId = allApps[0]?.id
    let appCode = allApps[0]?.code
    if (!appId) {
      const { body: createdApp } = await apiJson<{ id: number; code: string }>(
        apiCtx,
        'POST',
        `${SUBSYSTEMS.aam}/api/v1/apps`,
        {
          token: adminToken,
          data: {
            code: `E2E-CORE-${runId}`.toUpperCase(),
            name: 'E2E 核心账务演示应用',
            department: '金融科技部',
            tier: 'tier1',
            description: 'E2E 自动化测试应用',
          },
        },
      )
      appId = createdApp.id
      appCode = createdApp.code
    }
    await seedPersonalGrant(apiCtx, adminToken, desktop.admin, appId, 'desktop')
    await seedPersonalGrant(apiCtx, adminToken, mobile.admin, appId, 'mobile')

    // Also create a pending permission request (via operator opsA) so every admin user's inbox has guaranteed unread entries.
    const opsAToken = await loginAamToken(apiCtx, desktop.opsA.username, desktop.opsA.password)
    await apiJson(apiCtx, 'POST', `${SUBSYSTEMS.aam}/api/v1/permissions/requests`, {
      token: opsAToken,
      data: {
        app_id: appId,
        role: 'viewer',
        envs: ['dev'],
        duration_days: 7,
        reason: `E2E pending inbox verification item (${runId})`,
      },
    })

    // 5. Ensure at least 2 online simulated SSH hosts exist in CMDB for scenarios 12 & 15.
    const { body: assetEnvelope } = await apiJson<{ items?: unknown[] } | unknown[]>(
      apiCtx,
      'GET',
      `${SUBSYSTEMS.infraOps}/api/v1/cmdb/assets`,
      { token: infraAdminToken },
    )
    const assetCount = Array.isArray(assetEnvelope) ? assetEnvelope.length : (assetEnvelope.items?.length ?? 0)
    for (let idx = assetCount; idx < 2; idx += 1) {
      await apiJson(apiCtx, 'POST', `${SUBSYSTEMS.infraOps}/api/v1/cmdb/assets`, {
        token: infraAdminToken,
        data: {
          hostname: `e2e-ssh-node-${idx + 1}-${runId}`,
          ip: `10.99.0.${10 + idx}`,
          port: 22,
          ssh_user: 'ops',
          auth_type: 'simulated',
          group_name: '核心生产集群',
          region: '上海张江',
          os_info: 'Kylin V10',
          cpu_cores: 8,
          memory_gb: 32,
          disk_gb: 200,
        },
      })
    }

    // 6. Seed a pending CAB ChangeRequest authored by opsA with desktop & mobile admins as CAB approvers.
    const startDt = new Date(Date.now() + 60 * 24 * 60 * 60 * 1000)
    const endDt = new Date(startDt.getTime() + 2 * 60 * 60 * 1000)
    const { body: createdCr } = await apiJson<{ item: { id: number; change_no: string } }>(
      apiCtx,
      'POST',
      `${SUBSYSTEMS.itsm}/api/v1/itsm/changes`,
      {
        token: itsmOpsAToken,
        data: {
          title: `E2E 核心批处理参数变更 ${runId}`,
          description: '自动化验证双人复核与收件箱流转',
          change_type: 'major',
          application_id: appId,
          application: appCode,
          system_tier: 'A',
          impact_scope: '夜间批处理窗口短暂重启，联机零中断',
          rollback_plan: '回切上一版本不可变镜像并恢复参数基线',
          planned_start: startDt.toISOString(),
          planned_end: endDt.toISOString(),
          cab_approvers: [desktop.admin.subsystemUsername, mobile.admin.subsystemUsername],
        },
      },
    )
    await apiJson(apiCtx, 'POST', `${SUBSYSTEMS.itsm}/api/v1/itsm/changes/${createdCr.item.id}/submit`, {
      token: itsmOpsAToken,
      data: {},
    })

    // 7. Seed an Observability Wiki doc containing a Mermaid diagram for A-64 ECharts+Mermaid+CSP verification.
    const wikiTitle = `E2E 架构拓扑与 Mermaid 验证手册 ${runId}`
    await apiJson(apiCtx, 'POST', `${SUBSYSTEMS.obsCollab}/api/v1/obs/wiki`, {
      token: obsAdminToken,
      data: {
        title: wikiTitle,
        category: 'runbook',
        tags: ['e2e', 'mermaid'],
        summary: '验证 ECharts 6.1.0 与离线 Mermaid SVG 在严格 CSP 下无冲突共存',
        content_md: [
          '# 联机核心链路拓扑',
          '',
          '```mermaid',
          'flowchart LR',
          '  A[AAM 身份认证] --> B[可观测协同中心]',
          '  B --> C[审计合规中心]',
          '```',
        ].join('\n'),
      },
    })

    const state: E2eState = {
      runId,
      sharedAdmin,
      oidcTestClient,
      seeded: {
        appId,
        appCode,
        changeId: createdCr.item.id,
        changeNo: createdCr.item.change_no,
        wikiTitle,
      },
      projects: { desktop, mobile },
    }
    fs.writeFileSync(STATE_FILE_PATH, JSON.stringify(state, null, 2), 'utf-8')
  } finally {
    await apiCtx.dispose()
  }
}
