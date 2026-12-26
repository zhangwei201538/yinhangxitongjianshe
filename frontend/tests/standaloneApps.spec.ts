// @vitest-environment happy-dom
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import AamApp from '../apps/aam/App.vue'
import { createAppRouter as createAamRouter } from '../apps/aam/router'
import DevReleaseApp from '../apps/dev-release/App.vue'
import { createAppRouter as createDevReleaseRouter } from '../apps/dev-release/router'
import ReleaseAuditApp from '../apps/release-audit/App.vue'
import { createAppRouter as createReleaseAuditRouter } from '../apps/release-audit/router'
import InfraApp from '../apps/infra/App.vue'
import { createAppRouter as createInfraRouter } from '../apps/infra/router'
import ObsApp from '../apps/obs/App.vue'
import { createAppRouter as createObsRouter } from '../apps/obs/router'
import ItsmApp from '../apps/itsm/App.vue'
import { createAppRouter as createItsmRouter } from '../apps/itsm/router'
import BankSubsystemShell from '@/components/BankSubsystemShell.vue'
import BankOpsShell from '@/components/BankOpsShell.vue'
import { getSubsystemList, getSubsystemUrl } from '@/config/subsystems'
import { mountSubsystemApp } from '@/appBootstrap'
import { api } from '@/api/client'
import * as itsmApi from '@/api/itsm'
import { useAuthStore } from '@/stores/auth'

function stubLocation() {
  const assignSpy = vi.fn()
  Object.defineProperty(window, 'location', {
    value: {
      origin: 'http://dev.localhost:8182',
      pathname: '/',
      search: '',
      href: 'http://dev.localhost:8182/',
      assign: assignSpy,
    },
    writable: true,
  })
  return assignSpy
}

