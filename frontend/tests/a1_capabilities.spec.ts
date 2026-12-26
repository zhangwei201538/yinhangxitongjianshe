// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import * as bankApi from '@/api/bankPlatform'
import { api } from '@/api/client'
import ReleaseBundleViewer from '@/components/release/ReleaseBundleViewer.vue'
import VisualPipelineBuilder from '@/components/VisualPipelineBuilder.vue'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import { useCapabilitiesStore } from '@/stores/capabilities'
import DevReleaseHubView from '@/views/DevReleaseHubView.vue'
import ImageRegistryView from '@/views/ImageRegistryView.vue'
import MonitorCollabView from '@/views/MonitorCollabView.vue'
import ReleaseSettingsView from '@/views/ReleaseSettingsView.vue'

const routes = [
  { path: '/', component: { template: '<div />' } },
  { path: '/:pathMatch(.*)*', component: { template: '<div />' } },
]

const adminUser = {
  id: 1,
  username: 'admin',
  full_name: 'Admin',
  email: 'admin@bank.local',
  role: 'admin' as const,
  is_active: true,
  created_at: null,
  last_login_at: null,
}

describe('A1 Capabilities & Fake Data Removal', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  afterEach(() => {
    document.body.innerHTML = ''
  })

  it('capabilities store loads once and fails closed to error state instead of faking simulation when API fails', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const capSpy = vi.spyOn(bankApi, 'getCapabilities').mockRejectedValueOnce(new Error('404'))
    const store = useCapabilitiesStore()

    const first = await store.loadOnce()
    const second = await store.loadOnce()
    expect(capSpy).toHaveBeenCalledTimes(1)
    expect(first).toBeNull()
    expect(second).toBeNull()
    expect(store.status).toBe('error')
    expect(store.loaded).toBe(false)
    expect(store.isCapabilitiesError).toBe(true)
    expect(store.isSimulationRegistry).toBe(false)
    expect(store.isPipelineLiveEnabled).toBe(false)
  })

  it('ImageRegistryView toggles simulation digest tools by capabilities and renders 3-state consistency + unconfigured badges', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = adminUser
    const appContext = useAppContextStore()
    appContext.selectedAppId = 101
    const capStore = useCapabilitiesStore()
    capStore.setCapabilities({ registry_mode: 'simulation', pipeline_live_enabled: false })

    const digestOk = 'sha256:' + 'a'.repeat(64)
    const digestMismatch = 'sha256:' + 'b'.repeat(64)

    vi.spyOn(bankApi, 'getAppDetail').mockResolvedValue({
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
      preprod_registry: 'harbor-pre.bank.internal/core-ledger',
      prod_registry: '',
      architecture_type: 'mermaid',
      architecture_mermaid: '',
      architecture_image_url: '',
      created_by: 'admin',
      created_at: null,
      updated_at: null,
      my_roles: ['admin'],
      my_envs: ['dev', 'preprod', 'prod'],
    })
    vi.spyOn(bankApi, 'listRegistryImages').mockResolvedValue([
      {
        id: 1,
        app_id: 101,
        env: 'dev',
        registry_url: '',
        image_name: 'core-ledger',
        image_tag: 'v1.0',
        image_digest: digestOk,
        git_commit: '',
        source_image_id: null,
        promoted_from_env: '',
        mode: 'simulation',
        created_by: 'admin',
        created_at: null,
      },
      {
        id: 2,
        app_id: 101,
        env: 'preprod',
        registry_url: '',
        image_name: 'core-ledger',
        image_tag: 'v1.0',
        image_digest: digestMismatch,
        git_commit: '',
        source_image_id: 1,
        promoted_from_env: 'dev',
        created_by: 'admin',
        created_at: null,
      },
    ])
    vi.spyOn(bankApi, 'listImagePromotions').mockResolvedValue([
      {
        id: 11,
        app_id: 101,
        source_image_id: 1,
        target_image_id: 2,
        source_env: 'dev',
        target_env: 'preprod',
        image_digest: digestOk,
        bundle_id: null,
        mode: 'simulation',
        promoted_by: 'admin',
        created_at: null,
      },
      {
        id: 12,
        app_id: 101,
        source_image_id: 999,
        target_image_id: 2,
        source_env: 'dev',
        target_env: 'preprod',
        image_digest: digestOk,
        bundle_id: null,
        mode: 'harbor',
        promoted_by: 'admin',
        created_at: null,
      },
    ])

    const memRouter = createRouter({ history: createMemoryHistory(), routes })
    const wrapper = mount(ImageRegistryView, {
      attachTo: document.body,
      global: { plugins: [pinia, memRouter] },
    })
    await flushPromises()

    expect(wrapper.text()).toContain('未配置')
    expect(wrapper.text()).not.toContain('sim://')
    expect(wrapper.find('[data-testid="config-dev-registry-btn"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('演练')
    expect(wrapper.text()).toContain('异常')
    expect(wrapper.text()).toContain('无法校验')

    await wrapper.get('[data-testid="register-dev-image-btn"]').trigger('click')
    await flushPromises()
    expect(document.body.querySelector('[data-testid="generate-sim-digest-btn"]')).not.toBeNull()
    const digestInput = document.body.querySelector<HTMLInputElement>('[data-testid="dev-image-digest-input"]')
    expect(digestInput?.value).toBe('')

    capStore.setCapabilities({ registry_mode: 'harbor', pipeline_live_enabled: true })
    await flushPromises()
    expect(document.body.querySelector('[data-testid="generate-sim-digest-btn"]')).toBeNull()

    wrapper.unmount()
  })

  it('DevReleaseHubView and ReleaseBundleViewer render 3-state integrity, missing qa verdict, and simulation-only example button', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = adminUser
    const appContext = useAppContextStore()
    appContext.selectedAppId = 101
    const capStore = useCapabilitiesStore()
    capStore.setCapabilities({ registry_mode: 'simulation', pipeline_live_enabled: false })

    vi.spyOn(bankApi, 'listRegistryImages').mockResolvedValue([])
    vi.spyOn(bankApi, 'listReleaseBundles').mockResolvedValue([])
    vi.spyOn(bankApi, 'listPipelineRuns').mockResolvedValue([])

    const memRouter = createRouter({ history: createMemoryHistory(), routes })
    const hub = mount(DevReleaseHubView, {
      global: {
        plugins: [pinia, memRouter],
        stubs: {
          VariableManagerPanel: true,
          VisualPipelineBuilder: true,
          AiReleaseAuditPanel: true,
          ReleaseKnowledgePanel: true,
          StandardPipelinesPanel: true,
        },
      },
    })
    await flushPromises()

    expect(hub.find('[data-testid="fill-example-diff-btn"]').exists()).toBe(true)
    capStore.setCapabilities({ registry_mode: 'harbor' })
    await flushPromises()
    expect(hub.find('[data-testid="fill-example-diff-btn"]').exists()).toBe(false)
    hub.unmount()

    const bundleViewer = mount(ReleaseBundleViewer, {
      props: {
        bundleMode: 'bundles',
        bundles: [
          {
            id: 1,
            app_id: 101,
            version_ref: 'v1.0.0',
            image_record_id: 1,
            image_digest: 'sha256:abc',
            change_summary: '测试',
            change_doc: '',
            bundle_sha256: 'hash1',
            qa_signed_by: 'qa1',
            qa_signed_at: null,
            status: 'frozen',
            mode: 'simulation',
            created_at: null,
            integrity_valid: undefined,
            change_content: { change_summary: '无比对' },
          },
        ],
        pipelineRuns: [],
        selectedBundle: {
          id: 1,
          app_id: 101,
          version_ref: 'v1.0.0',
          image_record_id: 1,
          image_digest: 'sha256:abc',
          change_summary: '测试',
          change_doc: '',
          bundle_sha256: 'hash1',
          qa_signed_by: 'qa1',
          qa_signed_at: null,
          status: 'frozen',
          mode: 'simulation',
          created_at: null,
          integrity_valid: undefined,
          change_content: { change_summary: '无比对' },
        },
        loadingBundles: false,
      },
      global: { plugins: [pinia] },
    })

    expect(bundleViewer.text()).toContain('未校验')
    expect(bundleViewer.text()).toContain('未执行比对')
    expect(bundleViewer.text()).toContain('演练')
    bundleViewer.unmount()
  })

  it('VisualPipelineBuilder hides live mode when pipeline_live_enabled is false and requires non-empty rollback reason', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = adminUser
    const capStore = useCapabilitiesStore()
    capStore.setCapabilities({ registry_mode: 'simulation', pipeline_live_enabled: false })

    vi.spyOn(bankApi, 'getPipelineTemplates').mockResolvedValue({ templates: [], step_catalog: [] })
    vi.spyOn(bankApi, 'listPipelines').mockResolvedValue([])
    vi.spyOn(bankApi, 'listPipelineRuns').mockResolvedValue([
      {
        id: 10,
        pipeline_id: 1,
        app_id: 101,
        version_ref: 'v1.0',
        status: 'succeeded',
        execution_mode: 'simulation',
        triggered_by: 'admin',
        qa_signed_by: 'qa1',
        ops_approved_by: 'ops1',
        dev_image_id: null,
        preprod_image_id: null,
        prod_image_id: null,
        bundle_id: null,
        announcement_id: null,
        change_summary: '',
        started_at: null,
        finished_at: null,
      },
    ])
    vi.spyOn(bankApi, 'getPipelineRunDetail').mockResolvedValue({
      id: 10,
      pipeline_id: 1,
      app_id: 101,
      version_ref: 'v1.0',
      status: 'succeeded',
      execution_mode: 'simulation',
      triggered_by: 'admin',
      qa_signed_by: 'qa1',
      ops_approved_by: 'ops1',
      dev_image_id: null,
      preprod_image_id: null,
      prod_image_id: null,
      bundle_id: null,
      announcement_id: null,
      change_summary: '',
      started_at: null,
      finished_at: null,
      steps: [],
    })

    const wrapper = mount(VisualPipelineBuilder, {
      attachTo: document.body,
      props: { appId: 101 },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    expect(wrapper.find('[data-testid="mode-live"]').exists()).toBe(false)
    await wrapper.get('[data-testid="rollback-run-btn"]').trigger('click')
    await flushPromises()
    const confirmBtn = Array.from(document.body.querySelectorAll<HTMLButtonElement>('button')).find((b) =>
      b.textContent?.includes('确认执行'),
    )
    expect(confirmBtn?.disabled).toBe(true)

    capStore.setCapabilities({ pipeline_live_enabled: true })
    await flushPromises()
    expect(wrapper.find('[data-testid="mode-live"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('MonitorCollabView uses listAppMembers without hardcoded names and ReleaseSettingsView keeps endpoints empty', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const appContext = useAppContextStore()
    appContext.selectedAppId = 101

    const membersSpy = vi.spyOn(bankApi, 'listAppMembers').mockResolvedValue([])
    vi.spyOn(api, 'get').mockResolvedValue([])
    vi.spyOn(bankApi, 'listCollaborations').mockResolvedValue([
      {
        id: 1,
        app_id: 101,
        app_code: 'core-ledger',
        app_name: '核心账务',
        alert_event_id: null,
        title: '告警协同测试',
        severity: 'warning',
        status: 'open',
        summary: '测试',
        assignee_user_id: null,
        assignee_username: '',
        created_by: 'admin',
        promoted_wiki_id: null,
        comment_count: 0,
        created_at: null,
        updated_at: null,
      },
    ])
    vi.spyOn(bankApi, 'getCollaboration').mockResolvedValue({
      id: 1,
      app_id: 101,
      app_code: 'core-ledger',
      app_name: '核心账务',
      alert_event_id: null,
      title: '告警协同测试',
      severity: 'warning',
      status: 'open',
      summary: '测试',
      assignee_user_id: null,
      assignee_username: '',
      created_by: 'admin',
      promoted_wiki_id: null,
      comment_count: 0,
      created_at: null,
      updated_at: null,
      comments: [],
    })

    const memRouter = createRouter({ history: createMemoryHistory(), routes })
    const collab = mount(MonitorCollabView, {
      global: {
        plugins: [pinia, memRouter],
        stubs: { ObservabilityView: true, AlertsView: true },
      },
    })
    await flushPromises()
    expect(membersSpy).toHaveBeenCalledWith(101)
    expect(collab.text()).not.toContain('ops_bob')
    expect(collab.text()).not.toContain('dev_alice')
    expect(collab.text()).not.toContain('快捷 @:')
    collab.unmount()

    vi.spyOn(globalThis, 'fetch').mockRejectedValue(new Error('network error'))
    const settings = mount(ReleaseSettingsView, {
      global: { plugins: [pinia] },
    })
    await flushPromises()
    const inputs = settings.findAll('input')
    expect((inputs[0].element as HTMLInputElement).value).toBe('')
    expect((inputs[0].element as HTMLInputElement).placeholder).toBe('填写内网模型服务地址')
    expect((inputs[1].element as HTMLInputElement).value).toBe('')
    settings.unmount()
  })
})
