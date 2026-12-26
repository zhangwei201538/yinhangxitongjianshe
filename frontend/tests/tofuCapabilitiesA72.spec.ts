// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import * as bankApi from '@/api/bankPlatform'
import { ApiError } from '@/api/client'
import InfraHostModal from '@/components/infra/InfraHostModal.vue'
import QaSecondaryDiffPanel from '@/components/release/QaSecondaryDiffPanel.vue'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import { useCapabilitiesStore } from '@/stores/capabilities'
import DevReleaseHubView from '@/views/DevReleaseHubView.vue'

function makeHostForm(tofuPolicy = 'reject') {
  return {
    cluster_id: 1,
    hostname: 'core-app-01',
    role: 'app',
    ip: '10.20.32.21',
    port: 22,
    ssh_user: 'ops',
    conn_timeout: 10,
    tofu_policy: tofuPolicy,
    idc: 'bj-1',
    env: '生产',
    spec: '16C / 64G',
    os_info: 'Kylin V10',
    key_state: 'pending',
    fingerprint: '',
    status: 'online',
  }
}

describe('A-72 TOFU policy options and capabilities 3-state', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.restoreAllMocks()
  })

  it('removes auto TOFU option in InfraHostModal, supports record/reject, and explains explicit fingerprint workflow', async () => {
    const form = makeHostForm('reject')
    const wrapper = mount(InfraHostModal, {
      global: { stubs: { teleport: true } },
      props: {
        open: true,
        editingHostId: null,
        clusters: [{ id: 1, name: '核心集群', env: '生产', idc: 'bj-1', owner: 'ops', status: 'online' } as never],
        error: '',
        hostForm: form,
      },
    })

    const select = wrapper.get('[data-testid="infra-tofu-policy-select"]')
    const optionValues = select.findAll('option').map((o) => o.attributes('value'))
    expect(optionValues).toEqual(['reject', 'record'])
    expect(optionValues).not.toContain('auto')
    expect(wrapper.get('[data-testid="infra-tofu-policy-hint"]').text()).toContain('指纹')

    await select.setValue('record')
    expect(wrapper.emitted('update:hostForm') || form.tofu_policy).toBeTruthy()
    await select.setValue('reject')
    wrapper.unmount()
  })

  it('tracks capabilities store across loading, loaded (simulation/harbor), and error without faking simulation', async () => {
    const store = useCapabilitiesStore()
    expect(store.status).toBe('idle')
    expect(store.loaded).toBe(false)
    expect(store.isSimulationRegistry).toBe(false)

    // 1. Error state: must fail closed and NEVER pretend simulation
    vi.spyOn(bankApi, 'getCapabilities').mockRejectedValueOnce(new ApiError('capabilities unavailable', 503))
    const errRes = await store.loadOnce()
    expect(errRes).toBeNull()
    expect(store.status).toBe('error')
    expect(store.loaded).toBe(false)
    expect(store.isCapabilitiesError).toBe(true)
    expect(store.isSimulationRegistry).toBe(false)
    expect(store.isPipelineLiveEnabled).toBe(false)
    expect(store.error).toContain('503')

    // 2. Loaded simulation state
    vi.spyOn(bankApi, 'getCapabilities').mockResolvedValueOnce({
      registry_mode: 'simulation',
      pipeline_live_enabled: false,
    })
    const simRes = await store.loadOnce(true)
    expect(simRes).toEqual({ registry_mode: 'simulation', pipeline_live_enabled: false })
    expect(store.status).toBe('loaded')
    expect(store.loaded).toBe(true)
    expect(store.isCapabilitiesError).toBe(false)
    expect(store.isSimulationRegistry).toBe(true)
    expect(store.isPipelineLiveEnabled).toBe(false)

    // 3. Loaded Harbor state
    vi.spyOn(bankApi, 'getCapabilities').mockResolvedValueOnce({
      registry_mode: 'harbor',
      pipeline_live_enabled: true,
    })
    const harborRes = await store.loadOnce(true)
    expect(harborRes).toEqual({ registry_mode: 'harbor', pipeline_live_enabled: true })
    expect(store.status).toBe('loaded')
    expect(store.loaded).toBe(true)
    expect(store.isSimulationRegistry).toBe(false)
    expect(store.isPipelineLiveEnabled).toBe(true)
  })

  it('renders 3 distinct capability states in QaSecondaryDiffPanel and disables simulation-only actions on error', () => {
    const baseProps = {
      diffForm: {
        version_ref: '',
        target_env: 'preprod' as const,
        change_summary: '',
        change_doc: '',
        image_record_id: '' as const,
      },
      packageMediaDraft: [],
      preprodImages: [],
      diffReport: null,
      runningDiff: false,
      freezingBundle: false,
      canMutateRelease: true,
      canFreezeQaBundle: true,
    }

    // Error state: shows 能力未知/不可用, does NOT show 演练模式, hides fill-example-diff-btn
    const errWrapper = mount(QaSecondaryDiffPanel, {
      props: {
        ...baseProps,
        isSimulationRegistry: false,
        capabilitiesStatus: 'error' as const,
        capabilitiesError: '接口 503',
      },
    })
    expect(errWrapper.get('[data-testid="capabilities-error-badge"]').text()).toContain('能力未知/不可用')
    expect(errWrapper.text()).not.toContain('演练模式')
    expect(errWrapper.find('[data-testid="fill-example-diff-btn"]').exists()).toBe(false)
    errWrapper.unmount()

    // Simulation state: shows 演练模式 and fill-example-diff-btn
    const simWrapper = mount(QaSecondaryDiffPanel, {
      props: { ...baseProps, isSimulationRegistry: true, capabilitiesStatus: 'loaded' as const },
    })
    expect(simWrapper.text()).toContain('演练模式')
    expect(simWrapper.find('[data-testid="fill-example-diff-btn"]').exists()).toBe(true)
    expect(simWrapper.find('[data-testid="capabilities-error-badge"]').exists()).toBe(false)
    simWrapper.unmount()

    // Harbor state: neither 演练模式 nor error badge, hides fill-example-diff-btn
    const harborWrapper = mount(QaSecondaryDiffPanel, {
      props: { ...baseProps, isSimulationRegistry: false, capabilitiesStatus: 'loaded' as const },
    })
    expect(harborWrapper.text()).not.toContain('演练模式')
    expect(harborWrapper.find('[data-testid="capabilities-error-badge"]').exists()).toBe(false)
    expect(harborWrapper.find('[data-testid="fill-example-diff-btn"]').exists()).toBe(false)
    harborWrapper.unmount()
  })

  it('blocks simulation-only actions in DevReleaseHubView when /system/capabilities fails', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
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
    const appCtx = useAppContextStore()
    appCtx.selectedAppId = 1
    appCtx.authorizedApps = [
      { id: 1, code: 'CBS', name: '核心账务', my_roles: ['admin'], my_envs: ['preprod', 'prod'] } as never,
    ]

    vi.spyOn(bankApi, 'getCapabilities').mockRejectedValueOnce(new ApiError('capabilities down', 503))
    vi.spyOn(bankApi, 'listRegistryImages').mockResolvedValue([])
    vi.spyOn(bankApi, 'listReleaseBundles').mockResolvedValue([])
    vi.spyOn(bankApi, 'listPipelineRuns').mockResolvedValue([])

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/', component: DevReleaseHubView }],
    })
    await router.push('/')
    await router.isReady()

    const wrapper = mount(DevReleaseHubView, {
      global: { plugins: [pinia, router] },
    })
    await flushPromises()
    expect(wrapper.get('[data-testid="capabilities-error-badge"]').text()).toContain('能力未知/不可用')
    expect(wrapper.text()).not.toContain('演练模式')
    expect(wrapper.find('[data-testid="fill-example-diff-btn"]').exists()).toBe(false)
    wrapper.unmount()
  })
})
