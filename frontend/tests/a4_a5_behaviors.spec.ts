// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import { api, setAccessToken } from '@/api/client'
import * as bankApi from '@/api/bankPlatform'
import MermaidDiagram from '@/components/MermaidDiagram.vue'
import PermissionRequestModal from '@/components/PermissionRequestModal.vue'
import PipelineStepDrawer from '@/components/pipeline/PipelineStepDrawer.vue'
import SafeMarkdownView from '@/components/SafeMarkdownView.vue'
import VariableFormModal from '@/components/variables/VariableFormModal.vue'
import VariableManagerPanel from '@/components/VariableManagerPanel.vue'
import VisualPipelineBuilder from '@/components/VisualPipelineBuilder.vue'
import AppAnnouncementModal from '@/components/apps/AppAnnouncementModal.vue'
import AppEditModal from '@/components/apps/AppEditModal.vue'
import ReleaseBundleViewer, { type BundleDetailLike } from '@/components/release/ReleaseBundleViewer.vue'
import router, { routes } from '@/router'
import AppLayout from '@/layouts/AppLayout.vue'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import { useCapabilitiesStore } from '@/stores/capabilities'
import { useSystemStore } from '@/stores/system'
import { useUiStore } from '@/stores/ui'
import AlertsView from '@/views/AlertsView.vue'
import AppCenterView from '@/views/AppCenterView.vue'
import AuditView from '@/views/AuditView.vue'
import DashboardView from '@/views/DashboardView.vue'
import ImageRegistryView from '@/views/ImageRegistryView.vue'

const initializeMock = vi.fn()
const renderMock = vi.fn().mockResolvedValue({
  svg: '<svg xmlns="http://www.w3.org/2000/svg"><text>OK</text></svg>',
})

vi.mock('mermaid', () => ({
  default: {
    initialize: initializeMock,
    render: renderMock,
  },
}))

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

const viewerUser = {
  id: 2,
  username: 'viewer_u',
  full_name: 'Viewer',
  email: 'viewer@bank.local',
  role: 'viewer' as const,
  is_active: true,
  created_at: null,
  last_login_at: null,
}

