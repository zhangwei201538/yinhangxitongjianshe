import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { nextTick } from 'vue'
import GlobalCommandPalette from '@/components/GlobalCommandPalette.vue'
import MyInboxDrawer from '@/components/MyInboxDrawer.vue'
import { buildSubsystemUrlWithContext, parseContextFromQuery } from '@/config/subsystems'
import { useAppContextStore } from '@/stores/appContext'
import * as bankPlatform from '@/api/bankPlatform'
import { api } from '@/api/client'
import * as itsmApi from '@/api/itsm'

function stubAssign() {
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

describe('A-13 subsystem context propagation', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    if (typeof localStorage !== 'undefined') localStorage.clear()
  })

  it('builds safe context URLs and strips unsafe redirects or invalid values', () => {
    const envMap = {
      VITE_AUDIT_URL: 'http://audit.localhost:8183',
      VITE_OBS_URL: 'http://obs.localhost:8185',
    }
    expect(buildSubsystemUrlWithContext('release-audit', {}, envMap)).toBe('http://audit.localhost:8183')
    expect(buildSubsystemUrlWithContext('release-audit', { app: 'CBS', env: 'all' }, envMap)).toBe(
      'http://audit.localhost:8183?app=CBS',
    )
    expect(buildSubsystemUrlWithContext('obs', { app: 'PCC', env: 'prod', path: '/?tab=incident' }, envMap)).toBe(
      'http://obs.localhost:8185/?tab=incident&app=PCC&env=prod',
    )
    expect(
      buildSubsystemUrlWithContext('obs', { app: '<bad>', env: 'invalid', path: '//evil.example/x' }, envMap),
    ).toBe('http://obs.localhost:8185')
  })

  it('parses and restores authorized app & env context from query string', async () => {
    expect(parseContextFromQuery({ app: 'CORE-01', env: 'PREPROD' })).toEqual({
      appCode: 'CORE-01',
      env: 'preprod',
    })
    expect(parseContextFromQuery({ app: 'bad app!', env: 'staging' })).toEqual({
      appCode: undefined,
      env: undefined,
    })

    vi.spyOn(bankPlatform, 'listMyApps').mockResolvedValue([
      {
        id: 7,
        code: 'CORE-01',
        name: '核心账务',
        department: '核心部',
        tier: 'tier1',
        owner_user_id: 1,
        owner_username: 'admin',
        status: 'active',
        description: '',
        dev_registry: '',
        preprod_registry: '',
        prod_registry: '',
        architecture_type: 'mermaid',
        architecture_mermaid: '',
        architecture_image_url: '',
        created_by: 'admin',
        created_at: null,
        updated_at: null,
      },
    ])

    const store = useAppContextStore()
    store.restoreContextFromQuery({ app: 'CORE-01', env: 'prod' })
    expect(store.selectedEnv).toBe('prod')
    await store.refreshApps()
    expect(store.selectedAppId).toBe(7)
    expect(store.selectedApp?.code).toBe('CORE-01')

    // Unauthorized app code must not select a missing app
    store.selectApp(null)
    store.restoreContextFromQuery({ app: 'UNAUTH-99', env: 'dev' })
    await store.refreshApps()
    expect(store.selectedAppId).toBeNull()
  })
})

describe('A-13 GlobalCommandPalette', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  it('toggles via Ctrl+K / Cmd+K and filters/navigates with keyboard', async () => {
    const assignSpy = stubAssign()
    const wrapper = mount(GlobalCommandPalette, {
      props: {
        open: false,
        extraItems: [
          {
            id: 'cr-42',
            kind: 'cr',
            title: 'CR-2026-0042 核心账务升级',
            subtitle: '重大变更',
            keywords: 'CR-2026-0042 CBS',
            subsystem: 'release-audit',
            appCode: 'CBS',
            env: 'prod',
            path: '/?tab=itsm',
          },
        ],
      },
    })

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true }))
    expect(wrapper.emitted('update:open')?.[0]).toEqual([true])

    await wrapper.setProps({ open: true })
    await nextTick()
    const input = wrapper.get('[data-testid="cmdk-input"]')
    await input.setValue('CR-2026-0042')
    await input.trigger('keydown', { key: 'ArrowDown' })
    await input.trigger('keydown', { key: 'Enter' })

    expect(wrapper.emitted('select')?.[0]).toMatchObject([{ id: 'cr-42' }])
    expect(assignSpy).toHaveBeenCalledWith('http://audit.localhost:8183/?tab=itsm&app=CBS&env=prod')

    await input.trigger('keydown', { key: 'Escape' })
    expect(wrapper.emitted('update:open')?.slice(-1)[0]).toEqual([false])
    wrapper.unmount()
  })
})

