// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import VariableManagerPanel from '@/components/VariableManagerPanel.vue'
import VisualPipelineBuilder from '@/components/VisualPipelineBuilder.vue'
import AppCenterView from '@/views/AppCenterView.vue'
import CmdbView from '@/views/CmdbView.vue'
import DevReleaseHubView from '@/views/DevReleaseHubView.vue'
import ImageRegistryView from '@/views/ImageRegistryView.vue'
import * as bankApi from '@/api/bankPlatform'
import { api } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { useAppContextStore } from '@/stores/appContext'
import { useCmdbStore } from '@/stores/cmdb'
import type { Asset, User } from '@/api/types'

const mockPush = vi.fn()

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: mockPush }),
  useRoute: () => ({ path: '/cmdb', query: {} }),
}))

const adminUser: User = {
  id: 1,
  username: 'admin',
  full_name: '系统管理员',
  role: 'admin',
  email: 'admin@bank.local',
  is_active: true,
  last_login_at: null,
}

const mockServers: bankApi.BoundServerItem[] = [
  {
    binding_id: 11,
    app_id: 101,
    server_id: 1,
    hostname: 'core-app-01',
    ip: '10.10.1.11',
    port: 22,
    group_name: '核心集群',
    region: '北京主中心',
    status: 'online',
    env: 'preprod',
    role_label: 'app-node',
    cpu_usage: 32,
    mem_usage: 45,
    disk_usage: 28,
    created_at: '2026-01-01T00:00:00Z',
  },
]

const mockVariables: bankApi.AppVariableItem[] = [
  {
    id: 1,
    app_id: 101,
    var_type: 'paas',
    level: 'common',
    target_node_id: null,
    paas_group: 'jvm',
    scope_type: 'env',
    scope_ref: 'dev',
    key: 'JVM_XMX',
    value: '2048m',
    is_secret: false,
    description: '堆内存上限',
    updated_by: 'dev_alice',
    created_at: '2026-05-01T00:00:00Z',
    updated_at: '2026-05-01T00:00:00Z',
  },
  {
    id: 2,
    app_id: 101,
    var_type: 'dynamic',
    level: 'common',
    target_node_id: null,
    paas_group: 'runtime',
    scope_type: 'env',
    scope_ref: 'dev',
    key: 'RELEASE_TAG',
    value: 'build-{{DEPLOY_DATE}}-{{BUILD_ID}}',
    is_secret: false,
    description: '动态构建标签',
    updated_by: 'dev_alice',
    created_at: '2026-05-01T00:00:00Z',
    updated_at: '2026-05-01T00:00:00Z',
  },
  {
    id: 3,
    app_id: 101,
    var_type: 'non_paas',
    level: 'node',
    target_node_id: 1,
    paas_group: '',
    scope_type: 'env',
    scope_ref: 'dev',
    key: 'DB_PASSWORD',
    value: '***MASKED***',
    is_secret: true,
    description: '节点连接口令',
    updated_by: 'ops_bob',
    created_at: '2026-05-01T00:00:00Z',
    updated_at: '2026-05-01T00:00:00Z',
  },
]

const mockAssets: Asset[] = [
  {
    id: 1,
    hostname: 'pay-node-01',
    ip: '10.20.1.10',
    port: 22,
    ssh_user: 'ops',
    auth_type: 'simulated',
    group_name: '支付核心组',
    region: '上海同城',
    os_info: 'Kylin V10',
    cpu_cores: 16,
    memory_gb: 64,
    disk_gb: 500,
    tags: ['prod', 'payment'],
    status: 'online',
    cpu_usage: 21,
    mem_usage: 48,
    disk_usage: 35,
    disk_io_mbps: 12,
    net_in_kbps: 120,
    net_out_kbps: 95,
    load_avg: 0.45,
    services: { tongweb: 'up' },
    description: '支付应用主机 1',
    last_heartbeat: '2026-05-01T10:00:00Z',
    created_at: '2026-01-01T00:00:00Z',
  },
]

