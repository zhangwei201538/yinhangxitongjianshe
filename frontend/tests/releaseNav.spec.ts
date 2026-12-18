// @vitest-environment happy-dom
import { describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { flushPromises, mount } from '@vue/test-utils'
import { GOVERNANCE_NAV, INFRA_SUBTABS, TOP_DOMAINS } from '@/navigation'
import { safeNextPath } from '@/utils/auth'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import AppPicker from '@/components/shared/AppPicker.vue'
import EnvSwitch from '@/components/shared/EnvSwitch.vue'
import DevReleaseHubView from '@/views/DevReleaseHubView.vue'
import LoginView from '@/views/LoginView.vue'
import * as bankApi from '@/api/bankPlatform'

vi.mock('vue-router', async (importOriginal) => {
  const actual = await importOriginal<typeof import('vue-router')>()
  return {
    ...actual,
    useRoute: () => ({ query: {} }),
    useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  }
})

describe('unified navigation single source of truth & legacy redirects', () => {
  it('defines all 8 top domains, governance entry, and role-gated infrastructure subtabs', () => {
    expect(TOP_DOMAINS.map((d) => d.to)).toEqual([
      '/dashboard',
      '/apps',
      '/dev-release',
      '/registries',
      '/monitor-collab',
      '/cmdb',
      '/wiki',
      '/packages',
    ])
    expect(GOVERNANCE_NAV.to).toBe('/governance')
    expect(GOVERNANCE_NAV.minRole).toBe('operator')
    expect(INFRA_SUBTABS.find((t) => t.id === 'ssh')?.minRole).toBe('operator')
    expect(INFRA_SUBTABS.find((t) => t.id === 'cmdb')?.minRole).toBe('viewer')
    expect(TOP_DOMAINS.flatMap((d) => d.matchPrefixes)).not.toContain('/collaborations')
  })

  it('AppPicker and EnvSwitch share appContext state and DevReleaseHubView exposes folded legacy tools tab', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const appContext = useAppContextStore()
    appContext.authorizedApps = [
      {
        id: 101,
        code: 'core-ledger',
        name: '核心账务系统',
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
      {
        id: 102,
        code: 'pay-gw',
        name: '统一支付网关',
        department: '支付部',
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
    ]

    const picker = mount(AppPicker, { props: { mode: 'rail' }, global: { plugins: [pinia] } })
    await picker.get('[data-testid="app-rail-search"]').setValue('支付')
    expect(picker.find('[data-testid="app-rail-item-102"]').exists()).toBe(true)
    expect(picker.find('[data-testid="app-rail-item-101"]').exists()).toBe(false)
    await picker.get('[data-testid="app-rail-item-102"]').trigger('click')
    expect(appContext.selectedAppId).toBe(102)
    picker.unmount()

    const envSwitch = mount(EnvSwitch, { global: { plugins: [pinia] } })
    expect(envSwitch.find('[data-testid="env-switch-all"]').exists()).toBe(true)
    await envSwitch.get('[data-testid="env-switch-prod"]').trigger('click')
    expect(appContext.selectedEnv).toBe('prod')
    envSwitch.unmount()

    vi.spyOn(bankApi, 'listRegistryImages').mockResolvedValue([])
    vi.spyOn(bankApi, 'listReleaseBundles').mockResolvedValue([])
    vi.spyOn(bankApi, 'listPipelineRuns').mockResolvedValue([])
    const hub = mount(DevReleaseHubView, {
      global: {
        plugins: [pinia],
        stubs: {
          VariableManagerPanel: true,
          VisualPipelineBuilder: true,
          AiReleaseAuditPanel: true,
          ReleaseKnowledgePanel: true,
          LegacyReleaseToolsPanel: { template: '<div data-testid="legacy-tools-stub">旧版，迁移完成后移除</div>' },
        },
      },
    })
    await flushPromises()
    expect(hub.find('[data-testid="legacy-tools-stub"]').exists()).toBe(false)
    await hub.get('[data-testid="hub-tab-legacy"]').trigger('click')
    expect(hub.find('[data-testid="legacy-tools-stub"]').exists()).toBe(true)
    expect(hub.text()).toContain('旧版，迁移完成后移除')
    hub.unmount()
  })
})

describe('safeNextPath', () => {
  it('allows same-origin paths and rejects scheme-relative or backslash tricks', () => {
    expect(safeNextPath('/release-audit/assets?category=kafka')).toBe('/release-audit/assets?category=kafka')
    expect(safeNextPath('//evil.example/steal')).toBe('/dashboard')
    expect(safeNextPath('/\\evil.example')).toBe('/dashboard')
    expect(safeNextPath('https://evil.example')).toBe('/dashboard')
    expect(safeNextPath(null)).toBe('/dashboard')
  })
})

describe('LoginView AAM entry', () => {
  it('hides local password form and shows AAM login when AAM is required', async () => {
    setActivePinia(createPinia())
    const auth = useAuthStore()
    auth.aamEnabled = true
    auth.aamRequired = true
    auth.localLoginEnabled = false
    auth.aamProviderName = '集团 AAM'
    const wrapper = mount(LoginView)
    await wrapper.vm.$nextTick()
    expect(wrapper.get('[data-testid="aam-login"]').text()).toContain('集团 AAM')
    expect(wrapper.find('#login-username').exists()).toBe(false)
    expect(wrapper.text()).toContain('本地口令登录已停用')
    wrapper.unmount()
  })

  it('keeps local login and offers AAM as an optional alternative', async () => {
    setActivePinia(createPinia())
    const auth = useAuthStore()
    auth.aamEnabled = true
    auth.aamRequired = false
    auth.localLoginEnabled = true
    const wrapper = mount(LoginView)
    await wrapper.vm.$nextTick()
    expect(wrapper.find('#login-username').exists()).toBe(true)
    expect(wrapper.find('[data-testid="aam-login"]').exists()).toBe(true)
    wrapper.unmount()
  })
})
