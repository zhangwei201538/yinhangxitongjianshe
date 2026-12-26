// @vitest-environment happy-dom
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'
import BankSubsystemShell from '@/components/BankSubsystemShell.vue'
import AamPortalView from '@/views/subsystems/AamPortalView.vue'
import { useAuthStore } from '@/stores/auth'

vi.mock('@/api/itsm', () => ({
  fetchInboxUnreadCount: vi.fn().mockResolvedValue({ unread_count: 0, p1_unclaimed_count: 0, source: 'live' }),
  listInboxItems: vi.fn().mockResolvedValue({ items: [], source: 'live' }),
  markInboxItemRead: vi.fn().mockResolvedValue({ ok: true }),
}))

vi.mock('@/api/aamPortal', () => ({
  getAamMfaStatus: vi.fn().mockResolvedValue({
    username: 'admin',
    enrolled: false,
    confirmed: false,
    created_at: null,
    confirmed_at: null,
  }),
  fetchAamOverview: vi.fn().mockResolvedValue({
    kpis: {
      active_clients: 4,
      active_sessions: 3,
      blocked_events: 1,
      active_kid: 'aam-rsa-20261217-test',
      mfa_required: true,
      pkce_s256_required: true,
    },
    recent_audits: [],
  }),
  listAamClients: vi.fn().mockResolvedValue({
    items: [
      {
        id: 1,
        client_id: 'bank-dev-release-hub',
        client_name: '应用与研发交付中心',
        app_code: 'DEV-HUB',
        redirect_uris: ['http://localhost:8000/api/v1/auth/aam/callback'],
        grant_types: ['authorization_code'],
        scopes: 'openid profile email',
        require_pkce: true,
        token_auth_method: 'client_secret_basic',
        token_ttl_minutes: 30,
        owner: '平台研发部',
        status: 'active',
        created_at: '2026-12-17T00:00:00Z',
        updated_at: '2026-12-17T00:00:00Z',
      },
      {
        id: 2,
        client_id: 'bank-release-audit',
        client_name: '发布审核与合规中心',
        app_code: 'REL-AUDIT',
        redirect_uris: ['http://localhost:8000/api/v1/auth/aam/callback'],
        grant_types: ['authorization_code'],
        scopes: 'openid profile email',
        require_pkce: true,
        token_auth_method: 'client_secret_basic',
        token_ttl_minutes: 30,
        owner: '发布合规部',
        status: 'active',
        created_at: '2026-12-17T00:00:00Z',
        updated_at: '2026-12-17T00:00:00Z',
      },
      {
        id: 3,
        client_id: 'bank-infra-ops',
        client_name: '基础设施与运维中心',
        app_code: 'INFRA-OPS',
        redirect_uris: ['http://localhost:8000/api/v1/auth/aam/callback'],
        grant_types: ['authorization_code'],
        scopes: 'openid profile email',
        require_pkce: true,
        token_auth_method: 'client_secret_basic',
        token_ttl_minutes: 30,
        owner: '基础运维部',
        status: 'active',
        created_at: '2026-12-17T00:00:00Z',
        updated_at: '2026-12-17T00:00:00Z',
      },
      {
        id: 4,
        client_id: 'bank-observability-collab',
        client_name: '可观测性与协同中心',
        app_code: 'OBS-COLLAB',
        redirect_uris: ['http://localhost:8000/api/v1/auth/aam/callback'],
        grant_types: ['authorization_code'],
        scopes: 'openid profile email',
        require_pkce: true,
        token_auth_method: 'client_secret_basic',
        token_ttl_minutes: 30,
        owner: '稳定性保障部',
        status: 'active',
        created_at: '2026-12-17T00:00:00Z',
        updated_at: '2026-12-17T00:00:00Z',
      },
    ],
  }),
  listAamRbac: vi.fn().mockResolvedValue({ items: [] }),
  getAamPolicies: vi.fn().mockResolvedValue({
    mfa_required: true,
    mfa_methods: ['totp'],
    pkce_s256_required: true,
    session_timeout_minutes: 30,
    idle_lock_minutes: 15,
    max_concurrent_sessions: 3,
    password_rotation_days: 90,
  }),
  listAamKeys: vi.fn().mockResolvedValue({ items: [] }),
  listAamSessions: vi.fn().mockResolvedValue({ items: [] }),
  listAamAudit: vi.fn().mockResolvedValue({ items: [] }),
  createAamClient: vi.fn(),
  updateAamClient: vi.fn(),
  saveAamRbac: vi.fn(),
  updateAamPolicies: vi.fn(),
  rotateAamKey: vi.fn(),
  revokeAamSession: vi.fn(),
  issueAamTestToken: vi.fn(),
}))

function makeTestRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: { template: '<div />' } },
      { path: '/login', component: { template: '<div />' } },
      { path: '/dashboard', component: { template: '<div />' } },
      { path: '/subsystems/dev-release', component: { template: '<div />' } },
      { path: '/subsystems/release-audit', component: { template: '<div />' } },
      { path: '/subsystems/infra', component: { template: '<div />' } },
      { path: '/subsystems/obs', component: { template: '<div />' } },
    ],
  })
}

