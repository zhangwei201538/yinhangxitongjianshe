import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { nextTick } from 'vue'
import GlobalCommandPalette from '@/components/GlobalCommandPalette.vue'
import MyInboxDrawer from '@/components/MyInboxDrawer.vue'
import { buildSubsystemUrlWithContext, parseContextFromQuery } from '@/config/subsystems'
import { useAppContextStore } from '@/stores/appContext'
import * as bankPlatform from '@/api/bankPlatform'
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

describe('A-13 MyInboxDrawer', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  it('shows honest fallback banner when backend inbox is unavailable and filters by category', async () => {
    vi.spyOn(itsmApi, 'fetchUnifiedInbox').mockResolvedValue({
      unread_count: 3,
      source: 'mock_fallback',
      message: '未接入：/api/v1/itsm/inbox 暂不可用',
      items: itsmApi.FALLBACK_INBOX_ITEMS.map((item) => ({ ...item })),
    })

    const wrapper = mount(MyInboxDrawer, { props: { open: false } })
    await wrapper.setProps({ open: true })
    await flushPromises()

    expect(wrapper.get('[data-testid="inbox-fallback-banner"]').text()).toContain('未接入')
    expect(wrapper.emitted('unread-change')?.[0]).toEqual([3])

    await wrapper.get('[data-testid="inbox-tab-dual_control"]').trigger('click')
    expect(wrapper.findAll('.inbox-item')).toHaveLength(1)
    expect(wrapper.text()).toContain('双人复核')
    expect(wrapper.find('[data-testid="mobile-action-bar"]').exists()).toBe(true)

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    expect(wrapper.emitted('close')).toHaveLength(1)
  })
})
