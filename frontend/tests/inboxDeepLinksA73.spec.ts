// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import * as bankApi from '@/api/bankPlatform'
import { api } from '@/api/client'
import * as itsmApi from '@/api/itsm'
import ChangeRequestPanel from '@/components/itsm/ChangeRequestPanel.vue'
import MyInboxDrawer from '@/components/MyInboxDrawer.vue'
import StandardPipelinesPanel from '@/components/release/StandardPipelinesPanel.vue'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import { resolveObsTab } from '@/utils/obsFormat'
import AlertsView from '@/views/AlertsView.vue'
import DevReleaseHubView from '@/views/DevReleaseHubView.vue'

function setAdminUser() {
  const auth = useAuthStore()
  auth.user = {
    id: 1,
    username: 'admin',
    full_name: 'Admin',
    role: 'admin',
    email: 'admin@bank.local',
    is_active: true,
    last_login_at: null,
  }
}

describe('A-73 Unified Inbox canonical deep-links and resource resolution', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.restoreAllMocks()
    if (typeof window !== 'undefined' && typeof window.localStorage?.clear === 'function') {
      window.localStorage.clear()
    }
  })

  it('normalizes canonical deep-links for change, dual_control, release_approval, alert, incident, and permission', () => {
    expect(
      itsmApi.mapBackendInboxItem({
        id: 'change-approval:1',
        type: 'change_approval',
        source: 'itsm',
        entity_id: 42,
        title: '核心变更',
        link: '/release-audit?tab=itsm&change=42',
      }),
    ).toMatchObject({ subsystem: 'itsm', target_path: '/?tab=changes&change=42' })

    expect(
      itsmApi.mapBackendInboxItem({
        id: 'release-approval:15',
        type: 'release_approval',
        source: 'release-audit',
        entity_id: 15,
        title: '投产审批',
        link: '/dev-release?tab=workbench&approval=15',
      }),
    ).toMatchObject({ subsystem: 'dev-release', target_path: '/?tab=workbench&approval=15' })

    expect(
      itsmApi.mapBackendInboxItem({
        id: 'alert:77',
        type: 'alert',
        source: 'alerting',
        entity_id: 77,
        title: 'CPU 告警',
        link: '/obs?tab=alerts',
      }),
    ).toMatchObject({ subsystem: 'obs', target_path: '/?tab=monitor-collab&view=alerts&alert=77' })

    expect(
      itsmApi.mapBackendInboxItem({
        id: 'incident:33',
        type: 'incident',
        source: 'obs',
        entity_id: 33,
        title: '支付异常',
        link: '/obs?tab=incident',
      }),
    ).toMatchObject({ subsystem: 'obs', target_path: '/?tab=incident&incident=33' })

    expect(
      itsmApi.mapBackendInboxItem({
        id: 'permission:12',
        type: 'permission_request',
        source: 'aam',
        entity_id: 12,
        title: '权限申请',
        link: '/aam?tab=permissions',
      }),
    ).toMatchObject({ subsystem: 'aam', target_path: '/?tab=permissions&request=12' })

    expect(resolveObsTab('/?tab=alerts&alert=77')).toBe('monitor-collab')
  })

  it('selects exact ChangeRequest by ?change or ?cr query and shows explicit error on invalid ID', async () => {
    setAdminUser()
    vi.spyOn(api, 'get').mockImplementation(async (path: string) => {
      if (path === '/itsm/changes') {
        return {
          items: [
            {
              id: 101,
              change_no: 'CR-2026-0101',
              title: '第一条变更',
              change_type: 'standard',
              status: 'draft',
              approvals: [],
            },
            {
              id: 202,
              change_no: 'CR-2026-0202',
              title: '目标变更二号',
              change_type: 'major',
              status: 'pending_cab',
              approvals: [],
            },
          ],
        }
      }
      if (path === '/itsm/changes/metrics') return { active_freeze_windows: 0 }
      throw new Error(`Unexpected GET ${path}`)
    })

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/', component: ChangeRequestPanel }],
    })
    await router.push('/?tab=itsm&change=202')
    await router.isReady()

    const wrapper = mount(ChangeRequestPanel, { global: { plugins: [router] } })
    await flushPromises()
    expect(wrapper.find('[data-testid="cr-deeplink-error"]').exists()).toBe(false)
    expect(wrapper.get('.cr-detail').text()).toContain('CR-2026-0202')
    expect(wrapper.get('.cr-detail').text()).toContain('目标变更二号')

    // Invalid ID must show explicit error and NOT silently fall back to first item CR-2026-0101
    await router.push('/?tab=itsm&change=99999')
    await flushPromises()
    expect(wrapper.get('[data-testid="cr-deeplink-error"]').text()).toContain('99999')
    expect(wrapper.find('.cr-detail').exists()).toBe(false)
    wrapper.unmount()
  })

  it('routes DevReleaseHubView ?tab=workbench&approval=15 to standard release approvals and flags invalid ID', async () => {
    setAdminUser()
    const appCtx = useAppContextStore()
    appCtx.selectedAppId = 1
    appCtx.authorizedApps = [{ id: 1, code: 'CBS', name: '核心账务', my_roles: ['admin'], my_envs: ['prod'] } as never]

    vi.spyOn(bankApi, 'getCapabilities').mockResolvedValue({ registry_mode: 'harbor', pipeline_live_enabled: false })
    vi.spyOn(bankApi, 'listRegistryImages').mockResolvedValue([])
    vi.spyOn(bankApi, 'listReleaseBundles').mockResolvedValue([])
    vi.spyOn(bankApi, 'listPipelineRuns').mockResolvedValue([])
    vi.spyOn(api, 'get').mockImplementation(async (path: string) => {
      if (path === '/release-audit/standard-pipelines') return { items: [] }
      if (path === '/release-audit/approvals') {
        return {
          items: [
            {
              id: 14,
              application: 'CBS',
              release_date: '2026-12-24',
              title: '无关审批14',
              status: 'pending',
              document_content: 'doc14',
              submitted_by: 'dev1',
            },
            {
              id: 15,
              application: 'CBS',
              release_date: '2026-12-25',
              title: '目标投产审批15',
              status: 'pending',
              document_content: 'doc15',
              submitted_by: 'dev2',
            },
          ],
        }
      }
      if (path.startsWith('/release-audit/deployment-runs')) return { items: [] }
      if (path.startsWith('/release-audit/release-dates')) return { items: ['2026-12-25'] }
      return { items: [] }
    })

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/', component: DevReleaseHubView }],
    })
    await router.push('/?tab=workbench&approval=15')
    await router.isReady()

    const wrapper = mount(DevReleaseHubView, { global: { plugins: [router] } })
    await flushPromises()
    expect(wrapper.find('[data-testid="release-approval-target"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="release-approval-target"]').text()).toContain('目标投产审批15')
    expect(wrapper.find('[data-testid="run-secondary-diff-btn"]').exists()).toBe(false)
    wrapper.unmount()

    const badWrapper = mount(StandardPipelinesPanel, { props: { focusApprovalId: 99999 } })
    await flushPromises()
    expect(badWrapper.get('[data-testid="release-approval-deeplink-error"]').text()).toContain('99999')
    expect(badWrapper.find('[data-testid="release-approval-target"]').exists()).toBe(false)
    badWrapper.unmount()
  })

  it('focuses exact AlertEvent for claim in AlertsView when ?alert=77 and shows explicit error when missing', async () => {
    setAdminUser()
    vi.spyOn(api, 'get').mockImplementation(async (path: string) => {
      if (path.startsWith('/alerts/events')) {
        return {
          items: [
            {
              id: 76,
              rule_name: 'disk-high',
              hostname: 'db-01',
              severity: 'warning',
              metric: 'disk',
              current_value: 81,
              threshold: 80,
              message: '磁盘使用率高',
              status: 'firing',
              dispatch_status: 'sent',
              fired_at: '2026-12-24T01:00:00Z',
            },
            {
              id: 77,
              rule_name: 'cpu-critical',
              hostname: 'core-01',
              severity: 'critical',
              metric: 'cpu',
              current_value: 96,
              threshold: 90,
              message: '核心节点 CPU 飙升',
              status: 'firing',
              dispatch_status: 'sent',
              fired_at: '2026-12-24T02:00:00Z',
            },
          ],
          page: 1,
          page_size: 20,
          total: 2,
        }
      }
      if (path === '/alerts/rules') return []
      if (path === '/alerts/channels') return []
      if (path.startsWith('/cmdb/meta')) return { groups: [], regions: [], tags: [] }
      return []
    })

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/', component: AlertsView }],
    })
    await router.push('/?tab=monitor-collab&view=alerts&alert=77')
    await router.isReady()

    const wrapper = mount(AlertsView, { global: { plugins: [router] } })
    await flushPromises()
    expect(wrapper.get('[data-testid="alert-deeplink-target"]').text()).toContain('核心节点 CPU 飙升')
    expect(wrapper.find('[data-testid="alert-deeplink-error"]').exists()).toBe(false)

    await router.push('/?tab=monitor-collab&view=alerts&alert=99999')
    await flushPromises()
    expect(wrapper.get('[data-testid="alert-deeplink-error"]').text()).toContain('99999')
    wrapper.unmount()
  })

  it('persists read receipt before navigating on MyInboxDrawer click', async () => {
    setAdminUser()
    const assignSpy = vi.fn()
    Object.defineProperty(window, 'location', {
      configurable: true,
      value: { ...window.location, assign: assignSpy },
    })
    const events: string[] = []
    vi.spyOn(api, 'get').mockResolvedValueOnce({
      items: [
        {
          id: 'alert:77',
          type: 'alert',
          source: 'alerting',
          entity_id: 77,
          title: '核心节点 CPU 飙升',
          description: 'core-01 · critical',
          priority: 'P1',
          status: 'firing',
          created_at: '2026-12-24T02:00:00Z',
          link: '/obs?tab=alerts',
          read: false,
        },
      ],
    })
    vi.spyOn(api, 'post').mockImplementationOnce(async (path: string) => {
      events.push(`read:${path}`)
      return { item_id: 'alert:77', read: true }
    })
    assignSpy.mockImplementation((url: string) => {
      events.push(`nav:${url}`)
    })

    const wrapper = mount(MyInboxDrawer, { props: { open: true } })
    await flushPromises()
    await wrapper.get('[data-testid="inbox-jump-alert:77"]').trigger('click')
    await flushPromises()

    expect(events).toEqual([
      'read:/itsm/inbox/alert%3A77/read',
      'nav:http://obs.localhost:8185/?tab=monitor-collab&view=alerts&alert=77',
    ])
    wrapper.unmount()
  })
})