describe('Task 8 Frontend Business Domains', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    mockPush.mockReset()
    document.body.innerHTML = ''
  })

  afterEach(() => {
    document.body.innerHTML = ''
  })

  it('VariableManagerPanel switches var_type, level, scope filters and runs Excel preview Diff + commit', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = adminUser
    const appContext = useAppContextStore()
    appContext.selectedAppId = 101
    appContext.selectedEnv = 'dev'

    const listVarSpy = vi.spyOn(bankApi, 'listVariables').mockResolvedValue(mockVariables)
    vi.spyOn(bankApi, 'listAppServers').mockResolvedValue(mockServers)
    vi.spyOn(bankApi, 'getEffectiveVariables').mockResolvedValue([
      {
        key: 'JVM_XMX',
        value: '4096m',
        effective_value: '4096m',
        var_type: 'paas',
        level: 'common',
        source_layer: 'version_common',
        override_chain: ['env_common', 'version_common'],
        is_secret: false,
      },
    ] as unknown as bankApi.EffectiveVariablesResponse)

    const previewSpy = vi.spyOn(bankApi, 'previewVariablesExcelImport').mockResolvedValue({
      preview_token: 'tok-preview-998877',
      app_id: 101,
      scope_type: 'version',
      scope_ref: 'v2.4.0',
      filename: 'vars_v240.xlsx',
      summary: { total: 4, add: 1, update: 1, skip: 1, error: 1 },
      rows: [
        {
          row_number: 2,
          action: 'add',
          key: 'NEW_TIMEOUT_MS',
          var_type: 'paas',
          level: 'common',
          old_value: null,
          new_value: '3000',
        },
        {
          row_number: 3,
          action: 'update',
          key: 'JVM_XMX',
          var_type: 'paas',
          level: 'common',
          old_value: '2048m',
          new_value: '4096m',
        },
        {
          row_number: 4,
          action: 'skip',
          key: 'DB_PASSWORD',
          var_type: 'non_paas',
          level: 'node',
          old_value: '***MASKED***',
          new_value: '***MASKED***',
        },
        {
          row_number: 5,
          action: 'error',
          key: 'BAD KEY!',
          var_type: 'invalid_type',
          level: 'common',
          old_value: null,
          new_value: '123',
          message: '非法变量 key: BAD KEY!',
        },
      ],
    })
    const commitSpy = vi.spyOn(bankApi, 'commitVariablesExcelImport').mockResolvedValue({
      import_log_id: 88,
      added_count: 1,
      updated_count: 1,
      skipped_count: 1,
    })

    const wrapper = mount(VariableManagerPanel, {
      attachTo: document.body,
      props: { appId: 101 },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    // Initial load & effective override chain preview
    expect(listVarSpy).toHaveBeenCalled()
    expect(wrapper.get('[data-testid="effective-variables-panel"]').text()).toContain('JVM_XMX')
    expect(wrapper.get('[data-testid="effective-variables-panel"]').text()).toContain('4096m')

    // Switch var_type: dynamic -> paas -> non_paas
    await wrapper.get('[data-testid="var-type-dynamic"]').trigger('click')
    await flushPromises()
    expect(listVarSpy).toHaveBeenLastCalledWith(expect.objectContaining({ app_id: 101, var_type: 'dynamic' }))

    await wrapper.get('[data-testid="var-type-paas"]').trigger('click')
    await flushPromises()
    expect(listVarSpy).toHaveBeenLastCalledWith(expect.objectContaining({ app_id: 101, var_type: 'paas' }))

    await wrapper.get('[data-testid="var-type-non_paas"]').trigger('click')
    await flushPromises()
    expect(listVarSpy).toHaveBeenLastCalledWith(expect.objectContaining({ app_id: 101, var_type: 'non_paas' }))

    // Switch level: common -> node
    await wrapper.get('[data-testid="var-level-common"]').trigger('click')
    await flushPromises()
    expect(listVarSpy).toHaveBeenLastCalledWith(expect.objectContaining({ app_id: 101, level: 'common' }))

    await wrapper.get('[data-testid="var-level-node"]').trigger('click')
    await flushPromises()
    expect(listVarSpy).toHaveBeenLastCalledWith(expect.objectContaining({ app_id: 101, level: 'node' }))
    expect(wrapper.find('[data-testid="var-node-select"]').exists()).toBe(true)

    // Switch scope: env (preprod) -> version (v2.4.0)
    await wrapper.get('[data-testid="var-env-preprod"]').trigger('click')
    await flushPromises()
    expect(listVarSpy).toHaveBeenLastCalledWith(
      expect.objectContaining({ app_id: 101, scope_type: 'env', scope_ref: 'preprod' }),
    )

    await wrapper.get('[data-testid="var-scope-version"]').trigger('click')
    await wrapper.get('[data-testid="var-version-ref-input"]').setValue('v2.4.0')
    await wrapper.get('[data-testid="var-version-apply-btn"]').trigger('click')
    await flushPromises()
    expect(listVarSpy).toHaveBeenLastCalledWith(
      expect.objectContaining({ app_id: 101, scope_type: 'version', scope_ref: 'v2.4.0' }),
    )

    // Excel file upload triggers preview modal with add/update/skip/error rows
    const fileInput = wrapper.get('[data-testid="var-excel-file-input"]')
    const mockFile = new File(['dummy-xlsx'], 'vars_v240.xlsx', {
      type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    })
    Object.defineProperty(fileInput.element, 'files', { value: [mockFile], configurable: true })
    await fileInput.trigger('change')
    await flushPromises()

    expect(previewSpy).toHaveBeenCalledWith(mockFile, {
      app_id: 101,
      scope_type: 'version',
      scope_ref: 'v2.4.0',
    })

    const previewModal = document.body.querySelector('[data-testid="excel-preview-modal"]')
    expect(previewModal).not.toBeNull()
    const modalText = previewModal?.textContent ?? ''
    expect(modalText).toContain('NEW_TIMEOUT_MS')
    expect(modalText).toContain('JVM_XMX')
    expect(modalText).toContain('***MASKED***')
    expect(modalText).toContain('BAD KEY!')
    expect(modalText).toContain('非法变量 key: BAD KEY!')

    // Enter change reason, check ignore_errors, and commit import
    const ignoreCheckbox = document.body.querySelector<HTMLInputElement>('[data-testid="excel-ignore-errors-checkbox"]')
    expect(ignoreCheckbox).not.toBeNull()
    ignoreCheckbox!.checked = true
    ignoreCheckbox!.dispatchEvent(new Event('change', { bubbles: true }))

    const reasonInput = document.body.querySelector<HTMLInputElement>('[data-testid="excel-commit-reason-input"]')
    reasonInput!.value = '版本 v2.4.0 批量参数变更'
    reasonInput!.dispatchEvent(new Event('input', { bubbles: true }))
    await flushPromises()

    const commitBtn = document.body.querySelector<HTMLButtonElement>('[data-testid="excel-commit-btn"]')
    commitBtn!.click()
    await flushPromises()

    expect(commitSpy).toHaveBeenCalledWith({
      preview_token: 'tok-preview-998877',
      change_reason: '版本 v2.4.0 批量参数变更',
      ignore_errors: true,
    })

    wrapper.unmount()
  })

  it('VisualPipelineBuilder applies standard bank template, adds step by clicking, edits params in drawer without any YAML editor', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = adminUser

    const templatesResp = {
      templates: [
        {
          template_key: 'bank_paas_standard',
          name: '银行标准容器发布流水线',
          description: '开发构建 -> AI 预审 -> 准生产晋级 -> 测试签核冻结 -> 运维审批生产部署',
          recommended_tier: 'tier1',
          stages: [
            {
              name: '阶段 1：开发构建与推库',
              steps: [
                {
                  step_type: 'git_build',
                  step_name: '拉取代码并构建镜像',
                  config: { build_tool: 'docker' },
                },
              ],
            },
            {
              name: '阶段 2：测试签核与生产发布',
              steps: [
                {
                  step_type: 'qa_verify_and_freeze',
                  step_name: '测试二次比对签核与冻结',
                  config: { target_env: 'preprod' },
                },
                {
                  step_type: 'ops_approval',
                  step_name: '运维生产发布审批',
                  config: { target_env: 'prod' },
                },
              ],
            },
          ],
        },
        {
          template_key: 'bank_vm_middleware_upgrade',
          name: '传统虚机/中间件升级流水线',
          description: '传统虚机升级模板',
          recommended_tier: 'tier2',
          stages: [
            {
              name: '阶段 1：介质构建',
              steps: [{ step_type: 'git_build', step_name: '打包升级介质', config: { build_tool: 'tarball' } }],
            },
          ],
        },
        {
          template_key: 'bank_hotfix_fasttrack',
          name: '紧急热修复流水线',
          description: 'P0/P1 热修复模板',
          recommended_tier: 'tier1',
          stages: [
            {
              name: '阶段 1：快速修复',
              steps: [
                {
                  step_type: 'git_build',
                  step_name: '热修复构建',
                  config: { build_tool: 'docker', hotfix: true },
                },
              ],
            },
          ],
        },
      ],
      step_catalog: [
        {
          step_type: 'git_build',
          label: '代码拉取与制品构建',
          category: 'build',
          role_hint: 'dev',
          description: '拉取 Git 源码并构建镜像',
          default_config: { build_tool: 'docker' },
        },
        {
          step_type: 'ai_doc_audit',
          label: 'AI 变更文档与变量预审',
          category: 'audit',
          role_hint: 'dev',
          description: '对照分层变量库与 CMDB 执行参数预审',
          default_config: { target_env: 'preprod' },
        },
        {
          step_type: 'paas_or_batch_deploy',
          label: 'PaaS 容器 / 批量主机部署',
          category: 'deploy',
          role_hint: 'ops',
          description: '滚动部署或批量 SSH 发布',
          default_config: { deploy_mode: 'paas_rolling', target_env: 'prod' },
        },
      ],
    }

    vi.spyOn(bankApi, 'getPipelineTemplates').mockResolvedValue(templatesResp)
    vi.spyOn(bankApi, 'listPipelines').mockResolvedValue([])
    vi.spyOn(bankApi, 'listPipelineRuns').mockResolvedValue([])
    const createPipelineSpy = vi.spyOn(bankApi, 'createPipeline').mockResolvedValue({
      id: 501,
      app_id: 101,
      name: '银行标准容器发布流水线',
      description: '标准容器发布',
      template_key: 'bank_paas_standard',
      stages: [],
      execution_mode: 'simulation',
      created_by: 'admin',
      created_at: '2026-05-01T00:00:00Z',
      updated_at: '2026-05-01T00:00:00Z',
    })

    const wrapper = mount(VisualPipelineBuilder, {
      attachTo: document.body,
      props: { appId: 101 },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    // Ensure NO YAML editor/textarea exists
    expect(wrapper.findAll('textarea').length).toBe(0)
    expect(wrapper.text()).not.toMatch(/手写\s*YAML|YAML\s*编辑器/i)

    // Apply standard bank template by one click
    await wrapper.get('[data-testid="apply-template-bank_paas_standard"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="stage-lane-0"]').text()).toContain('拉取代码并构建镜像')
    expect(wrapper.get('[data-testid="stage-lane-1"]').text()).toContain('测试二次比对签核与冻结')

    // Click "+ 添加步骤" on Stage 0 and pick "ai_doc_audit" from catalog
    await wrapper.get('[data-testid="add-step-btn-0"]').trigger('click')
    const catalog = wrapper.get('[data-testid="step-catalog-picker"]')
    expect(catalog.text()).toContain('AI 变更文档与变量预审')
    await catalog.get('[data-testid="catalog-step-ai_doc_audit"]').trigger('click')
    await flushPromises()

    expect(wrapper.get('[data-testid="stage-lane-0"]').text()).toContain('AI 变更文档与变量预审')

    // Edit newly added step parameters in right-side drawer (pure form inputs/selects)
    const drawer = wrapper.get('[data-testid="pipeline-step-drawer"]')
    await drawer.get('[data-testid="step-name-input"]').setValue('生产前 AI 文档强制预审')
    await drawer.get('[data-testid="step-config-target-env"]').setValue('prod')
    await flushPromises()

    expect(wrapper.get('[data-testid="stage-lane-0"]').text()).toContain('生产前 AI 文档强制预审')

    // Save pipeline calls structured JSON createPipeline (never YAML)
    await wrapper.get('[data-testid="save-pipeline-btn"]').trigger('click')
    await flushPromises()

    expect(createPipelineSpy).toHaveBeenCalledTimes(1)
    expect(createPipelineSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        app_id: 101,
        template_key: 'bank_paas_standard',
        stages: expect.arrayContaining([
          expect.objectContaining({
            steps: expect.arrayContaining([
              expect.objectContaining({
                step_type: 'ai_doc_audit',
                step_name: '生产前 AI 文档强制预审',
                config: expect.objectContaining({ target_env: 'prod' }),
              }),
            ]),
          }),
        ]),
      }),
    )

    wrapper.unmount()
  })

  it('CmdbView "+ 新增应用" modal calls bankApi.createApp and triggers appContextStore.refreshApps()', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = adminUser
    const appContext = useAppContextStore()
    const cmdb = useCmdbStore()
    cmdb.allAssets = mockAssets
    cmdb.assetsLoaded = true
    cmdb.meta = { groups: ['支付核心组'], regions: ['上海同城'], tags: ['prod'] }
    cmdb.metaLoaded = true

    vi.spyOn(api, 'get').mockImplementation(async (path: string) => {
      if (path.startsWith('/cmdb/assets')) {
        return { items: mockAssets, page: 1, page_size: 20, total: 1 }
      }
      if (path === '/cmdb/meta') {
        return cmdb.meta
      }
      return []
    })

    const createdApp: bankApi.BankApplication = {
      id: 205,
      code: 'pay-core',
      name: '核心支付系统',
      department: '支付科技部',
      tier: 'tier1',
      owner_user_id: 1,
      owner_username: 'admin',
      status: 'active',
      description: '核心支付清结算系统',
      dev_registry: 'harbor-dev.bank.internal/pay-core',
      preprod_registry: 'harbor-pre.bank.internal/pay-core',
      prod_registry: 'harbor-prod.bank.internal/pay-core',
      architecture_type: 'mermaid',
      architecture_mermaid: '',
      architecture_image_url: '',
      created_by: 'admin',
      created_at: '2026-05-01T10:00:00Z',
      updated_at: '2026-05-01T10:00:00Z',
      my_roles: ['admin'],
      my_envs: ['dev', 'preprod', 'prod'],
    }

    const createAppSpy = vi.spyOn(bankApi, 'createApp').mockResolvedValue(createdApp)
    const listMyAppsSpy = vi.spyOn(bankApi, 'listMyApps').mockResolvedValue([createdApp])
    const refreshSpy = vi.spyOn(appContext, 'refreshApps')

    const wrapper = mount(CmdbView, {
      attachTo: document.body,
      global: { plugins: [pinia] },
    })
    await flushPromises()

    // Click "+ 新增应用" in CMDB top bar
    await wrapper.get('[data-testid="cmdb-add-app-btn"]').trigger('click')
    await flushPromises()

    const modal = document.body.querySelector('[data-testid="create-app-modal"]')
    expect(modal, 'create app modal should open in body').not.toBeNull()

    const setField = (selector: string, value: string) => {
      const el = document.body.querySelector<HTMLInputElement | HTMLSelectElement>(selector)
      expect(el, `missing field ${selector}`).not.toBeNull()
      el!.value = value
      el!.dispatchEvent(new Event('input', { bubbles: true }))
      el!.dispatchEvent(new Event('change', { bubbles: true }))
    }

    setField('[data-testid="app-code-input"]', 'pay-core')
    setField('[data-testid="app-name-input"]', '核心支付系统')
    setField('[data-testid="app-dept-input"]', '支付科技部')
    setField('[data-testid="app-tier-select"]', 'tier1')
    setField('[data-testid="app-dev-registry-input"]', 'harbor-dev.bank.internal/pay-core')
    setField('[data-testid="app-preprod-registry-input"]', 'harbor-pre.bank.internal/pay-core')
    setField('[data-testid="app-prod-registry-input"]', 'harbor-prod.bank.internal/pay-core')

    const serverCheckbox = document.body.querySelector<HTMLInputElement>('[data-testid="app-server-checkbox-1"]')
    expect(serverCheckbox).not.toBeNull()
    serverCheckbox!.checked = true
    serverCheckbox!.dispatchEvent(new Event('change', { bubbles: true }))
    await flushPromises()

    const submitBtn = document.body.querySelector<HTMLButtonElement>('[data-testid="app-create-submit-btn"]')
    submitBtn!.click()
    await flushPromises()

    expect(createAppSpy).toHaveBeenCalledTimes(1)
    expect(createAppSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        code: 'pay-core',
        name: '核心支付系统',
        department: '支付科技部',
        tier: 'tier1',
        dev_registry: 'harbor-dev.bank.internal/pay-core',
        preprod_registry: 'harbor-pre.bank.internal/pay-core',
        prod_registry: 'harbor-prod.bank.internal/pay-core',
        servers: expect.arrayContaining([expect.objectContaining({ server_id: 1 })]),
      }),
    )
    expect(refreshSpy).toHaveBeenCalledTimes(1)
    expect(listMyAppsSpy).toHaveBeenCalled()
    expect(appContext.authorizedApps.some((a) => a.code === 'pay-core')).toBe(true)

    wrapper.unmount()
  })

  it('AppCenterView loads profile, bound servers, offline Mermaid diagram, and publishes maintenance announcement', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = adminUser
    const appContext = useAppContextStore()
    appContext.selectedAppId = 101

    const appDetail: bankApi.BankApplication = {
      id: 101,
      code: 'core-ledger',
      name: '核心账务系统',
      department: '核心银行科技部',
      tier: 'tier1',
      owner_user_id: 1,
      owner_username: 'admin',
      status: 'active',
      description: '核心总账核算系统',
      dev_registry: 'harbor-dev.bank.internal/core-ledger',
      preprod_registry: 'harbor-pre.bank.internal/core-ledger',
      prod_registry: 'harbor-prod.bank.internal/core-ledger',
      architecture_type: 'mermaid',
      architecture_mermaid: 'flowchart LR\n  GW[渠道网关] --> CORE[核心账务]\n  CORE --> DM8[(达梦 DM8)]',
      architecture_image_url: '',
      created_by: 'admin',
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
      my_roles: ['admin'],
      my_envs: ['dev', 'preprod', 'prod'],
    }

    vi.spyOn(bankApi, 'getAppDetail').mockResolvedValue(appDetail)
    vi.spyOn(bankApi, 'listAppServers').mockResolvedValue(mockServers)
    vi.spyOn(bankApi, 'listAppAnnouncements').mockResolvedValue([
      {
        id: 1,
        app_id: 101,
        title: '例行维护公告',
        content: '周六凌晨升级',
        planned_update_time: '2026-05-09T02:00:00Z',
        env: 'prod',
        severity: 'warning',
        is_pinned: true,
        created_by: 'admin',
        created_at: '2026-05-01T08:00:00Z',
      },
    ])

    const wrapper = mount(AppCenterView, {
      attachTo: document.body,
      global: { plugins: [pinia] },
    })
    await flushPromises()

    expect(wrapper.text()).toContain('核心账务系统')
    expect(wrapper.text()).toContain('core-ledger')
    expect(wrapper.text()).toContain('core-app-01')
    expect(wrapper.text()).toContain('例行维护公告')
    expect(wrapper.find('[data-testid="mermaid-diagram"]').exists()).toBe(true)

    wrapper.unmount()
  })

  it('DevReleaseHubView switches 4 tabs and renders frozen ReleaseBundle 3 mandatory sections', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = adminUser
    const appContext = useAppContextStore()
    appContext.selectedAppId = 101

    const digest = 'sha256:' + 'a'.repeat(64)
    const bundleDetail = {
      id: 77,
      app_id: 101,
      version_ref: 'v2026.05.01',
      image_record_id: 12,
      image_digest: digest,
      bundle_sha256: 'b'.repeat(64),
      qa_signed_by: 'qa_wang',
      qa_signed_at: '2026-05-01T12:00:00Z',
      status: 'frozen',
      is_frozen: true,
      integrity_valid: true,
      created_at: '2026-05-01T12:00:00Z',
      change_summary: '连接池参数调整',
      change_doc: 'DB_POOL_MAX=200',
      variable_manual: {
        summary: { added: 1, modified: 0, deleted: 0, total: 1 },
        changes: {
          added: [
            {
              key: 'DB_POOL_MAX',
              change_type: 'added',
              var_type: 'paas',
              level: 'common',
              old_value: null,
              new_value: '200',
            },
          ],
          modified: [],
          deleted: [],
        },
      },
      change_content: {
        version_ref: 'v2026.05.01',
        change_summary: '连接池参数调整',
        change_doc: 'DB_POOL_MAX=200',
        qa_diff_verdict: 'PASS',
      },
      artifact_media: {
        container_image: {
          image_ref: 'harbor-pre.bank.internal/core-ledger:v2026.05.01',
          image_digest: digest,
        },
        package_media: [{ name: 'core-batch.tar.gz', version: '2026.05.01', sha256: 'c'.repeat(64) }],
      },
    }

    vi.spyOn(bankApi, 'listRegistryImages').mockResolvedValue([])
    vi.spyOn(bankApi, 'listReleaseBundles').mockResolvedValue([bundleDetail as unknown as bankApi.ReleaseBundleItem])
    vi.spyOn(bankApi, 'getReleaseBundleDetail').mockResolvedValue(bundleDetail as unknown as bankApi.ReleaseBundleItem)
    vi.spyOn(bankApi, 'listPipelineRuns').mockResolvedValue([])
    vi.spyOn(bankApi, 'runQaSecondaryDiff').mockResolvedValue({
      app_id: 101,
      app_code: 'core-ledger',
      version_ref: 'v2026.05.01',
      target_env: 'preprod',
      verdict: 'PASS',
      summary: {
        doc_keys_count: 1,
        matched_count: 1,
        mismatched_count: 0,
        missing_in_platform_count: 0,
        undocumented_changes_count: 0,
        doc_conflicts_count: 0,
        cmdb_server_count: 1,
        offline_server_count: 0,
      },
      diffs: {
        matched: [{ key: 'DB_POOL_MAX', doc_value: '200', actual_value: '200', source_layer: 'version_common' }],
        mismatched: [],
        missing_in_platform: [],
        undocumented_changes: [],
        doc_conflicts: [{ key: 'DUP_KEY', first: '10', second: '20' }],
      },
      cmdb_assets: { env: 'preprod', bound_server_count: 1, servers: [], offline_servers: [] },
      checked_at: '2026-05-01T12:00:00Z',
    })

    const wrapper = mount(DevReleaseHubView, {
      attachTo: document.body,
      global: { plugins: [pinia] },
    })
    await flushPromises()

    await wrapper.get('[data-testid="diff-version-ref-input"]').setValue('v2026.05.01')
    await wrapper.get('[data-testid="diff-change-doc-input"]').setValue('DB_POOL_MAX=200')
    await wrapper.get('[data-testid="run-secondary-diff-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('比对通过 (PASS)')
    expect(wrapper.text()).toContain('文档冲突')
    expect(wrapper.text()).toContain('DUP_KEY')

    await wrapper.get('[data-testid="hub-tab-bundles"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('① 变量修改手册')
    expect(wrapper.text()).toContain('② 本次改造内容')
    expect(wrapper.text()).toContain('③ 对应程序版本包介质与不可变 Digest')
    expect(wrapper.text()).toContain('DB_POOL_MAX')
    expect(wrapper.text()).toContain('core-batch.tar.gz')

    wrapper.unmount()
  })

  it('ImageRegistryView displays dev/preprod/prod tiers, enforces prod no direct push notice, and verifies Digest consistency', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = adminUser
    const appContext = useAppContextStore()
    appContext.selectedAppId = 101
    appContext.selectedEnv = 'all'

    const digest = 'sha256:' + 'f'.repeat(64)
    vi.spyOn(bankApi, 'getAppDetail').mockResolvedValue({
      id: 101,
      code: 'core-ledger',
      name: '核心账务系统',
      department: '核心银行科技部',
      tier: 'tier1',
      owner_user_id: 1,
      owner_username: 'admin',
      status: 'active',
      description: '',
      dev_registry: 'harbor-dev.bank.internal/core-ledger',
      preprod_registry: 'harbor-pre.bank.internal/core-ledger',
      prod_registry: 'harbor-prod.bank.internal/core-ledger',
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
        registry_url: 'harbor-dev.bank.internal/core-ledger',
        image_name: 'core-ledger',
        image_tag: 'v1.0',
        image_digest: digest,
        git_commit: 'abc123',
        source_image_id: null,
        promoted_from_env: '',
        created_by: 'dev_alice',
        created_at: '2026-05-01T09:00:00Z',
      },
      {
        id: 2,
        app_id: 101,
        env: 'preprod',
        registry_url: 'harbor-pre.bank.internal/core-ledger',
        image_name: 'core-ledger',
        image_tag: 'v1.0',
        image_digest: digest,
        git_commit: 'abc123',
        source_image_id: 1,
        promoted_from_env: 'dev',
        created_by: 'dev_alice',
        created_at: '2026-05-01T09:05:00Z',
      },
    ])
    vi.spyOn(bankApi, 'listImagePromotions').mockResolvedValue([
      {
        id: 10,
        app_id: 101,
        source_image_id: 1,
        target_image_id: 2,
        source_env: 'dev',
        target_env: 'preprod',
        image_digest: digest,
        bundle_id: null,
        mode: 'simulation',
        promoted_by: 'dev_alice',
        created_at: '2026-05-01T09:05:00Z',
      },
    ])
    vi.spyOn(bankApi, 'listReleaseBundles').mockResolvedValue([])

    const wrapper = mount(ImageRegistryView, {
      attachTo: document.body,
      global: { plugins: [pinia] },
    })
    await flushPromises()

    expect(wrapper.get('[data-testid="prod-push-forbidden-notice"]').text()).toContain('prod 禁止手工直推')
    expect(wrapper.text()).toContain('一致')
    expect(wrapper.text()).toContain('core-ledger:v1.0')

    wrapper.unmount()
  })

  it('VisualPipelineBuilder clears selectedPipelineId and draftStages when switching from an app with a saved pipeline to an app with 0 pipelines', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = adminUser

    vi.spyOn(bankApi, 'getPipelineTemplates').mockResolvedValue({
      templates: [
        {
          template_key: 'bank_paas_standard',
          name: '银行标准容器发布流水线',
          description: '标准容器模板',
          stages: [
            {
              name: '阶段 1：模板默认阶段',
              steps: [
                {
                  step_type: 'git_build',
                  step_name: '模板默认构建步骤',
                  config: { build_tool: 'docker' },
                },
              ],
            },
          ],
        },
      ],
      step_catalog: [
        {
          step_type: 'git_build',
          label: '代码拉取与制品构建',
          category: 'build',
          role_hint: 'dev',
          description: '构建镜像',
          default_config: { build_tool: 'docker' },
        },
      ],
    })

    vi.spyOn(bankApi, 'listPipelines').mockImplementation(async (appId?: number) => {
      if (appId === 101) {
        return [
          {
            id: 501,
            app_id: 101,
            name: 'App101专属流水线',
            description: '仅属于 App101',
            template_key: 'bank_paas_standard',
            stages: [
              {
                name: '阶段 1：App101专属阶段',
                steps: [
                  {
                    step_type: 'git_build',
                    step_name: 'App101专属构建步骤',
                    config: { build_tool: 'docker' },
                  },
                ],
              },
            ],
            execution_mode: 'simulation',
            created_by: 'admin',
            created_at: '2026-05-01T00:00:00Z',
            updated_at: '2026-05-01T00:00:00Z',
          },
        ]
      }
      return []
    })
    vi.spyOn(bankApi, 'listPipelineRuns').mockResolvedValue([])

    const updateSpy = vi.spyOn(bankApi, 'updatePipeline').mockResolvedValue({
      id: 501,
      app_id: 101,
      name: 'should-not-happen',
      description: '',
      template_key: 'bank_paas_standard',
      stages: [],
      execution_mode: 'simulation',
      created_by: 'admin',
      created_at: null,
      updated_at: null,
    })
    const createSpy = vi.spyOn(bankApi, 'createPipeline').mockResolvedValue({
      id: 602,
      app_id: 102,
      name: '银行标准容器发布流水线',
      description: '标准容器模板',
      template_key: 'bank_paas_standard',
      stages: [],
      execution_mode: 'simulation',
      created_by: 'admin',
      created_at: null,
      updated_at: null,
    })

    const wrapper = mount(VisualPipelineBuilder, {
      attachTo: document.body,
      props: { appId: 101 },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    expect(wrapper.text()).toContain('App101专属构建步骤')
    expect((wrapper.get('[data-testid="pipeline-name-input"]').element as HTMLInputElement).value).toBe(
      'App101专属流水线',
    )

    // Switch to App 102 which has 0 saved pipelines
    await wrapper.setProps({ appId: 102 })
    await flushPromises()

    expect(wrapper.text()).not.toContain('App101专属构建步骤')
    expect(wrapper.text()).toContain('模板默认构建步骤')

    // Saving must create a brand-new pipeline for app 102 instead of updating app 101's pipeline 501
    await wrapper.get('[data-testid="save-pipeline-btn"]').trigger('click')
    await flushPromises()

    expect(updateSpy).not.toHaveBeenCalled()
    expect(createSpy).toHaveBeenCalledTimes(1)
    expect(createSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        app_id: 102,
      }),
    )

    wrapper.unmount()
  })
})