describe('6 standalone subsystem apps', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    setActivePinia(createPinia())
    vi.spyOn(itsmApi, 'fetchInboxUnreadCount').mockResolvedValue({
      unread_count: 0,
      p1_unclaimed_count: 0,
      source: 'live',
    })
  })

  it('mounts all 6 standalone app shells without error', async () => {
    const auth = useAuthStore()
    auth.user = {
      id: 1,
      username: 'admin',
      full_name: '系统管理员',
      role: 'admin',
      email: 'admin@bank.internal',
      is_active: true,
      last_login_at: null,
    }

    const apps = [
      { component: AamApp, router: createAamRouter(createMemoryHistory()) },
      { component: DevReleaseApp, router: createDevReleaseRouter(createMemoryHistory()) },
      { component: ReleaseAuditApp, router: createReleaseAuditRouter(createMemoryHistory()) },
      { component: InfraApp, router: createInfraRouter(createMemoryHistory()) },
      { component: ObsApp, router: createObsRouter(createMemoryHistory()) },
      { component: ItsmApp, router: createItsmRouter(createMemoryHistory()) },
    ]

    for (const entry of apps) {
      await entry.router.push('/')
      await entry.router.isReady()
      const wrapper = mount(entry.component, {
        global: {
          plugins: [entry.router],
          stubs: { RouterView: { template: '<div data-testid="stub-view" />' } },
        },
      })
      await flushPromises()
      expect(wrapper.find('[data-testid="stub-view"]').exists()).toBe(true)
      wrapper.unmount()
    }
  })

  it('redirects unauthenticated business subsystem routes to /api/v1/auth/aam/login?next=...', async () => {
    const assignSpy = stubLocation()
    const routers = [
      createDevReleaseRouter(createMemoryHistory()),
      createReleaseAuditRouter(createMemoryHistory()),
      createInfraRouter(createMemoryHistory()),
      createObsRouter(createMemoryHistory()),
      createItsmRouter(createMemoryHistory()),
    ]

    for (const router of routers) {
      assignSpy.mockClear()
      await router.push('/?tab=pipelines').catch(() => undefined)
      expect(assignSpy).toHaveBeenCalledTimes(1)
      expect(assignSpy.mock.calls[0][0]).toBe(`/api/v1/auth/aam/login?next=${encodeURIComponent('/?tab=pipelines')}`)
    }
  })

  it('mountSubsystemApp resolves cleanly without unhandled NavigationAborted error during unauthenticated SSO redirect', async () => {
    const assignSpy = stubLocation()
    vi.spyOn(api, 'get').mockResolvedValue({
      aam_enabled: true,
      aam_required: true,
      local_login_enabled: false,
      aam_provider_name: 'AAM',
    })
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ detail: 'unauthorized' }), { status: 401 }),
    )
    const target = document.createElement('div')
    target.id = 'e2e-bootstrap-test-root'
    document.body.appendChild(target)
    try {
      const router = createDevReleaseRouter(createMemoryHistory())
      await expect(
        mountSubsystemApp({
          rootComponent: { template: '<div data-testid="mounted-app" />' },
          router,
          mountTarget: '#e2e-bootstrap-test-root',
        }),
      ).resolves.toBeDefined()
      expect(assignSpy).toHaveBeenCalledWith(`/api/v1/auth/aam/login?next=${encodeURIComponent('/')}`)
    } finally {
      target.remove()
    }
  })

  it('keeps /login public on AAM and redirects unauthenticated AAM routes to /login', async () => {
    const router = createAamRouter(createMemoryHistory())
    await router.push('/permissions')
    await router.isReady()
    expect(router.currentRoute.value.path).toBe('/login')
    expect(router.currentRoute.value.query.next).toBe('/permissions')
  })

  it('resolves subsystem URLs from defaults and VITE_* overrides', () => {
    const defaults = getSubsystemList({})
    expect(defaults.map((s) => s.url)).toEqual([
      'http://aam.localhost:8181',
      'http://dev.localhost:8182',
      'http://audit.localhost:8183',
      'http://infra.localhost:8184',
      'http://obs.localhost:8185',
      'http://itsm.localhost:8186',
    ])

    const overrides = getSubsystemList({
      VITE_AAM_URL: 'http://aam.localhost/',
      VITE_DEV_RELEASE_URL: 'http://dev.localhost',
      VITE_AUDIT_URL: 'http://audit.localhost',
      VITE_INFRA_URL: 'http://infra.localhost',
      VITE_OBS_URL: 'http://obs.localhost',
      VITE_ITSM_URL: 'http://itsm.localhost',
    })
    expect(overrides.map((s) => s.url)).toEqual([
      'http://aam.localhost',
      'http://dev.localhost',
      'http://audit.localhost',
      'http://infra.localhost',
      'http://obs.localhost',
      'http://itsm.localhost',
    ])
    expect(getSubsystemUrl('infra', '/ssh?asset_id=7', { VITE_INFRA_URL: 'http://infra.localhost' })).toBe(
      'http://infra.localhost/ssh?asset_id=7',
    )
  })

  it('renders subsystem switcher with all 6 absolute URLs and gates AAM re-auth on aamEnabled', async () => {
    const assignSpy = stubLocation()
    const auth = useAuthStore()
    auth.user = {
      id: 2,
      username: 'ops_user',
      full_name: '运维员',
      role: 'operator',
      email: 'ops@bank.internal',
      is_active: true,
      last_login_at: null,
    }
    auth.aamEnabled = false

    const router = createDevReleaseRouter(createMemoryHistory())
    const subWrapper = mount(BankSubsystemShell, {
      props: {
        systemName: '应用与研发交付中心',
        systemCode: 'DEV-HUB',
        brandMark: 'D',
        tabs: [{ id: 'apps', label: '应用档案' }],
        activeTab: 'apps',
        sidebarTitle: '应用',
        sidebarItems: [],
      },
      global: { plugins: [router] },
    })

    await subWrapper.get('[data-testid="subsystem-switcher-btn"]').trigger('click')
    const links = subWrapper.findAll('[data-testid="subsystem-switcher-menu"] a')
    expect(links).toHaveLength(6)
    expect(links.map((l) => l.attributes('href'))).toEqual([
      'http://aam.localhost:8181',
      'http://dev.localhost:8182',
      'http://audit.localhost:8183',
      'http://infra.localhost:8184',
      'http://obs.localhost:8185',
      'http://itsm.localhost:8186',
    ])
    expect(links[1].classes()).toContain('is-current')

    // aamEnabled=false -> AAM re-auth entry must NOT render
    await subWrapper.get('.bank-user-btn').trigger('click')
    expect(subWrapper.find('[data-testid="bank-aam-login"]').exists()).toBe(false)

    // aamEnabled=true -> AAM re-auth entry renders, and logout redirects to AAM /oauth/logout
    auth.aamEnabled = true
    await flushPromises()
    expect(subWrapper.find('[data-testid="bank-aam-login"]').exists()).toBe(true)

    const logoutSpy = vi.spyOn(auth, 'logout').mockResolvedValue()
    await subWrapper.get('.bank-menu-item.is-danger').trigger('click')
    await flushPromises()
    expect(logoutSpy).toHaveBeenCalledTimes(1)
    expect(assignSpy).toHaveBeenCalledWith(
      `http://aam.localhost:8181/oauth/logout?post_logout_redirect_uri=${encodeURIComponent('http://dev.localhost:8182/')}`,
    )

    // BankOpsShell also renders the switcher and gates AAM re-auth
    const opsWrapper = mount(BankOpsShell, {
      props: {
        systemCode: 'INFRA-OPS',
        systemName: '基础设施与运维中心',
        systemEn: 'INFRA',
        systemTag: '受控域',
        tabs: [{ id: 'cmdb', label: 'CMDB' }],
        activeTab: 'cmdb',
        sidebarLabel: '集群',
        sidebarItems: [],
      },
      global: { plugins: [router] },
    })
    await opsWrapper.get('[data-testid="subsystem-switcher-btn"]').trigger('click')
    expect(opsWrapper.findAll('[data-testid="subsystem-switcher-menu"] a')).toHaveLength(6)
    subWrapper.unmount()
    opsWrapper.unmount()
  })
})