describe('A-13 / A-22 MyInboxDrawer & backend inbox DTO adapter', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.restoreAllMocks()
  })

  it('maps real backend /itsm/inbox items including dual_control, unknown priority, and safe links', async () => {
    const getSpy = vi.spyOn(api, 'get').mockResolvedValueOnce({
      generated_at: '2026-12-19T09:00:00Z',
      user: 'admin',
      counts: { changes: 1, permissions: 0, releases: 0, alerts: 1, incidents: 0, dual_control: 1, total: 3 },
      items: [
        {
          id: 'change-approval:1',
          type: 'change_approval',
          source: 'itsm',
          entity_id: 42,
          approval_id: 1,
          title: '核心账务升级变更单',
          description: 'CR-2026-0042 · major · 核心系统',
          priority: 'P1',
          status: 'pending',
          created_at: '2026-12-19T08:30:00Z',
          link: '/release-audit?tab=itsm&cr=CR-2026-0042',
          actions: ['approve', 'reject'],
        },
        {
          id: 'dual-control:9',
          type: 'dual_control',
          source: 'aam',
          entity_id: 9,
          title: '双人复核请求',
          description: 'prod-core-db-01',
          priority: 'UNKNOWN_LEVEL',
          status: 'pending',
          created_at: '2026-12-19T08:40:00Z',
          link: '/aam?tab=access',
          actions: ['review'],
        },
        {
          id: 'alert:7',
          type: 'alert',
          source: 'alerting',
          entity_id: 7,
          title: 'CPU 过高告警',
          description: 'node-01 · critical',
          priority: 'P2',
          status: 'firing',
          created_at: '2026-12-19T08:50:00Z',
          link: '/obs?tab=alerts',
          actions: ['claim'],
        },
      ],
    })

    const res = await itsmApi.fetchUnifiedInbox()
    expect(getSpy).toHaveBeenCalledWith('/itsm/inbox', { timeoutMs: 6000 })
    expect(res.source).toBe('live')
    expect(res.unread_count).toBe(3)
    expect(res.items[0]).toMatchObject({
      category: 'approval',
      subsystem: 'itsm',
      target_path: '/?tab=changes&cr=CR-2026-0042',
      resource_id: '42',
      priority: 'P1',
      read: false,
    })
    expect(res.items[1]).toMatchObject({
      category: 'dual_control',
      subsystem: 'aam',
      target_path: '/?tab=access',
      resource_id: '9',
      priority: 'normal',
      read: false,
    })
    expect(res.items[2]).toMatchObject({
      category: 'incident',
      subsystem: 'obs',
      target_path: '/?tab=monitor-collab&view=alerts&alert=7',
      resource_id: '7',
      priority: 'P2',
      read: false,
    })

    getSpy.mockRejectedValueOnce(new Error('503 unavailable'))
    const errRes = await itsmApi.fetchUnifiedInbox()
    expect(errRes.source).toBe('unavailable')
    expect(errRes.items).toEqual([])
    expect(errRes.unread_count).toBe(0)
  })

  it('filters mapped categories, updates tab counts, navigates safely, and shows empty unavailable banner', async () => {
    const assignSpy = stubAssign()
    vi.spyOn(itsmApi, 'fetchUnifiedInbox').mockResolvedValueOnce({
      unread_count: 3,
      source: 'live',
      items: [
        {
          id: 'change-approval:1',
          category: 'approval',
          title: 'CR 审批',
          subtitle: 'CR-42',
          priority: 'P1',
          subsystem: 'release-audit',
          target_path: '/?tab=itsm&cr=CR-42',
          resource_id: '42',
          created_at: '2026-12-19T08:30:00Z',
          read: false,
        },
        {
          id: 'dual-control:9',
          category: 'dual_control',
          title: '双人复核',
          subtitle: 'prod-db',
          priority: 'normal',
          subsystem: 'aam',
          target_path: '/?tab=access',
          resource_id: '9',
          created_at: '2026-12-19T08:40:00Z',
          read: false,
        },
        {
          id: 'alert:7',
          category: 'incident',
          title: '告警认领',
          subtitle: 'node-01',
          priority: 'P2',
          subsystem: 'obs',
          target_path: '/?tab=alerts',
          resource_id: '7',
          created_at: '2026-12-19T08:50:00Z',
          read: false,
        },
      ],
    })

    const wrapper = mount(MyInboxDrawer, { props: { open: false } })
    await wrapper.setProps({ open: true })
    await flushPromises()

    expect(wrapper.find('[data-testid="inbox-fallback-banner"]').exists()).toBe(false)
    expect(wrapper.emitted('unread-change')?.[0]).toEqual([3])
    expect(wrapper.get('[data-testid="inbox-tab-all"]').text()).toContain('3')
    expect(wrapper.get('[data-testid="inbox-tab-approval"]').text()).toContain('1')
    expect(wrapper.get('[data-testid="inbox-tab-dual_control"]').text()).toContain('1')
    expect(wrapper.get('[data-testid="inbox-tab-incident"]').text()).toContain('1')

    vi.spyOn(api, 'post').mockResolvedValueOnce({ item_id: 'dual-control:9', read: true })
    await wrapper.get('[data-testid="inbox-tab-dual_control"]').trigger('click')
    expect(wrapper.findAll('.inbox-item')).toHaveLength(1)
    expect(wrapper.text()).toContain('双人复核')
    await wrapper.get('[data-testid="inbox-jump-dual-control:9"]').trigger('click')
    await flushPromises()
    expect(assignSpy).toHaveBeenCalledWith('http://aam.localhost:8181/?tab=access')
    expect(wrapper.emitted('close')).toHaveLength(1)
    expect(wrapper.find('[data-testid="mobile-action-bar"]').exists()).toBe(true)

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    expect(wrapper.emitted('close')).toHaveLength(2)

    vi.spyOn(itsmApi, 'fetchUnifiedInbox').mockResolvedValueOnce({
      unread_count: 0,
      source: 'unavailable',
      message: '未接入：/api/v1/itsm/inbox 暂不可用',
      items: [],
    })
    const emptyWrapper = mount(MyInboxDrawer, { props: { open: true } })
    await flushPromises()
    expect(emptyWrapper.get('[data-testid="inbox-fallback-banner"]').text()).toContain('未接入')
    expect(emptyWrapper.text()).toContain('暂无待办')
  })
})
