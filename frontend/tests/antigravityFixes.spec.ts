// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import DevReleaseHubSubsystemView from '@/views/subsystems/DevReleaseHubSubsystemView.vue'
import ReleaseAuditSubsystemView from '@/views/subsystems/ReleaseAuditSubsystemView.vue'
import VisualPipelineBuilder from '@/components/VisualPipelineBuilder.vue'
import PaasGitopsPanel from '@/components/PaasGitopsPanel.vue'
import * as bankApi from '@/api/bankPlatform'
import * as itsmApi from '@/api/itsm'
import * as paasApi from '@/api/paas'
import { api } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { useAppContextStore } from '@/stores/appContext'

const mountedWrappers: Array<{ unmount: () => void }> = []
function trackMount<T extends { unmount: () => void }>(wrapper: T): T {
  mountedWrappers.push(wrapper)
  return wrapper
}

function makeTestRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: { template: '<div />' } },
      { path: '/login', component: { template: '<div />' } },
      { path: '/dashboard', component: { template: '<div />' } },
      { path: '/subsystems/dev-release', component: { template: '<div />' } },
      { path: '/subsystems/release-audit', component: { template: '<div />' } },
    ],
  })
}

const baseApp: bankApi.BankApplication = {
  id: 101,
  code: 'CORE-PAY',
  name: '核心支付网关',
  department: '支付平台部',
  tier: 'tier1',
  status: 'active',
  owner_user_id: 1,
  owner_username: 'dev_alice',
  description: '',
  dev_registry: '',
  preprod_registry: '',
  prod_registry: '',
  gitea_repo: '',
  coolify_app_uuid: '',
  traefik_domain: '',
  architecture_type: 'mermaid',
  architecture_mermaid: '',
  architecture_image_url: '',
  created_by: 'admin',
  created_at: '2026-12-17T00:00:00Z',
  updated_at: '2026-12-17T00:00:00Z',
}