describe('A4 & A5 Behavioral Tests', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    initializeMock.mockClear()
    renderMock.mockClear()
    setAccessToken('')
  })

  afterEach(() => {
    document.body.innerHTML = ''
  })

  it('enforces router guards across public, role-gated, and authenticated routes', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = null

    const memRouter = createRouter({
      history: createMemoryHistory(),
      routes,
    })
    memRouter.beforeEach((to) => {
      if (to.meta.public) {
        if (auth.isAuthenticated && to.name === 'login') return { path: '/dashboard' }
        return true
      }
      if (!auth.isAuthenticated) {
        return { path: '/login', query: { next: to.fullPath } }
      }
      const minRole = to.meta.minRole as 'viewer' | 'operator' | 'admin' | undefined
      if (minRole && !auth.can(minRole)) return { path: '/dashboard' }
      return true
    })

    await memRouter.push('/governance')
    expect(memRouter.currentRoute.value.path).toBe('/login')
    expect(memRouter.currentRoute.value.query.next).toBe('/governance')

    auth.user = viewerUser
    await memRouter.push('/ssh')
    expect(memRouter.currentRoute.value.path).toBe('/dashboard')

    await memRouter.push('/governance')
    expect(memRouter.currentRoute.value.path).toBe('/dashboard')

    await memRouter.push('/login')
    expect(memRouter.currentRoute.value.path).toBe('/dashboard')
    expect(router).toBeDefined()
  })

  it('resets appContext completely when auth session expires or clears', () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    const appContext = useAppContextStore()

    appContext.authorizedApps = [
      {
        id: 1,
        code: 'core',
        name: 'Core',
        department: 'Dept',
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
    appContext.selectApp(1)
    appContext.setEnv('prod')
    appContext.unreadCount = 3

    auth.clearSession()

    expect(appContext.selectedAppId).toBeNull()
    expect(appContext.selectedEnv).toBe('all')
    expect(appContext.authorizedApps).toEqual([])
    expect(appContext.unreadCount).toBe(0)
  })

  it('client.ts handles api.patch and api.postFormData uniformly with auth token', async () => {
    setAccessToken('jwt-token-xyz')
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(() =>
      Promise.resolve(
        new Response(JSON.stringify({ ok: true }), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        }),
      ),
    )

    const patchRes = await api.patch<{ ok: boolean }>('/collaborations/1/status', { status: 'resolved' })
    expect(patchRes.ok).toBe(true)
    const [patchUrl, patchInit] = fetchSpy.mock.calls[0]
    expect(patchUrl).toBe('/api/v1/collaborations/1/status')
    expect(patchInit?.method).toBe('PATCH')
    expect((patchInit?.headers as Record<string, string>)['Authorization']).toBe('Bearer jwt-token-xyz')

    const form = new FormData()
    form.append('note', 'test')
    await api.postFormData<{ ok: boolean }>('/packages/upload', form)
    const [formUrl, formInit] = fetchSpy.mock.calls[1]
    expect(formUrl).toBe('/api/v1/packages/upload')
    expect(formInit?.method).toBe('POST')
    expect(formInit?.body).toBe(form)
    expect((formInit?.headers as Record<string, string>)['Content-Type']).toBeUndefined()
  })

  it('MermaidDiagram initializes bundled mermaid in strict mode and supports theme switching', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const appContext = useAppContextStore()

    const wrapper = mount(MermaidDiagram, {
      props: { code: 'flowchart LR\n A-->B' },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    expect(initializeMock).toHaveBeenCalledWith(
      expect.objectContaining({
        startOnLoad: false,
        securityLevel: 'strict',
        theme: 'base',
        themeVariables: expect.objectContaining({
          darkMode: false,
        }),
      }),
    )
    expect(renderMock).toHaveBeenCalledTimes(1)

    await wrapper.find('[data-testid="mermaid-fullscreen-btn"]').trigger('click')
    expect(wrapper.find('[data-testid="mermaid-diagram"]').classes()).toContain('fixed')
    await wrapper.find('[data-testid="mermaid-fullscreen-btn"]').trigger('click')
    expect(wrapper.find('[data-testid="mermaid-diagram"]').classes()).not.toContain('fixed')

    appContext.setTheme('dark')
    await flushPromises()
    expect(initializeMock).toHaveBeenLastCalledWith(
      expect.objectContaining({
        securityLevel: 'strict',
        theme: 'base',
        themeVariables: expect.objectContaining({
          darkMode: true,
        }),
      }),
    )
    wrapper.unmount()
  })

  it('PermissionRequestModal supports keyword search, 长期 duration (null), and revoking active grant', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const appContext = useAppContextStore()
    vi.spyOn(appContext, 'refreshApps').mockResolvedValue()

    vi.spyOn(bankApi, 'listAllApps').mockResolvedValue([
      {
        id: 1,
        code: 'core-pay',
        name: '核心支付系统',
        department: '支付条线',
        tier: 'tier1',
        owner_user_id: 1,
        owner_username: 'admin',
        status: 'active',
      },
      {
        id: 2,
        code: 'risk-engine',
        name: '反欺诈风控',
        department: '风控部',
        tier: 'tier2',
        owner_user_id: 1,
        owner_username: 'admin',
        status: 'active',
      },
    ])
    const submitSpy = vi.spyOn(bankApi, 'createPermissionRequest').mockResolvedValue({} as bankApi.PermissionRequestItem)
    vi.spyOn(bankApi, 'listMyPermissionRequests').mockResolvedValue([])
    vi.spyOn(bankApi, 'listMyActivePermissions').mockResolvedValue([
      {
        id: 77,
        app_id: 2,
        app_code: 'risk-engine',
        app_name: '反欺诈风控',
        user_id: 2,
        role: 'dev',
        envs: 'dev',
        env_list: ['dev'],
        granted_by: 'admin',
        expires_at: null,
        is_active: true,
        created_at: null,
        updated_at: null,
      },
    ])
    const revokeSpy = vi.spyOn(bankApi, 'revokePermission').mockResolvedValue({ revoked: true, id: 77 })

    const wrapper = mount(PermissionRequestModal, {
      attachTo: document.body,
      global: { plugins: [pinia], stubs: { Teleport: true } },
    })
    await flushPromises()

    await wrapper.find('[data-testid="perm-app-search"]').setValue('风控')
    const options = wrapper.findAll('#perm-app-select option')
    expect(options.length).toBe(1)
    expect(options[0].text()).toContain('反欺诈风控')

    await wrapper.find('#perm-app-select').setValue('2')
    await wrapper.find('#perm-duration-select').setValue('0')
    await wrapper.find('#perm-reason-input').setValue('常规研发长期维护')
    await wrapper.find('form').trigger('submit.prevent')
    await flushPromises()

    expect(submitSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        app_id: 2,
        duration_days: null,
      }),
    )

    await wrapper.find('[data-testid="perm-tab-grants"]').trigger('click')
    await flushPromises()
    expect(document.body.textContent).toContain('反欺诈风控')

    await wrapper.find('[data-testid="revoke-my-perm-77"]').trigger('click')
    await flushPromises()
    expect(revokeSpy).toHaveBeenCalledWith(77)

    wrapper.unmount()
  })

  it('VariableManagerPanel requires secondary confirmation before mutating prod variables', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const ui = useUiStore()
    const auth = useAuthStore()
    auth.user = adminUser
    const appContext = useAppContextStore()
    appContext.selectedAppId = 101
    appContext.setEnv('prod')

    const confirmSpy = vi.spyOn(ui, 'confirmDialog').mockResolvedValue(false)
    const createSpy = vi.spyOn(bankApi, 'createVariable').mockResolvedValue({} as bankApi.AppVariableItem)
    vi.spyOn(bankApi, 'listAppServers').mockResolvedValue([])
    vi.spyOn(bankApi, 'listVariables').mockResolvedValue([])
    vi.spyOn(bankApi, 'getEffectiveVariables').mockResolvedValue({ items: [] } as unknown as bankApi.EffectiveVariablesResponse)

    const wrapper = mount(VariableManagerPanel, {
      attachTo: document.body,
      props: { appId: 101 },
      global: { plugins: [pinia], stubs: { Teleport: true } },
    })
    await flushPromises()

    await wrapper.find('[data-testid="var-add-btn"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="var-key-input"]').setValue('PROD_POOL_MAX')
    await wrapper.find('[data-testid="var-value-input"]').setValue('64')
    await wrapper.find('[data-testid="var-reason-input"]').setValue('扩容连接池')
    await wrapper.find('form#var-edit-form').trigger('submit.prevent')
    await flushPromises()

    expect(confirmSpy).toHaveBeenCalled()
    expect(createSpy).not.toHaveBeenCalled()

    wrapper.unmount()
  })

  it('VisualPipelineBuilder supports step config extended fields and run cancel when waiting_qa', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = adminUser

    vi.spyOn(bankApi, 'getPipelineTemplates').mockResolvedValue({
      templates: [
        {
          template_key: 'bank_std',
          name: '标准发布模板',
          description: '标准三权分立',
          stages: [
            {
              name: '阶段1',
              steps: [{ step_type: 'paas_or_batch_deploy', step_name: '灰度发布', config: {} }],
            },
          ],
        },
      ],
      step_catalog: [
        {
          step_type: 'paas_or_batch_deploy',
          label: '灰度发布',
          description: '发布到节点组',
          role_hint: 'ops',
          default_config: {},
        },
      ],
    })
    vi.spyOn(bankApi, 'listPipelines').mockResolvedValue([])
    vi.spyOn(bankApi, 'listPipelineRuns').mockResolvedValue([
      {
        id: 88,
        pipeline_id: 1,
        app_id: 101,
        version_ref: 'v2.4.0',
        change_summary: 'test change',
        status: 'waiting_qa',
        execution_mode: 'simulation',
        triggered_by: 'dev1',
        qa_signed_by: '',
        ops_approved_by: '',
        dev_image_id: null,
        preprod_image_id: null,
        prod_image_id: null,
        bundle_id: null,
        announcement_id: null,
        started_at: null,
        finished_at: null,
      },
    ])
    vi.spyOn(bankApi, 'getPipelineRunDetail').mockResolvedValue({
      id: 88,
      pipeline_id: 1,
      app_id: 101,
      version_ref: 'v2.4.0',
      change_summary: 'test change',
      status: 'waiting_qa',
      execution_mode: 'simulation',
      triggered_by: 'dev1',
      qa_signed_by: '',
      ops_approved_by: '',
      dev_image_id: null,
      preprod_image_id: null,
      prod_image_id: null,
      bundle_id: null,
      announcement_id: null,
      started_at: null,
      finished_at: null,
      steps: [],
    })
    const cancelSpy = vi.spyOn(bankApi, 'cancelPipelineRun').mockResolvedValue({
      id: 88,
      pipeline_id: 1,
      app_id: 101,
      version_ref: 'v2.4.0',
      change_summary: 'test change',
      status: 'cancelled',
      execution_mode: 'simulation',
      triggered_by: 'dev1',
      qa_signed_by: '',
      ops_approved_by: '',
      dev_image_id: null,
      preprod_image_id: null,
      prod_image_id: null,
      bundle_id: null,
      announcement_id: null,
      started_at: null,
      finished_at: null,
    })

    const wrapper = mount(VisualPipelineBuilder, {
      attachTo: document.body,
      props: { appId: 101 },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    expect(wrapper.find('[data-testid="step-config-timeout"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="step-config-batch-ratio"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="step-config-health-path"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="step-config-auto-rollback"]').exists()).toBe(true)

    expect(wrapper.find('[data-testid="rollback-run-btn"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="cancel-run-btn"]').exists()).toBe(true)

    await wrapper.find('[data-testid="cancel-run-btn"]').trigger('click')
    await flushPromises()
    const submitBtn = Array.from(document.body.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('确认执行'),
    )
    submitBtn?.click()
    await flushPromises()

    expect(cancelSpy).toHaveBeenCalledWith(88, { reason: '' })
    wrapper.unmount()
  })

  it('AppCenterView cancels stale race results on app switch and allows editing app profile', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = adminUser
    const appContext = useAppContextStore()
    appContext.selectedAppId = 1

    let resolveApp1!: (val: bankApi.BankApplication) => void
    const app1Promise = new Promise<bankApi.BankApplication>((r) => {
      resolveApp1 = r
    })

    vi.spyOn(bankApi, 'getAppDetail').mockImplementation((id) => {
      if (id === 1) return app1Promise
      return Promise.resolve({
        id: 2,
        code: 'second-app',
        name: '第二个业务系统',
        department: '金融部',
        tier: 'tier2',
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
        my_roles: ['admin'],
      })
    })
    vi.spyOn(bankApi, 'listAppServers').mockResolvedValue([])
    vi.spyOn(bankApi, 'listAppAnnouncements').mockResolvedValue([])
    vi.spyOn(bankApi, 'listAppMembers').mockResolvedValue([])

    const memRouter = createRouter({ history: createMemoryHistory(), routes })
    const wrapper = mount(AppCenterView, {
      attachTo: document.body,
      global: { plugins: [pinia, memRouter] },
    })

    appContext.selectApp(2)
    await flushPromises()
    resolveApp1({
      id: 1,
      code: 'first-app',
      name: '第一个旧系统',
      department: '旧部',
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
    })
    await flushPromises()

    expect(wrapper.text()).toContain('第二个业务系统')
    expect(wrapper.text()).not.toContain('第一个旧系统')
    expect(wrapper.find('[data-testid="edit-app-profile-btn"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="bind-app-servers-btn"]').exists()).toBe(true)

    wrapper.unmount()
  })

  it('SafeMarkdownView highlights code blocks and sanitizes image URLs', () => {
    const wrapper = mount(SafeMarkdownView, {
      props: {
        content: [
          '![安全架构图](/api/v1/wiki/attachments/1/wiki_1_abc.png)',
          '![XSS](javascript:alert(1))',
          '```sql',
          'SELECT id FROM users WHERE active = true;',
          '```',
        ].join('\n'),
      },
    })
    expect(wrapper.text()).toContain('SELECT')
    expect(wrapper.text()).toContain('FROM')
    expect(wrapper.findAll('figure').length).toBe(1)
    expect(wrapper.html()).not.toContain('javascript:')
    wrapper.unmount()
  })

  it('DashboardView renders 2 distinct todo categories and AlertsView exposes 发起协同', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = adminUser
    const appContext = useAppContextStore()
    appContext.authorizedApps = [
      {
        id: 101,
        code: 'core',
        name: '核心账务',
        department: '',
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

    const system = useSystemStore()
    vi.spyOn(system, 'loadOverview').mockResolvedValue(undefined)
    vi.spyOn(bankApi, 'listCollaborations').mockResolvedValue([])
    vi.spyOn(bankApi, 'listPipelineRuns').mockResolvedValue([])
    vi.spyOn(bankApi, 'listPendingPermissionRequests').mockResolvedValue([])
    vi.spyOn(bankApi, 'listAppAnnouncements').mockResolvedValue([])

    const memRouter = createRouter({ history: createMemoryHistory(), routes })
    const dash = mount(DashboardView, {
      global: { plugins: [pinia, memRouter], stubs: { ChartPanel: true } },
    })
    await flushPromises()
    expect(dash.find('[data-testid="dashboard-role-todos"]').exists()).toBe(true)
    expect(dash.text()).toContain('第一类待办：审批与发布签核')
    expect(dash.text()).toContain('第二类待办：告警排查与 @ 协同提醒')
    dash.unmount()

    vi.spyOn(api, 'get').mockResolvedValue({
      items: [
        {
          id: 501,
          rule_id: 1,
          rule_name: 'CPU 飙高',
          asset_id: 10,
          hostname: 'prod-01',
          severity: 'critical',
          status: 'firing',
          current_value: 96,
          threshold: 90,
          message: 'CPU 96%',
          dispatch_status: 'sent',
          fired_at: '2026-12-16T00:00:00Z',
        },
      ],
      total: 1,
      page: 1,
      page_size: 20,
    })
    const pushSpy = vi.spyOn(memRouter, 'push')
    const alerts = mount(AlertsView, {
      global: { plugins: [pinia, memRouter] },
    })
    await flushPromises()
    await alerts.find('[data-testid="alert-collab-btn-501"]').trigger('click')
    expect(pushSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        path: '/monitor-collab',
        query: expect.objectContaining({ create_from_alert: '501' }),
      }),
    )
    alerts.unmount()
  })

  it('PipelineStepDrawer renders only allowed_config_keys including on_failure and health_check_port', () => {
    const wrapper = mount(PipelineStepDrawer, {
      props: {
        step: {
          step_type: 'paas_or_batch_deploy',
          step_name: '滚动部署',
          config: { timeout_seconds: 300, on_failure: 'rollback', health_check_port: 8080, is_blocking: true },
        },
        catalogMeta: {
          step_type: 'paas_or_batch_deploy',
          label: '滚动部署',
          category: 'deploy',
          role_hint: 'ops',
          is_gate: false,
          description: '应用发布执行',
          default_config: {},
          allowed_config_keys: ['timeout_seconds', 'on_failure', 'batch_ratio', 'health_check_port', 'is_blocking'],
        },
        isGate: false,
      },
    })
    expect(wrapper.find('[data-testid="step-config-timeout"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="step-config-on-failure"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="step-config-health-port"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="step-config-is-blocking"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="step-config-var-scope"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('DashboardView renders waiting_qa and waiting_approval todos that navigate to run detail', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = adminUser
    const appContext = useAppContextStore()
    appContext.selectedAppId = 101

    const system = useSystemStore()
    vi.spyOn(system, 'loadOverview').mockResolvedValue(undefined)
    vi.spyOn(bankApi, 'listCollaborations').mockResolvedValue([])
    vi.spyOn(bankApi, 'listPendingPermissionRequests').mockResolvedValue([])
    vi.spyOn(bankApi, 'listAppAnnouncements').mockResolvedValue([])
    vi.spyOn(bankApi, 'listPipelineRuns').mockImplementation(async (params) => {
      if (params?.status === 'waiting_qa') {
        return [
          {
            id: 701,
            app_id: 101,
            pipeline_id: 1,
            pipeline_name: '标准发布',
            version_ref: 'v3.0.1',
            env: 'preprod',
            status: 'waiting_qa',
            trigger_type: 'manual',
            execution_mode: 'simulation',
            triggered_by: 'dev1',
            created_at: '2026-12-16T00:00:00Z',
          } as unknown as bankApi.PipelineRunItem,
        ]
      }
      if (params?.status === 'waiting_approval') {
        return [
          {
            id: 702,
            app_id: 101,
            pipeline_id: 1,
            pipeline_name: '标准发布',
            version_ref: 'v3.0.2',
            env: 'prod',
            status: 'waiting_approval',
            trigger_type: 'manual',
            execution_mode: 'simulation',
            triggered_by: 'qa1',
            created_at: '2026-12-16T00:00:00Z',
          } as unknown as bankApi.PipelineRunItem,
        ]
      }
      return []
    })

    const memRouter = createRouter({ history: createMemoryHistory(), routes })
    const assignSpy = vi.fn()
    Object.defineProperty(window, 'location', {
      value: { ...window.location, assign: assignSpy },
      writable: true,
    })
    const dash = mount(DashboardView, {
      global: { plugins: [pinia, memRouter], stubs: { ChartPanel: true } },
    })
    await flushPromises()

    expect(dash.find('[data-testid="todo-waiting-qa"]').text()).toContain('v3.0.1')
    expect(dash.find('[data-testid="todo-waiting-approval"]').text()).toContain('v3.0.2')

    await dash.find('[data-testid="todo-waiting-qa"] button').trigger('click')
    expect(assignSpy).toHaveBeenCalledWith('http://dev.localhost:8182/dev-release?tab=pipeline&run=701')
    dash.unmount()
  })

  it('AppEditModal hides admin-only fields for non-admin users and excludes them from payload', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = {
      id: 2,
      username: 'ops_user',
      role: 'operator',
      full_name: 'Ops User',
      email: 'ops@bank.local',
      is_active: true,
      last_login_at: null,
    }
    const updateSpy = vi.spyOn(bankApi, 'updateApp').mockResolvedValue({
      id: 101,
      code: 'core',
      name: '核心账务系统-更新',
      department: '金融科技部',
      tier: 'tier1',
      owner_user_id: 1,
      owner_username: 'admin',
      status: 'active',
      description: 'desc',
      dev_registry: '',
      preprod_registry: '',
      prod_registry: '',
      architecture_type: 'mermaid',
      architecture_mermaid: '',
      architecture_image_url: '',
      created_by: 'admin',
      created_at: null,
      updated_at: null,
    })

    const wrapper = mount(AppEditModal, {
      attachTo: document.body,
      props: {
        app: {
          id: 101,
          code: 'core',
          name: '核心账务',
          department: '金融科技部',
          tier: 'tier1',
          owner_user_id: 1,
          owner_username: 'admin',
          status: 'active',
          description: 'desc',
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
      },
      global: { plugins: [pinia], stubs: { Teleport: { template: '<div><slot /></div>' } } },
    })

    expect(wrapper.find('[data-testid="app-edit-tier"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="app-edit-dev-registry"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="app-edit-admin-only-notice"]').exists()).toBe(true)

    await wrapper.find('form#app-edit-form').trigger('submit.prevent')
    await flushPromises()

    expect(updateSpy).toHaveBeenCalledWith(101, {
      name: '核心账务',
      department: '金融科技部',
      description: 'desc',
    })
    wrapper.unmount()
  })

  it('AppAnnouncementModal calls updateAppAnnouncement when editing an announcement', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const updateSpy = vi.spyOn(bankApi, 'updateAppAnnouncement').mockResolvedValue({
      id: 88,
      app_id: 101,
      env: 'prod',
      title: '维护公告已修订',
      content: '新窗口',
      severity: 'warning',
      is_pinned: true,
      planned_update_time: null,
      created_by: 'admin',
      created_at: '2026-12-16T00:00:00Z',
    })

    const wrapper = mount(AppAnnouncementModal, {
      attachTo: document.body,
      props: {
        appId: 101,
        defaultEnv: 'prod',
        editing: {
          id: 88,
          app_id: 101,
          env: 'prod',
          title: '旧公告标题',
          content: '旧窗口',
          severity: 'info',
          is_pinned: false,
          planned_update_time: null,
          created_by: 'admin',
          created_at: '2026-12-16T00:00:00Z',
        },
      },
      global: { plugins: [pinia], stubs: { Teleport: { template: '<div><slot /></div>' } } },
    })

    await wrapper.find('input[type="text"]').setValue('维护公告已修订')
    await wrapper.find('form#app-ann-form').trigger('submit.prevent')
    await flushPromises()

    expect(updateSpy).toHaveBeenCalledWith(
      101,
      88,
      expect.objectContaining({ title: '维护公告已修订' }),
    )
    wrapper.unmount()
  })

  it('SafeMarkdownView renders pipe tables and restricts images strictly to /api/v1/wiki/', () => {
    const wrapper = mount(SafeMarkdownView, {
      props: {
        content: [
          '| 字段 | 说明 |',
          '| --- | --- |',
          '| app_id | 应用编号 |',
          '![合法图](/api/v1/wiki/pages/1/images/ok.png)',
          '![外链图](https://evil.example/a.png)',
          '![越权图](/static/other.png)',
        ].join('\n'),
      },
    })
    expect(wrapper.findAll('table').length).toBe(1)
    expect(wrapper.text()).toContain('app_id')
    expect(wrapper.findAll('figure').length).toBe(1)
    expect(wrapper.html()).not.toContain('evil.example')
    wrapper.unmount()
  })

  it('VariableFormModal displays masked old and new values in prod confirm dialog', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const ui = useUiStore()
    const confirmSpy = vi.spyOn(ui, 'confirmDialog').mockResolvedValue(false)

    const wrapper = mount(VariableFormModal, {
      attachTo: document.body,
      props: {
        appId: 101,
        scopeType: 'env',
        scopeRef: 'prod',
        boundServers: [],
        defaultVarType: 'dynamic',
        defaultLevel: 'common',
        defaultNodeId: '',
        editingVar: {
          id: 5,
          app_id: 101,
          key: 'DB_PASSWORD',
          value: 'old-secret',
          scope_type: 'env',
          scope_ref: 'prod',
          env: 'prod',
          is_secret: true,
          description: '',
          version: 1,
          updated_by: 'admin',
          updated_at: null,
        } as unknown as bankApi.AppVariableItem,
      },
      global: { plugins: [pinia], stubs: { Teleport: { template: '<div><slot /></div>' } } },
    })

    await wrapper.find('[data-testid="var-value-input"]').setValue('new-secret')
    await wrapper.find('[data-testid="var-reason-input"]').setValue('定期轮换密钥')
    await wrapper.find('form#var-edit-form').trigger('submit.prevent')
    await flushPromises()

    expect(confirmSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        message: expect.stringContaining('***MASKED***'),
      }),
    )
    wrapper.unmount()
  })

  it('ImageRegistryView shows prod pipeline guidance and ReleaseBundleViewer exports bundle JSON', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const appContext = useAppContextStore()
    appContext.selectedAppId = 101
    const sampleApp: bankApi.BankApplication = {
      id: 101,
      code: 'core',
      name: '核心账务',
      department: '',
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
    }
    appContext.authorizedApps = [sampleApp]
    vi.spyOn(bankApi, 'getAppDetail').mockResolvedValue(sampleApp)
    vi.spyOn(bankApi, 'listRegistryImages').mockResolvedValue([])
    vi.spyOn(bankApi, 'listImagePromotions').mockResolvedValue([])

    const memRouter = createRouter({ history: createMemoryHistory(), routes })
    const reg = mount(ImageRegistryView, {
      global: { plugins: [pinia, memRouter] },
    })
    await flushPromises()
    expect(reg.text()).toContain('prod 禁止手工直推或直接从仓库晋级')
    expect(reg.text()).toContain('前往可视化流水线执行投产发布')
    reg.unmount()

    const exportSpy = vi.spyOn(bankApi, 'exportReleaseBundle').mockResolvedValue(undefined)
    const sampleBundle = {
      id: 901,
      app_id: 101,
      env: 'preprod',
      version: 'v3.0.1',
      package_code: 'PKG-901',
      status: 'frozen',
      qa_diff_verdict: 'PASS',
      integrity_valid: true,
      execution_mode: 'simulation',
      created_by: 'qa1',
      created_at: '2026-12-16T00:00:00Z',
    } as unknown as BundleDetailLike
    const viewer = mount(ReleaseBundleViewer, {
      props: {
        bundleMode: 'bundles',
        bundles: [sampleBundle],
        pipelineRuns: [],
        selectedBundle: sampleBundle,
        loadingBundles: false,
      },
    })
    await viewer.find('[data-testid="export-bundle-json-btn"]').trigger('click')
    await flushPromises()
    expect(exportSpy).toHaveBeenCalledWith(901)
    viewer.unmount()
  })

  it('AuditView sends app_id filter parameter when app is selected or present in query', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const getSpy = vi.spyOn(api, 'get').mockImplementation(async (path: string) => {
      if (path.includes('/audit/stats')) {
        return { total: 0, failed: 0, by_module: {}, by_user: {} }
      }
      return { items: [], page: 1, page_size: 20, total: 0 }
    })

    const memRouter = createRouter({ history: createMemoryHistory(), routes })
    await memRouter.push('/governance?tab=audit&app_id=101')
    await memRouter.isReady()

    const wrapper = mount(AuditView, {
      global: { plugins: [pinia, memRouter] },
    })
    await flushPromises()

    expect(getSpy).toHaveBeenCalledWith(expect.stringContaining('app_id=101'))
    wrapper.unmount()
  })

  it('AppLayout supports notification mark-read, read-all, and resets appContext on logout and password change', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = adminUser
    const appContext = useAppContextStore()
    const caps = useCapabilitiesStore()
    vi.spyOn(caps, 'loadOnce').mockResolvedValue({
      registry_mode: 'simulation',
      pipeline_live_enabled: false,
    })
    vi.spyOn(appContext, 'refreshApps').mockResolvedValue(undefined)
    vi.spyOn(appContext, 'refreshNotifications').mockResolvedValue(undefined)

    const notif1: bankApi.NotificationItem = {
      id: 301,
      user_id: 1,
      category: 'mention',
      title: '@admin 告警协同',
      content: '请查看告警详情',
      link_path: '/collaborations/45',
      is_read: false,
      created_at: '2026-12-16T00:00:00Z',
    }
    const notif2: bankApi.NotificationItem = {
      id: 302,
      user_id: 1,
      category: 'pipeline',
      title: '流水线审批通知',
      content: '等待 ops 审批',
      link_path: '/pipelines/runs/88',
      is_read: false,
      created_at: '2026-12-16T00:01:00Z',
    }

    const markOneSpy = vi.spyOn(bankApi, 'markNotificationRead').mockResolvedValue({ ...notif1, is_read: true })
    const markAllSpy = vi.spyOn(bankApi, 'markAllNotificationsRead').mockResolvedValue({ marked_read: 2 })
    const logoutSpy = vi.spyOn(auth, 'logout').mockImplementation(async () => {
      appContext.reset()
    })
    const resetSpy = vi.spyOn(appContext, 'reset')

    appContext.notifications = [notif1, notif2]
    appContext.unreadCount = 2

    const memRouter = createRouter({ history: createMemoryHistory(), routes })
    await memRouter.push('/dashboard')
    await memRouter.isReady()
    const pushSpy = vi.spyOn(memRouter, 'push')

    const wrapper = mount(AppLayout, {
      attachTo: document.body,
      global: {
        plugins: [pinia, memRouter],
        stubs: { RouterView: { template: '<div />' }, ChangePasswordModal: true, PermissionRequestModal: true },
      },
    })
    await flushPromises()

    await wrapper.find('[data-testid="notification-trigger"]').trigger('click')
    await flushPromises()
    const drawer = wrapper.find('[data-testid="notification-drawer"]')
    expect(drawer.exists()).toBe(true)

    const notifButtons = drawer.findAll('button').filter((b) => b.text().includes('@admin 告警协同'))
    expect(notifButtons.length).toBe(1)
    await notifButtons[0].trigger('click')
    await flushPromises()

    expect(markOneSpy).toHaveBeenCalledWith(301)
    expect(appContext.unreadCount).toBe(1)
    expect(pushSpy).toHaveBeenCalledWith({ path: '/monitor-collab', query: { tab: 'collab', collab: '45' } })

    await wrapper.find('[data-testid="notification-trigger"]').trigger('click')
    await flushPromises()
    const readAllBtn = wrapper
      .find('[data-testid="notification-drawer"]')
      .findAll('button')
      .find((b) => b.text().includes('全部已读'))
    await readAllBtn?.trigger('click')
    await flushPromises()

    expect(markAllSpy).toHaveBeenCalledTimes(1)
    expect(appContext.unreadCount).toBe(0)

    await wrapper.find('[data-testid="user-avatar-trigger"]').trigger('click')
    await wrapper.find('[data-testid="menu-logout"]').trigger('click')
    await flushPromises()

    expect(resetSpy).toHaveBeenCalled()
    expect(logoutSpy).toHaveBeenCalledTimes(1)
    expect(pushSpy).toHaveBeenCalledWith('/login')

    wrapper.unmount()
  })

  it('VisualPipelineBuilder supports trigger run and enforces qa, ops, rollback gate actions', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = adminUser

    vi.spyOn(bankApi, 'getPipelineTemplates').mockResolvedValue({
      templates: [],
      step_catalog: [],
    })
    vi.spyOn(bankApi, 'listPipelines').mockResolvedValue([
      {
        id: 11,
        app_id: 101,
        name: '标准发布',
        description: '',
        template_key: 'bank_std',
        execution_mode: 'simulation',
        stages: [{ name: '阶段1', steps: [{ step_type: 'qa_verify_and_freeze', step_name: 'QA 签核', config: {} }] }],
        created_by: 'admin',
        created_at: null,
        updated_at: null,
      } as unknown as bankApi.VisualPipelineItem,
    ])
    vi.spyOn(bankApi, 'listPipelineRuns').mockResolvedValue([])
    const triggerSpy = vi.spyOn(bankApi, 'triggerPipelineRun').mockResolvedValue({
      id: 91,
      pipeline_id: 11,
      app_id: 101,
      version_ref: 'v3.0.0',
      change_summary: '测试发布',
      status: 'waiting_qa',
      execution_mode: 'simulation',
      triggered_by: 'admin',
      qa_signed_by: '',
      ops_approved_by: '',
      dev_image_id: null,
      preprod_image_id: null,
      prod_image_id: null,
      bundle_id: null,
      announcement_id: null,
      started_at: null,
      finished_at: null,
      allowed_actions: ['qa_signoff', 'cancel'],
      steps: [],
    } as unknown as Awaited<ReturnType<typeof bankApi.getPipelineRunDetail>>)

    const qaRunAfterSignoff = {
      id: 91,
      pipeline_id: 11,
      app_id: 101,
      version_ref: 'v3.0.0',
      change_summary: '测试发布',
      status: 'waiting_approval',
      execution_mode: 'simulation',
      triggered_by: 'admin',
      qa_signed_by: 'qa_user',
      ops_approved_by: '',
      dev_image_id: null,
      preprod_image_id: null,
      prod_image_id: null,
      bundle_id: null,
      announcement_id: null,
      started_at: null,
      finished_at: null,
      allowed_actions: ['ops_approve', 'rollback'],
      steps: [],
    } as unknown as Awaited<ReturnType<typeof bankApi.getPipelineRunDetail>>

    vi.spyOn(bankApi, 'getPipelineRunDetail').mockResolvedValue(qaRunAfterSignoff)
    const qaSpy = vi.spyOn(bankApi, 'qaSignoffPipelineRun').mockResolvedValue(qaRunAfterSignoff)
    const opsSpy = vi.spyOn(bankApi, 'opsApprovePipelineRun').mockResolvedValue({
      ...qaRunAfterSignoff,
      status: 'succeeded',
      ops_approved_by: 'ops_user',
      allowed_actions: ['rollback'],
    })
    const rollbackSpy = vi.spyOn(bankApi, 'rollbackPipelineRun').mockResolvedValue({
      ...qaRunAfterSignoff,
      status: 'rolled_back',
      allowed_actions: [],
    })

    const wrapper = mount(VisualPipelineBuilder, {
      attachTo: document.body,
      props: { appId: 101 },
      global: { plugins: [pinia], stubs: { Teleport: { template: '<div><slot /></div>' } } },
    })
    await flushPromises()

    await wrapper.find('[data-testid="trigger-run-btn"]').trigger('click')
    await flushPromises()
    await wrapper.find('form#trigger-pipeline-form input[placeholder="如 v2026.05.01"]').setValue('v3.0.0')
    await wrapper.find('form#trigger-pipeline-form').trigger('submit.prevent')
    await flushPromises()

    expect(triggerSpy).toHaveBeenCalledWith(11, expect.objectContaining({ version_ref: 'v3.0.0' }))
    expect(wrapper.find('[data-testid="qa-signoff-btn"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="ops-approve-btn"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="rollback-run-btn"]').exists()).toBe(false)

    await wrapper.find('[data-testid="qa-signoff-btn"]').trigger('click')
    await flushPromises()
    await wrapper.findAll('button').find((b) => b.text().includes('确认执行'))?.trigger('click')
    await flushPromises()
    expect(qaSpy).toHaveBeenCalledWith(91, expect.any(Object))

    expect(wrapper.find('[data-testid="ops-approve-btn"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="rollback-run-btn"]').exists()).toBe(true)

    await wrapper.find('[data-testid="ops-approve-btn"]').trigger('click')
    await flushPromises()
    await wrapper.findAll('button').find((b) => b.text().includes('确认执行'))?.trigger('click')
    await flushPromises()
    expect(opsSpy).toHaveBeenCalledWith(91, expect.any(Object))

    await wrapper.find('[data-testid="rollback-run-btn"]').trigger('click')
    await flushPromises()
    const confirmRollbackBtn = wrapper.findAll('button').find((b) => b.text().includes('确认执行'))
    expect((confirmRollbackBtn?.element as HTMLButtonElement).disabled).toBe(true)
    await wrapper.find('input[placeholder="请填写应急回滚原因"]').setValue('压测异常回滚')
    await wrapper.findAll('button').find((b) => b.text().includes('确认执行'))?.trigger('click')
    await flushPromises()
    expect(rollbackSpy).toHaveBeenCalledWith(91, { reason: '压测异常回滚' })

    wrapper.unmount()
  })

  it('ImageRegistryView handles dev image registration form and dev-to-preprod promotion', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = adminUser
    const appContext = useAppContextStore()
    appContext.selectedAppId = 101
    const sampleApp: bankApi.BankApplication = {
      id: 101,
      code: 'core-ledger',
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
    }
    appContext.authorizedApps = [sampleApp]
    const digest = `sha256:${'b'.repeat(64)}`
    const registeredImage = {
      id: 501,
      app_id: 101,
      env: 'dev',
      image_name: 'core-ledger',
      image_tag: 'v3.0.1',
      image_digest: digest,
      git_commit: 'abc1234',
      registry_url: '',
      mode: 'simulation',
      pushed_by: 'admin',
      created_at: '2026-12-16T00:00:00Z',
    } as unknown as bankApi.ImageRecordItem

    vi.spyOn(bankApi, 'getAppDetail').mockResolvedValue(sampleApp)
    vi.spyOn(bankApi, 'listRegistryImages').mockResolvedValue([registeredImage])
    vi.spyOn(bankApi, 'listImagePromotions').mockResolvedValue([])
    const registerSpy = vi.spyOn(bankApi, 'registerDevImage').mockResolvedValue(registeredImage)
    const promoteSpy = vi.spyOn(bankApi, 'promoteRegistryImage').mockResolvedValue({
      id: 700,
      app_id: 101,
      source_image_id: 501,
      target_image_id: 502,
      source_env: 'dev',
      target_env: 'preprod',
      image_digest: digest,
      bundle_id: null,
      mode: 'simulation',
      promoted_by: 'admin',
      created_at: '2026-12-16T00:01:00Z',
    } as unknown as bankApi.ImagePromotionItem)

    const memRouter = createRouter({ history: createMemoryHistory(), routes })
    const wrapper = mount(ImageRegistryView, {
      attachTo: document.body,
      global: { plugins: [pinia, memRouter], stubs: { Teleport: { template: '<div><slot /></div>' } } },
    })
    await flushPromises()

    await wrapper.find('[data-testid="register-dev-image-btn"]').trigger('click')
    await flushPromises()

    const tagInput = wrapper.find('input[placeholder="如 v1.0.0"]')
    const digestInput = wrapper.find('[data-testid="dev-image-digest-input"]')
    expect((tagInput.element as HTMLInputElement).value).toBe('')
    expect((digestInput.element as HTMLInputElement).value).toBe('')

    await tagInput.setValue('v3.0.1')
    await digestInput.setValue(digest)
    await wrapper.find('form#register-dev-image-form').trigger('submit.prevent')
    await flushPromises()

    expect(registerSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        app_id: 101,
        env: 'dev',
        image_name: 'core-ledger',
        image_tag: 'v3.0.1',
        image_digest: digest,
      }),
    )

    await wrapper.find('[data-testid="promote-to-preprod-btn"]').trigger('click')
    await flushPromises()
    expect(promoteSpy).toHaveBeenCalledWith({
      app_id: 101,
      source_image_id: 501,
      target_env: 'preprod',
      expected_digest: digest,
    })

    wrapper.unmount()
  })

  it('resolves all consolidated domain routes and legacy redirects with minRole guards', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = adminUser

    const memRouter = createRouter({ history: createMemoryHistory(), routes })
    memRouter.beforeEach((to) => {
      if (to.meta.public) return true
      if (!auth.isAuthenticated) return { path: '/login', query: { next: to.fullPath } }
      const minRole = to.meta.minRole as 'viewer' | 'operator' | 'admin' | undefined
      if (minRole && !auth.can(minRole)) return { path: '/dashboard' }
      return true
    })

    const redirectExpectations: Array<[string, string, Record<string, string>]> = [
      ['/audit', '/governance', { tab: 'audit' }],
      ['/users', '/governance', { tab: 'users' }],
      ['/observability', '/monitor-collab', { tab: 'observability' }],
      ['/alerts', '/monitor-collab', { tab: 'alerts' }],
      ['/release-audit/history', '/dev-release', { tab: 'records', mode: 'audits' }],
      ['/release-audit/audit', '/dev-release', { tab: 'diff', mode: 'ai-audit' }],
      ['/release-audit/knowledge', '/dev-release', { tab: 'diff', mode: 'knowledge' }],
      ['/release-audit/pipelines', '/dev-release', { tab: 'legacy', legacy: 'pipelines' }],
      ['/release-audit/standard-pipelines', '/dev-release', { tab: 'legacy', legacy: 'standard' }],
      ['/release-audit/batch-deploy', '/dev-release', { tab: 'legacy', legacy: 'batch' }],
      ['/release-audit/assets', '/dev-release', { tab: 'legacy', legacy: 'assets' }],
      ['/release-audit/settings', '/governance', { tab: 'settings' }],
    ]

    for (const [fromPath, expectedPath, expectedQuery] of redirectExpectations) {
      await memRouter.push(fromPath)
      expect(memRouter.currentRoute.value.path).toBe(expectedPath)
      for (const [k, v] of Object.entries(expectedQuery)) {
        expect(memRouter.currentRoute.value.query[k]).toBe(v)
      }
    }
  })
})
