// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { reactive } from 'vue'
import AppLayout from '@/layouts/AppLayout.vue'
import { useAuthStore } from '@/stores/auth'
import { useAppContextStore } from '@/stores/appContext'
import { useSystemStore } from '@/stores/system'
import * as bankApi from '@/api/bankPlatform'
import type { User } from '@/api/types'

const mockRoute = reactive({
  path: '/dashboard',
  fullPath: '/dashboard',
  meta: { label: '总览' },
})
const mockPush = vi.fn()

vi.mock('vue-router', () => ({
  useRoute: () => mockRoute,
  useRouter: () => ({ push: mockPush }),
}))

vi.mock('@/composables/usePolling', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/composables/usePolling')>()
  return {
    ...actual,
    usePolling: vi.fn((task: () => unknown) => {
      void task()
      return { start: vi.fn(), stop: vi.fn(), runNow: vi.fn() }
    }),
  }
})

const mockUser: User = {
  id: 2,
  username: 'dev_alice',
  full_name: 'Alice Chen',
  role: 'operator',
  email: 'alice@bank.local',
  is_active: true,
  last_login_at: null,
}

const mockAuthorizedApps: bankApi.BankApplication[] = [
  {
    id: 101,
    code: 'core-ledger',
    name: '核心账务系统',
    department: '核心业务部',
    tier: 'tier1',
    owner_user_id: 1,
    owner_username: 'admin',
    status: 'active',
    description: '银行核心账务总账系统',
    dev_registry: 'harbor-dev.bank.local/core-ledger',
    preprod_registry: 'harbor-preprod.bank.local/core-ledger',
    prod_registry: 'harbor-prod.bank.local/core-ledger',
    architecture_type: 'mermaid',
    architecture_mermaid: '',
    architecture_image_url: '',
    created_by: 'admin',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    my_roles: ['dev'],
    my_envs: ['dev', 'preprod'],
  },
  {
    id: 102,
    code: 'mbank-gw',
    name: '手机银行网关',
    department: '渠道研发部',
    tier: 'tier1',
    owner_user_id: 1,
    owner_username: 'admin',
    status: 'active',
    description: '移动端统一接入网关',
    dev_registry: 'harbor-dev.bank.local/mbank-gw',
    preprod_registry: 'harbor-preprod.bank.local/mbank-gw',
    prod_registry: 'harbor-prod.bank.local/mbank-gw',
    architecture_type: 'mermaid',
    architecture_mermaid: '',
    architecture_image_url: '',
    created_by: 'admin',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    my_roles: ['qa'],
    my_envs: ['preprod'],
  },
]

const mockAllApps: bankApi.BankApplicationBasic[] = [
  ...mockAuthorizedApps.map((a) => ({
    id: a.id,
    code: a.code,
    name: a.name,
    department: a.department,
    tier: a.tier,
    owner_user_id: a.owner_user_id,
    owner_username: a.owner_username,
    status: a.status,
  })),
  {
    id: 103,
    code: 'risk-engine',
    name: '实时风控引擎',
    department: '风控科技部',
    tier: 'tier1',
    owner_user_id: 1,
    owner_username: 'admin',
    status: 'active',
  },
]

const mockNotifications: bankApi.NotificationListResponse = {
  unread_count: 2,
  total: 2,
  items: [
    {
      id: 1,
      user_id: 2,
      category: 'mention',
      title: 'ops_bob 在告警协同「核心账务延迟」中 @了你',
      content: '请协助排查数据库连接池',
      link_path: '/collaborations/1',
      is_read: false,
      created_at: '2026-05-01T10:00:00Z',
    },
  ],
}

const mockMyRequests: bankApi.PermissionRequestItem[] = [
  {
    id: 9,
    app_id: 103,
    app_code: 'risk-engine',
    app_name: '实时风控引擎',
    applicant_user_id: 2,
    applicant_username: 'dev_alice',
    role: 'dev',
    envs: 'dev,preprod',
    env_list: ['dev', 'preprod'],
    duration_days: 30,
    requested_expires_at: '2026-06-01T00:00:00Z',
    reason: '二期联调需求',
    status: 'pending',
    reviewer_user_id: null,
    reviewer_username: '',
    review_comment: '',
    reviewed_at: null,
    created_at: '2026-05-01T08:00:00Z',
  },
]