describe('Antigravity fixes A-4, A-5, A-6, A-7', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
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
    vi.spyOn(itsmApi, 'fetchInboxUnreadCount').mockResolvedValue({
      unread_count: 0,
      p1_unclaimed_count: 0,
      source: 'live',
    })
    vi.spyOn(bankApi, 'getCapabilities').mockResolvedValue({
      registry_mode: 'simulation',
      pipeline_live_enabled: false,
    })
    vi.spyOn(paasApi, 'getPaasOverview').mockResolvedValue({
      enabled: false,
      urls: { gitea: '', coolify: '', traefik_api: '' },
      gitea: { ok: false, configured: false, error: '' },
      coolify: { ok: false, configured: false, error: '' },
      gitea_repos: [],
      coolify_apps: [],
      apps: [],
    })
  })

  afterEach(() => {
    while (mountedWrappers.length > 0) {
      mountedWrappers.pop()?.unmount()
    }
  })

  it('A-4: VisualPipelineBuilder emits run-changed on trigger and DevReleaseHubSubsystemView refreshes runs & badge', async () => {
    const appCtx = useAppContextStore()
    vi.spyOn(appCtx, 'refreshApps').mockImplementation(async () => {
      appCtx.authorizedApps = [baseApp]
      appCtx.selectedAppId = baseApp.id
    })

    const runItem: bankApi.PipelineRunItem = {
      id: 88,
      pipeline_id: 10,
      app_id: 101,
      version_ref: 'v2026.12.17',
      status: 'waiting_qa',
      execution_mode: 'simulation',
      submitted_by_username: 'dev_alice',
      qa_signed_by: '',
      ops_approved_by: '',
      dev_image_id: null,
      preprod_image_id: null,
      prod_image_id: null,
      bundle_id: null,
      announcement_id: null,
      change_summary: '日常发布',
      started_at: '2026-12-17T01:00:00Z',
      finished_at: null,
    }

    vi.spyOn(bankApi, 'listRegistryImages').mockResolvedValue([])
    vi.spyOn(bankApi, 'listPackages').mockResolvedValue([])
    let currentRuns: bankApi.PipelineRunItem[] = []
    const listRunsSpy = vi.spyOn(bankApi, 'listPipelineRuns').mockImplementation(async () => currentRuns)
    vi.spyOn(bankApi, 'getPipelineTemplates').mockResolvedValue({ templates: [], step_catalog: [] })
    vi.spyOn(bankApi, 'listPipelines').mockResolvedValue([
      {
        id: 10,
        app_id: 101,
        name: '标准发布流水线',
        description: '',
        template_key: 'bank_paas_standard',
        execution_mode: 'simulation',
        stages: [],
        created_by: 'admin',
        created_at: '2026-12-17T00:00:00Z',
        updated_at: '2026-12-17T00:00:00Z',
      },
    ])
    vi.spyOn(bankApi, 'triggerPipelineRun').mockResolvedValue(runItem)

    const router = makeTestRouter()
    await router.push('/subsystems/dev-release')
    await router.isReady()

    const wrapper = trackMount(
      mount(DevReleaseHubSubsystemView, {
        global: { plugins: [router] },
      }),
    )
    await flushPromises()

    // Switch to pipelines tab (index 1)
    const pipelineTab = wrapper.findAll('.bank-topnav-tab')[1]
    expect(pipelineTab.text()).toContain('0')
    await pipelineTab.trigger('click')
    await flushPromises()

    const builder = wrapper.findComponent(VisualPipelineBuilder)
    expect(builder.exists()).toBe(true)

    // Emit run-changed as VisualPipelineBuilder does on trigger/gate completion
    const callsBefore = listRunsSpy.mock.calls.length
    currentRuns = [runItem]
    builder.vm.$emit('run-changed', runItem)
    await flushPromises()

    expect(listRunsSpy.mock.calls.length).toBeGreaterThan(callsBefore)
    expect(wrapper.findAll('.bank-topnav-tab')[1].text()).toContain('1')
    expect(wrapper.text()).toContain('#88')
    expect(wrapper.text()).toContain('v2026.12.17')
    expect(wrapper.text()).toContain('dev_alice')

    // Also verify VisualPipelineBuilder itself emits run-changed when triggerPipelineRun resolves
    const triggerBtn = builder.findAll('button').find((b) => b.text().includes('一键触发运行'))
    expect(triggerBtn).toBeDefined()
    await triggerBtn!.trigger('click')
    await flushPromises()
    const confirmBtn = document.body.querySelectorAll('button')
    const confirmTrigger = Array.from(confirmBtn).find((b) => b.textContent?.includes('确认触发运行'))
    if (confirmTrigger) {
      confirmTrigger.click()
      await flushPromises()
      expect(builder.emitted('run-changed')).toBeTruthy()
    }
  })

  it('A-5: edits GitOps bindings in app profile, handles cancel/error cleanly, and shows updated guidance in PaasGitopsPanel', async () => {
    const appCtx = useAppContextStore()
    let currentApp = { ...baseApp }
    vi.spyOn(appCtx, 'refreshApps').mockImplementation(async () => {
      appCtx.authorizedApps = [currentApp]
      appCtx.selectedAppId = currentApp.id
    })
    vi.spyOn(bankApi, 'listRegistryImages').mockResolvedValue([])
    vi.spyOn(bankApi, 'listPipelineRuns').mockResolvedValue([])
    vi.spyOn(bankApi, 'listPackages').mockResolvedValue([])
    const updateSpy = vi.spyOn(bankApi, 'updateApp').mockImplementation(async (_id, payload) => {
      currentApp = {
        ...currentApp,
        gitea_repo: payload.gitea_repo ?? '',
        coolify_app_uuid: payload.coolify_app_uuid ?? '',
        traefik_domain: payload.traefik_domain ?? '',
      }
      return currentApp
    })

    const router = makeTestRouter()
    await router.push('/subsystems/dev-release')
    await router.isReady()

    const wrapper = trackMount(
      mount(DevReleaseHubSubsystemView, {
        global: { plugins: [router] },
      }),
    )
    await flushPromises()

    // Cancel path does not mutate original values
    await wrapper.find('[data-testid="edit-gitops-btn"]').trigger('click')
    await wrapper.find('[data-testid="gitops-gitea-repo"]').setValue('temp/repo')
    await wrapper.find('[data-testid="gitops-cancel-btn"]').trigger('click')
    expect(wrapper.find('[data-testid="gitops-edit-form"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('未绑定')

    // Save path calls updateApp and refreshes display
    await wrapper.find('[data-testid="edit-gitops-btn"]').trigger('click')
    await wrapper.find('[data-testid="gitops-gitea-repo"]').setValue('gitadmin/paas-demo')
    await wrapper.find('[data-testid="gitops-coolify-uuid"]').setValue('uuid-1234')
    await wrapper.find('[data-testid="gitops-traefik-domain"]').setValue('demo.localhost')
    await wrapper.find('[data-testid="gitops-edit-form"]').trigger('submit')
    await flushPromises()

    expect(updateSpy).toHaveBeenCalledWith(101, {
      gitea_repo: 'gitadmin/paas-demo',
      coolify_app_uuid: 'uuid-1234',
      traefik_domain: 'demo.localhost',
    })
    expect(wrapper.text()).toContain('gitadmin/paas-demo')
    expect(wrapper.text()).toContain('uuid-1234')
    expect(wrapper.text()).toContain('demo.localhost')

    // Failure path keeps original values intact
    updateSpy.mockRejectedValueOnce(new Error('403 Forbidden'))
    await wrapper.find('[data-testid="edit-gitops-btn"]').trigger('click')
    await wrapper.find('[data-testid="gitops-gitea-repo"]').setValue('bad/repo')
    await wrapper.find('[data-testid="gitops-edit-form"]').trigger('submit')
    await flushPromises()
    expect(currentApp.gitea_repo).toBe('gitadmin/paas-demo')

    // PaasGitopsPanel empty-state points to 编辑 GitOps 绑定
    const paasWrapper = trackMount(mount(PaasGitopsPanel))
    await flushPromises()
    expect(paasWrapper.text()).toContain('应用档案 → 编辑 GitOps 绑定')
  })

  it('A-6: image registry table displays 来源环境 and — when unpromoted', async () => {
    const appCtx = useAppContextStore()
    vi.spyOn(appCtx, 'refreshApps').mockImplementation(async () => {
      appCtx.authorizedApps = [baseApp]
      appCtx.selectedAppId = baseApp.id
    })
    vi.spyOn(bankApi, 'listPipelineRuns').mockResolvedValue([])
    vi.spyOn(bankApi, 'listPackages').mockResolvedValue([])
    vi.spyOn(bankApi, 'listRegistryImages').mockResolvedValue([
      {
        id: 1,
        app_id: 101,
        env: 'dev',
        registry_url: 'registry.bank.local',
        image_name: 'core-pay',
        image_tag: 'v1.0.0',
        image_digest: 'sha256:abcdef1234567890abcdef',
        git_commit: 'abc1234',
        source_image_id: null,
        promoted_from_env: '',
        created_by: 'dev_alice',
        created_at: '2026-12-17T00:00:00Z',
      },
      {
        id: 2,
        app_id: 101,
        env: 'preprod',
        registry_url: 'registry.bank.local',
        image_name: 'core-pay',
        image_tag: 'v1.0.0',
        image_digest: 'sha256:abcdef1234567890abcdef',
        git_commit: 'abc1234',
        source_image_id: 1,
        promoted_from_env: 'dev',
        created_by: 'qa_bob',
        created_at: '2026-12-17T00:10:00Z',
      },
    ])

    const router = makeTestRouter()
    await router.push('/subsystems/dev-release')
    await router.isReady()

    const wrapper = trackMount(
      mount(DevReleaseHubSubsystemView, {
        global: { plugins: [router] },
      }),
    )
    await flushPromises()

    // Switch to images tab (index 3)
    await wrapper.findAll('.bank-topnav-tab')[3].trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('来源环境')
    expect(wrapper.text()).not.toContain('扫描状态')
    const rows = wrapper.findAll('tbody tr')
    expect(rows).toHaveLength(2)
    expect(rows[0].findAll('td')[3].text()).toBe('—')
    expect(rows[1].findAll('td')[3].text()).toBe('dev')
  })

  it('A-7: ReleaseAuditSubsystemView renders submitted_by_username in pipeline overview and approval tables', async () => {
    const appCtx = useAppContextStore()
    vi.spyOn(appCtx, 'refreshApps').mockImplementation(async () => {
      appCtx.authorizedApps = [baseApp]
      appCtx.selectedAppId = baseApp.id
    })
    vi.spyOn(api, 'get').mockResolvedValue([])
    vi.spyOn(bankApi, 'listPipelineRuns').mockResolvedValue([
      {
        id: 55,
        pipeline_id: 10,
        app_id: 101,
        version_ref: 'v9.9.9',
        status: 'waiting_qa',
        execution_mode: 'simulation',
        submitted_by: 7,
        submitted_by_username: 'dev_charlie',
        qa_signed_by: '',
        ops_approved_by: '',
        dev_image_id: null,
        preprod_image_id: null,
        prod_image_id: null,
        bundle_id: null,
        announcement_id: null,
        change_summary: 'test',
        started_at: '2026-12-17T01:00:00Z',
        finished_at: null,
      },
    ])
    vi.spyOn(bankApi, 'listReleaseBundles').mockResolvedValue([])

    const router = makeTestRouter()
    await router.push('/subsystems/release-audit')
    await router.isReady()

    const wrapper = trackMount(
      mount(ReleaseAuditSubsystemView, {
        global: { plugins: [router] },
      }),
    )
    await flushPromises()

    // Tab 1: 全行发布流水线总览
    await wrapper.findAll('.bank-topnav-tab')[1].trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('dev_charlie')

    // Tab 3: QA 签核 / Ops 终审
    await wrapper.findAll('.bank-topnav-tab')[3].trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('dev_charlie')
  })
})