describe('BankSubsystemShell and AamPortalView', () => {
  it('renders red-black bank shell and emits tab/sidebar selection', async () => {
    setActivePinia(createPinia())
    const router = makeTestRouter()
    await router.push('/')
    await router.isReady()

    const wrapper = mount(BankSubsystemShell, {
      global: { plugins: [router] },
      props: {
        systemName: 'AAM 统一身份与认证中心',
        systemCode: 'AAM-CORE-01',
        brandMark: 'A',
        tabs: [
          { id: 'overview', label: '安全总览' },
          { id: 'apps', label: 'OIDC 应用接入', badge: 4 },
        ],
        activeTab: 'overview',
        sidebarTitle: '接入子系统',
        sidebarItems: [{ id: 'c1', title: '应用与研发交付中心', code: 'DEV-HUB' }],
        activeSidebarId: 'c1',
      },
    })

    expect(wrapper.text()).toContain('AAM 统一身份与认证中心')
    expect(wrapper.text()).toContain('AAM-CORE-01')
    await wrapper.findAll('.bank-topnav-tab')[1].trigger('click')
    expect(wrapper.emitted('update:activeTab')?.[0]).toEqual(['apps'])
    wrapper.unmount()
  })

  it('mounts AamPortalView and displays overview KPIs', async () => {
    setActivePinia(createPinia())
    const router = makeTestRouter()
    await router.push('/')
    await router.isReady()

    const wrapper = mount(AamPortalView, {
      global: { plugins: [router] },
    })
    await new Promise((r) => setTimeout(r, 30))
    expect(wrapper.text()).toContain('安全总览与 OIDC 协议端点')
    expect(wrapper.text()).toContain('aam-rsa-20261217-test')
    wrapper.unmount()
  })

  it('hides AAM write controls for non-admin operators', async () => {
    setActivePinia(createPinia())
    const auth = useAuthStore()
    auth.user = {
      id: 2,
      username: 'sre_ops',
      full_name: '运维工程师',
      role: 'operator',
      email: 'ops@aether.local',
      is_active: true,
      last_login_at: null,
    }
    const router = makeTestRouter()
    await router.push('/')
    await router.isReady()

    const wrapper = mount(AamPortalView, {
      global: { plugins: [router] },
    })
    await flushPromises()

    // Switch to apps tab (lazy-loaded via defineAsyncComponent)
    await wrapper.findAll('.bank-topnav-tab')[1].trigger('click')
    await vi.waitFor(() => {
      expect(wrapper.find('[data-testid="aam-readonly-banner"]').exists()).toBe(true)
    })
    expect(wrapper.text()).not.toContain('新建 OIDC 客户端')
    expect(wrapper.text()).not.toContain('轮换密钥')

    // Switch to access tab
    await wrapper.findAll('.bank-topnav-tab')[2].trigger('click')
    await flushPromises()
    expect(wrapper.text()).not.toContain('保存权限矩阵')

    // Switch to sso tab
    await wrapper.findAll('.bank-topnav-tab')[3].trigger('click')
    await flushPromises()
    expect(wrapper.findAll('button').some((b) => b.text().includes('保存安全策略'))).toBe(false)
    expect(wrapper.findAll('button').some((b) => b.text().includes('签发测试令牌'))).toBe(false)

    // Switch to keys tab
    await wrapper.findAll('.bank-topnav-tab')[4].trigger('click')
    await flushPromises()
    expect(wrapper.findAll('button').some((b) => b.text().includes('轮换 RS256 签名密钥'))).toBe(false)
    wrapper.unmount()
  })

  it('navigates to subsystem routes on sidebar click outside apps tab and edits client in apps tab', async () => {
    setActivePinia(createPinia())
    const auth = useAuthStore()
    auth.user = {
      id: 1,
      username: 'admin',
      full_name: '系统管理员',
      role: 'admin',
      email: 'admin@aether.local',
      is_active: true,
      last_login_at: null,
    }
    const router = makeTestRouter()
    await router.push('/')
    await router.isReady()
    const assignSpy = vi.fn()
    Object.defineProperty(window, 'location', {
      value: { ...window.location, assign: assignSpy },
      writable: true,
    })

    const wrapper = mount(AamPortalView, {
      global: { plugins: [router] },
    })
    await flushPromises()

    const sidebarButtons = wrapper.findAll('.bank-sidebar-item')
    expect(sidebarButtons).toHaveLength(4)

    await sidebarButtons[0].trigger('click')
    await sidebarButtons[1].trigger('click')
    await sidebarButtons[2].trigger('click')
    await sidebarButtons[3].trigger('click')

    expect(assignSpy.mock.calls.map((c) => c[0])).toEqual([
      'http://dev.localhost:8182',
      'http://audit.localhost:8183',
      'http://infra.localhost:8184',
      'http://obs.localhost:8185',
    ])

    // In apps tab, clicking sidebar item opens edit form instead of navigating
    assignSpy.mockClear()
    await wrapper.findAll('.bank-topnav-tab')[1].trigger('click')
    await flushPromises()
    await wrapper.findAll('.bank-sidebar-item')[1].trigger('click')
    await vi.waitFor(() => {
      expect(wrapper.text()).toContain('编辑客户端：bank-release-audit')
    })

    expect(assignSpy).not.toHaveBeenCalled()
    wrapper.unmount()
  })
})