describe('Unified Bank Ops Shell (AppLayout navigation & permission entry)', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    mockPush.mockReset()
    mockRoute.path = '/dashboard'
    mockRoute.fullPath = '/dashboard'
    document.documentElement.setAttribute('data-theme', 'light')
    document.body.innerHTML = ''
    if (typeof window !== 'undefined' && typeof window.localStorage?.clear === 'function') {
      window.localStorage.clear()
    }

    vi.spyOn(bankApi, 'listMyApps').mockResolvedValue(mockAuthorizedApps)
    vi.spyOn(bankApi, 'listAllApps').mockResolvedValue(mockAllApps)
    vi.spyOn(bankApi, 'listNotifications').mockResolvedValue(mockNotifications)
    vi.spyOn(bankApi, 'listMyPermissionRequests').mockResolvedValue(mockMyRequests)
    vi.spyOn(bankApi, 'createPermissionRequest').mockResolvedValue(mockMyRequests[0])
  })

  afterEach(() => {
    document.body.innerHTML = ''
  })

  async function mountLayout(user: User = mockUser) {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = user
    vi.spyOn(useSystemStore(), 'loadOverview').mockResolvedValue(undefined)

    const wrapper = mount(AppLayout, {
      attachTo: document.body,
      global: {
        plugins: [pinia],
        stubs: {
          RouterView: { template: '<div data-testid="router-view">content</div>' },
          RouterLink: {
            props: ['to'],
            template: '<a :href="typeof to === \'string\' ? to : to?.path"><slot /></a>',
          },
          ChangePasswordModal: true,
        },
      },
    })
    await flushPromises()
    return { wrapper, appContext: useAppContextStore() }
  }

  it('renders Left App Rail with only Global View and authorized apps, never Add App or Request Permission buttons', async () => {
    const { wrapper, appContext } = await mountLayout()
    const rail = wrapper.get('[data-testid="left-app-rail"]')
    const railText = rail.text()

    expect(railText).toContain('全局视角')
    expect(railText).toContain('核心账务系统')
    expect(railText).toContain('手机银行网关')
    expect(railText).not.toContain('新增应用')
    expect(railText).not.toContain('申请权限')
    expect(railText).not.toContain('申请应用权限')

    // Selecting an authorized app updates appContext.selectedAppId
    await rail.get('[data-testid="app-rail-item-101"]').trigger('click')
    expect(appContext.selectedAppId).toBe(101)

    // Clicking Global View resets selectedAppId back to null
    await rail.get('[data-testid="app-rail-global"]').trigger('click')
    expect(appContext.selectedAppId).toBeNull()

    wrapper.unmount()
  })

  it('renders Top Primary Nav with all 8 core functional domains', async () => {
    const { wrapper } = await mountLayout()
    const topNav = wrapper.get('[data-testid="top-primary-nav"]')
    const expectedDomains = [
      { label: '总览', href: '/dashboard' },
      { label: '应用中心', href: '/apps' },
      { label: '研发发布', href: '/dev-release' },
      { label: '镜像仓库', href: '/registries' },
      { label: '监控协同', href: '/monitor-collab' },
      { label: '基础设施', href: '/cmdb' },
      { label: '业务 Wiki', href: '/wiki' },
      { label: '软件制品库', href: '/packages' },
    ]

    const nav = topNav.get('nav')
    for (const domain of expectedDomains) {
      const link = nav.find(`a[href="${domain.href}"]`)
      expect(link.exists(), `missing top nav link ${domain.href}`).toBe(true)
      expect(link.text()).toContain(domain.label)
    }

    wrapper.unmount()
  })

  it('opens user avatar dropdown with permission request entries and launches PermissionRequestModal', async () => {
    const { wrapper } = await mountLayout()

    const avatarTrigger = wrapper.get('[data-testid="user-avatar-trigger"]')
    await avatarTrigger.trigger('click')

    const menu = wrapper.get('[data-testid="user-avatar-menu"]')
    expect(menu.text()).toContain('申请应用权限')
    expect(menu.text()).toContain('我的权限申请')
    expect(menu.text()).toContain('退出登录')

    await menu.get('[data-testid="menu-request-permission"]').trigger('click')
    await flushPromises()

    // BaseModal teleports to document.body
    const modal = document.body.querySelector('[data-testid="permission-request-modal"]')
    expect(modal, 'PermissionRequestModal should be rendered in body').not.toBeNull()
    expect(bankApi.listAllApps).toHaveBeenCalled()
    expect(modal?.textContent).toContain('实时风控引擎')

    // Switch to "我的权限申请" tab and verify GET /api/v1/permissions/requests/mine is called
    const mineTab = document.body.querySelector<HTMLButtonElement>('[data-testid="perm-tab-mine"]')
    expect(mineTab).not.toBeNull()
    mineTab?.click()
    await flushPromises()
    expect(bankApi.listMyPermissionRequests).toHaveBeenCalled()
    expect(modal?.textContent).toContain('二期联调需求')

    wrapper.unmount()
  })

  it('filters authorized apps in Left App Rail, toggles theme, and displays unread @ notifications', async () => {
    const { wrapper, appContext } = await mountLayout()

    // Unread @ notification badge is visible
    expect(wrapper.get('[data-testid="notification-badge"]').text()).toBe('2')

    // Search filters authorized apps by code/name
    const searchInput = wrapper.get('[data-testid="app-rail-search"]')
    await searchInput.setValue('mbank')
    const railText = wrapper.get('[data-testid="left-app-rail"]').text()
    expect(railText).toContain('手机银行网关')
    expect(railText).not.toContain('核心账务系统')

    // Theme toggle switches light -> dark -> light on documentElement
    expect(appContext.theme).toBe('light')
    await wrapper.get('[data-testid="theme-toggle"]').trigger('click')
    expect(appContext.theme).toBe('dark')
    expect(document.documentElement.getAttribute('data-theme')).toBe('dark')
    await wrapper.get('[data-testid="theme-toggle"]').trigger('click')
    expect(appContext.theme).toBe('light')
    expect(document.documentElement.getAttribute('data-theme')).toBe('light')

    wrapper.unmount()
  })

  it('allows unchecking dev and checking prod in PermissionRequestModal without DOM/state desync', async () => {
    const { wrapper } = await mountLayout()

    await wrapper.get('[data-testid="user-avatar-trigger"]').trigger('click')
    await wrapper.get('[data-testid="menu-request-permission"]').trigger('click')
    await flushPromises()

    const devCheckbox = document.body.querySelector<HTMLInputElement>('[data-testid="perm-env-dev"]')
    const prodCheckbox = document.body.querySelector<HTMLInputElement>('[data-testid="perm-env-prod"]')
    const reasonInput = document.body.querySelector<HTMLTextAreaElement>('#perm-reason-input')
    const submitBtn = document.body.querySelector<HTMLButtonElement>('[data-testid="perm-submit-btn"]')

    expect(devCheckbox?.checked).toBe(true)
    expect(prodCheckbox?.checked).toBe(false)

    // Uncheck dev first, then check prod
    devCheckbox!.checked = false
    devCheckbox!.dispatchEvent(new Event('change', { bubbles: true }))
    await flushPromises()
    expect(devCheckbox!.checked).toBe(false)

    prodCheckbox!.checked = true
    prodCheckbox!.dispatchEvent(new Event('change', { bubbles: true }))
    await flushPromises()
    expect(prodCheckbox!.checked).toBe(true)

    reasonInput!.value = '生产应急变更授权'
    reasonInput!.dispatchEvent(new Event('input', { bubbles: true }))
    await flushPromises()

    submitBtn!.click()
    await flushPromises()

    expect(bankApi.createPermissionRequest).toHaveBeenCalledTimes(1)
    expect(bankApi.createPermissionRequest).toHaveBeenCalledWith(
      expect.objectContaining({
        envs: ['prod'],
        reason: '生产应急变更授权',
      }),
    )

    wrapper.unmount()
  })
})
