// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import * as client from '@/api/client'
import type { Role, User } from '@/api/types'
import { installBusinessSsoGuard } from '@/appBootstrap'
import BankSubsystemShell from '@/components/BankSubsystemShell.vue'
import ComplianceAuditWorkbench from '@/components/compliance/ComplianceAuditWorkbench.vue'
import { useAuthStore } from '@/stores/auth'
import AamPortalView from '@/views/subsystems/AamPortalView.vue'
import { routes as releaseAuditRoutes } from '../apps/release-audit/router'

function makeUser(role: string, username = `user_${role}`): User {
  return {
    id: 10,
    username,
    full_name: `用户 ${role}`,
    role: role as Role,
    email: `${username}@bank.internal`,
    is_active: true,
    last_login_at: null,
  }
}

describe('A-70 canonical backend role/triad_role mapping', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.restoreAllMocks()
    if (typeof window !== 'undefined' && typeof window.localStorage?.clear === 'function') {
      window.localStorage.clear()
    }
  })

  it('maps all 6 backend roles across login and refresh without demoting auditor/sec_admin/sys_admin to viewer', async () => {
    const cases: Array<{
      role: string
      triad: string | null
      isOperator: boolean
      isAdmin: boolean
      isAuditor: boolean
      isSecAdmin: boolean
      canAudit: boolean
      canVerifySecrets: boolean
      canManageSessions: boolean
      label: string
    }> = [
      {
        role: 'viewer',
        triad: 'viewer',
        isOperator: false,
        isAdmin: false,
        isAuditor: false,
        isSecAdmin: false,
        canAudit: false,
        canVerifySecrets: false,
        canManageSessions: false,
        label: '只读观察员',
      },
      {
        role: 'operator',
        triad: 'operator',
        isOperator: true,
        isAdmin: false,
        isAuditor: false,
        isSecAdmin: false,
        canAudit: false,
        canVerifySecrets: false,
        canManageSessions: false,
        label: '运维操作员',
      },
      {
        role: 'auditor',
        triad: 'auditor',
        isOperator: false,
        isAdmin: false,
        isAuditor: true,
        isSecAdmin: false,
        canAudit: true,
        canVerifySecrets: false,
        canManageSessions: false,
        label: '安全审计员',
      },
      {
        role: 'sec_admin',
        triad: 'sec_admin',
        isOperator: false,
        isAdmin: false,
        isAuditor: false,
        isSecAdmin: true,
        canAudit: true,
        canVerifySecrets: true,
        canManageSessions: true,
        label: '安全保密员',
      },
      {
        role: 'sys_admin',
        triad: 'sys_admin',
        isOperator: true,
        isAdmin: true,
        isAuditor: false,
        isSecAdmin: false,
        canAudit: true,
        canVerifySecrets: true,
        canManageSessions: false,
        label: '系统管理员',
      },
      {
        role: 'admin',
        triad: 'sys_admin',
        isOperator: true,
        isAdmin: true,
        isAuditor: false,
        isSecAdmin: false,
        canAudit: true,
        canVerifySecrets: true,
        canManageSessions: true,
        label: '系统管理员',
      },
    ]

    for (const c of cases) {
      setActivePinia(createPinia())
      const auth = useAuthStore()
      const user = makeUser(c.role)
      vi.spyOn(client.api, 'post').mockResolvedValueOnce({
        access_token: 'tok-login',
        token_type: 'bearer',
        user,
      })
      await auth.login(user.username, 'Pass!1234')

      expect(auth.triadRole).toBe(c.triad)
      expect(auth.isOperator).toBe(c.isOperator)
      expect(auth.isAdmin).toBe(c.isAdmin)
      expect(auth.isAuditor).toBe(c.isAuditor)
      expect(auth.isSecAdmin).toBe(c.isSecAdmin)
      expect(auth.canAccessAuditWorkbench).toBe(c.canAudit)
      expect(auth.can('auditor')).toBe(c.canAudit)
      expect(auth.canVerifySecrets).toBe(c.canVerifySecrets)
      expect(auth.canManageActiveSessions).toBe(c.canManageSessions)
      expect(auth.roleLabel).toBe(c.label)

      // Also verify refresh (bootstrap) preserves the exact same capabilities
      vi.spyOn(client, 'refreshSession').mockResolvedValueOnce({
        access_token: 'tok-refresh',
        token_type: 'bearer',
        user,
      })
      await auth.bootstrap()
      expect(auth.triadRole).toBe(c.triad)
      expect(auth.canAccessAuditWorkbench).toBe(c.canAudit)
      expect(auth.isAdmin).toBe(c.isAdmin)
    }
  })

  it('fails closed on unknown backend role instead of pretending to be viewer', () => {
    const auth = useAuthStore()
    auth.user = makeUser('unexpected_role_x')

    expect(auth.triadRole).toBeNull()
    expect(auth.isOperator).toBe(false)
    expect(auth.isAdmin).toBe(false)
    expect(auth.isAuditor).toBe(false)
    expect(auth.isSecAdmin).toBe(false)
    expect(auth.canAccessAuditWorkbench).toBe(false)
    expect(auth.can('viewer')).toBe(false)
    expect(auth.can('operator')).toBe(false)
    expect(auth.can('admin')).toBe(false)
    expect(auth.can('auditor')).toBe(false)
    expect(auth.roleLabel).not.toContain('观察员')
    expect(auth.roleLabel).toContain('未知角色')
  })

  it('authorizes auditor, sec_admin, and sys_admin in ComplianceAuditWorkbench using real UserOut without triad_role', async () => {
    for (const role of ['auditor', 'sec_admin', 'sys_admin']) {
      setActivePinia(createPinia())
      const auth = useAuthStore()
      auth.user = makeUser(role)
      const getSpy = vi.spyOn(client.api, 'get').mockImplementation(async (path: string) => {
        if (path.startsWith('/pam/sessions/active')) return { items: [] }
        if (path.startsWith('/pam/sessions')) return { items: [] }
        if (path.startsWith('/itsm/incidents')) return { items: [] }
        return {}
      })

      const wrapper = mount(ComplianceAuditWorkbench)
      await flushPromises()
      expect(wrapper.find('[data-testid="audit-workbench-forbidden"]').exists()).toBe(false)
      if (role === 'sec_admin') {
        expect(getSpy).toHaveBeenCalledWith('/pam/sessions/active', { timeoutMs: 6000 })
      } else {
        expect(getSpy).not.toHaveBeenCalledWith('/pam/sessions/active', { timeoutMs: 6000 })
      }
      wrapper.unmount()
      getSpy.mockRestore()
    }

    // Unknown role fails closed
    setActivePinia(createPinia())
    const auth = useAuthStore()
    auth.user = makeUser('rogue_role')
    const denied = mount(ComplianceAuditWorkbench)
    await flushPromises()
    expect(denied.find('[data-testid="audit-workbench-forbidden"]').exists()).toBe(true)
    denied.unmount()
  })

  it('exposes AamPortalView secrets and users tabs according to real backend roles', async () => {
    const stubGet = () =>
      vi.spyOn(client.api, 'get').mockImplementation(async (path: string) => {
        if (path === '/aam/overview') {
          return {
            issuer: 'http://localhost:8000',
            kpis: { clients: 0, active_sessions: 0, total_users: 1, mfa_bound_users: 0, blocked_events: 0 },
            policy: {
              mfa_required: true,
              mfa_methods: ['totp'],
              pkce_s256_required: true,
              session_timeout_minutes: 30,
              idle_lock_minutes: 15,
              max_concurrent_sessions: 3,
              password_rotation_days: 90,
            },
          }
        }
        if (path.startsWith('/itsm/inbox')) return { unread_count: 0, p1_unclaimed_count: 0, items: [] }
        return { items: [], role_labels: {} }
      })

    const roleChecks = [
      { role: 'auditor', hasSecrets: true, hasUsers: false },
      { role: 'sec_admin', hasSecrets: true, hasUsers: false },
      { role: 'sys_admin', hasSecrets: true, hasUsers: true },
      { role: 'operator', hasSecrets: false, hasUsers: false },
      { role: 'viewer', hasSecrets: false, hasUsers: false },
      { role: 'unknown_role', hasSecrets: false, hasUsers: false },
    ]

    for (const item of roleChecks) {
      setActivePinia(createPinia())
      const auth = useAuthStore()
      auth.user = makeUser(item.role)
      const spy = stubGet()
      const router = createRouter({
        history: createMemoryHistory(),
        routes: [{ path: '/', component: AamPortalView }],
      })
      await router.push('/?tab=secrets')
      await router.isReady()
      const wrapper = mount(AamPortalView, { global: { plugins: [router] } })
      await flushPromises()
      const tabText = wrapper.text()
      expect(tabText.includes('秘钥与证书台账')).toBe(item.hasSecrets)
      expect(tabText.includes('用户管理')).toBe(item.hasUsers)
      wrapper.unmount()
      spy.mockRestore()
    }
  })

  it('aligns release-audit /audit and /settings route guards with backend require_auditor / require_admin', async () => {
    const checkRoute = async (role: string, target: string): Promise<string> => {
      setActivePinia(createPinia())
      const auth = useAuthStore()
      auth.user = makeUser(role)
      const stubbedRoutes = releaseAuditRoutes.map((r) =>
        'redirect' in r && r.redirect
          ? { path: r.path, redirect: r.redirect }
          : { path: r.path, name: r.name, meta: r.meta, component: { template: '<div />' } },
      )
      const router = createRouter({
        history: createMemoryHistory(),
        routes: stubbedRoutes,
      })
      installBusinessSsoGuard(router)
      await router.push(target)
      await router.isReady()
      return router.currentRoute.value.path
    }

    expect(await checkRoute('auditor', '/audit')).toBe('/audit')
    expect(await checkRoute('sec_admin', '/audit')).toBe('/audit')
    expect(await checkRoute('sys_admin', '/audit')).toBe('/audit')
    expect(await checkRoute('operator', '/audit')).toBe('/')
    expect(await checkRoute('viewer', '/audit')).toBe('/')
    expect(await checkRoute('unknown_role', '/audit')).toBe('/')

    expect(await checkRoute('sys_admin', '/settings')).toBe('/settings')
    expect(await checkRoute('admin', '/settings')).toBe('/settings')
    expect(await checkRoute('auditor', '/settings')).toBe('/')
    expect(await checkRoute('sec_admin', '/settings')).toBe('/')
  })

  it('renders honest role labels in BankSubsystemShell without showing viewer copy for auditor or unknown roles', async () => {
    vi.spyOn(client.api, 'get').mockResolvedValue({ unread_count: 0, p1_unclaimed_count: 0, items: [] })
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/', component: { template: '<div />' } }],
    })
    await router.push('/')
    await router.isReady()

    for (const [role, expected] of [
      ['auditor', '安全审计员'],
      ['sec_admin', '安全保密员'],
      ['sys_admin', '系统管理员'],
      ['unknown_role', '未知角色'],
    ] as const) {
      setActivePinia(createPinia())
      const auth = useAuthStore()
      auth.user = makeUser(role)
      const wrapper = mount(BankSubsystemShell, {
        props: {
          systemName: '测试中心',
          systemCode: 'TEST',
          brandMark: 'T',
          tabs: [{ id: 'overview', label: '总览' }],
          activeTab: 'overview',
          sidebarTitle: '导航',
          sidebarItems: [],
        },
        global: { plugins: [router] },
      })
      await flushPromises()
      expect(wrapper.text()).toContain(expected)
      expect(wrapper.text()).not.toContain('只读观察员')
      wrapper.unmount()
    }
  })
})
