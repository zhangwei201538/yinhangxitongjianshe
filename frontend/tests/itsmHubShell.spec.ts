// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import ItsmServiceHubView from '@/views/subsystems/ItsmServiceHubView.vue'
import * as itsmApi from '@/api/itsm'
import { itsmPortalApi } from '@/api/itsmPortal'
import { workflowCenterApi } from '@/api/workflowCenter'

describe('ItsmServiceHubView (Stage A workbench shell)', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    setActivePinia(createPinia())
    vi.spyOn(itsmApi, 'fetchInboxUnreadCount').mockResolvedValue({
      unread_count: 0,
      p1_unclaimed_count: 0,
      source: 'live',
    })
    vi.spyOn(itsmApi, 'listChangeRequests').mockResolvedValue({ items: [], source: 'live' })
    vi.spyOn(itsmPortalApi, 'listProblems').mockResolvedValue({ items: [], total: 0 })
    vi.spyOn(workflowCenterApi, 'listInstances').mockResolvedValue({ items: [], total: 0 })
  })

  it('renders ITSM-HUB shell, overview health and switches to problem state machine tab', async () => {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/', component: ItsmServiceHubView }],
    })
    await router.push('/?tab=problems')
    await router.isReady()

    const wrapper = mount(ItsmServiceHubView, {
      global: {
        plugins: [router],
        stubs: {
          BankSubsystemShell: {
            props: ['systemName', 'systemCode', 'tabs', 'activeTab'],
            template: '<div data-testid="shell" :data-code="systemCode"><slot /></div>',
          },
          ProblemWorkbench: {
            template: '<div data-testid="problem-panel-stub">new → assessing → root_cause_known</div>',
          },
        },
      },
    })
    await flushPromises()

    expect(wrapper.find('[data-testid="shell"]').attributes('data-code')).toBe('ITSM-HUB')
    expect(wrapper.get('[data-testid="problem-panel-stub"]').text()).toContain('new → assessing → root_cause_known')
  })

  it('renders live overview and legacy tab=itsm maps to changes tab without dead link', async () => {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/', component: ItsmServiceHubView }],
    })
    await router.push('/?tab=itsm')
    await router.isReady()

    const wrapper = mount(ItsmServiceHubView, {
      global: {
        plugins: [router],
        stubs: {
          ChangeRequestPanel: { template: '<div data-testid="cr-panel-stub">CR-PANEL</div>' },
        },
      },
    })
    await flushPromises()
    expect(wrapper.get('[data-testid="cr-panel-stub"]').text()).toBe('CR-PANEL')
    wrapper.unmount()

    await router.push('/')
    await router.isReady()
    const overview = mount(ItsmServiceHubView, { global: { plugins: [router] } })
    await flushPromises()
    expect(overview.get('[data-testid="itsm-live-health"]').text()).toContain('live')
    expect(overview.text()).toContain('ITSM 服务管理中心')
  })
})
