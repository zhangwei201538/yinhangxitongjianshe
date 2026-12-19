// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { reactive } from 'vue'
import MonitorCollabView from '@/views/MonitorCollabView.vue'
import WikiView from '@/views/WikiView.vue'
import SoftwarePackagesView from '@/views/SoftwarePackagesView.vue'
import GovernanceView from '@/views/GovernanceView.vue'
import DashboardView from '@/views/DashboardView.vue'
import * as bankApi from '@/api/bankPlatform'
import { api } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { useAppContextStore } from '@/stores/appContext'
import { useSystemStore } from '@/stores/system'
import type { AlertEvent, DashboardData, User } from '@/api/types'

const mockPush = vi.fn()
const mockRoute = reactive<{ path: string; query: Record<string, string> }>({
  path: '/monitor-collab',
  query: {},
})

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: mockPush, replace: vi.fn() }),
  useRoute: () => mockRoute,
}))

vi.mock('@/components/ChartPanel.vue', () => ({
  default: {
    name: 'ChartPanel',
    props: ['option', 'heightClass', 'loading', 'empty', 'emptyText'],
    template: '<div data-testid="chart-panel-stub"></div>',
  },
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

const mockApp: bankApi.BankApplication = {
  id: 101,
  code: 'core-ledger',
  name: '核心账务系统',
  department: '核心银行科技部',
  tier: 'tier1',
  owner_user_id: 1,
  owner_username: 'admin',
  status: 'active',
  description: '核心账务系统',
  dev_registry: 'harbor-dev.bank.local/core-ledger',
  preprod_registry: 'harbor-preprod.bank.local/core-ledger',
  prod_registry: 'harbor-prod.bank.local/core-ledger',
  architecture_type: 'mermaid',
  architecture_mermaid: '',
  architecture_image_url: '',
  created_by: 'admin',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
  my_roles: ['admin'],
  my_envs: ['dev', 'preprod', 'prod'],
}

describe('Task 9: Monitor @Collab, Per-App Wiki, Software Packages, Governance, and Dashboard', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    mockPush.mockReset()
    mockRoute.path = '/monitor-collab'
    mockRoute.query = {}
    document.body.innerHTML = ''
    if (typeof window !== 'undefined' && typeof window.localStorage?.clear === 'function') {
      window.localStorage.clear()
    }
  })

  afterEach(() => {
    document.body.innerHTML = ''
  })

  it('MonitorCollabView initiates @collaboration from alert, posts @ops comment, and promotes to Wiki', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = adminUser
    const appContext = useAppContextStore()
    appContext.authorizedApps = [mockApp]
    appContext.selectedAppId = 101

    const firingAlerts: AlertEvent[] = [
      {
        id: 51,
        rule_id: 7,
        rule_name: '核心库连接池过高',
        asset_id: 11,
        hostname: 'core-db-01',
        severity: 'critical',
        metric: 'db_conn_pct',
        current_value: 96,
        threshold: 85,
        message: 'DM8 连接池使用率达到 96%',
        status: 'firing',
        dispatch_status: 'sent',
        fired_at: '2026-05-01T09:00:00Z',
      },
    ]

    const initialCollab: bankApi.AlertCollaborationItem = {
      id: 10,
      app_id: 101,
      app_code: 'core-ledger',
      app_name: '核心账务系统',
      alert_event_id: 51,
      title: '[core-db-01] 核心库连接池过高',
      severity: 'critical',
      status: 'open',
      summary: 'DM8 连接池使用率达到 96%',
      assignee_user_id: null,
      assignee_username: '',
      created_by: 'admin',
      promoted_wiki_id: null,
      comment_count: 0,
      created_at: '2026-05-01T09:05:00Z',
      updated_at: '2026-05-01T09:05:00Z',
      comments: [],
    }

    vi.spyOn(api, 'get').mockImplementation(async (path: string) => {
      if (path.startsWith('/alerts/events')) return firingAlerts
      return []
    })

    const listCollabSpy = vi.spyOn(bankApi, 'listCollaborations').mockResolvedValue([])
    const createCollabSpy = vi.spyOn(bankApi, 'createCollaboration').mockResolvedValue(initialCollab)
    const getCollabSpy = vi.spyOn(bankApi, 'getCollaboration').mockResolvedValue(initialCollab)
    const commentSpy = vi.spyOn(bankApi, 'addCollaborationComment').mockResolvedValue({
      id: 201,
      collaboration_id: 10,
      author_user_id: 1,
      author_username: 'admin',
      content: '请 @ops_bob 协助排查 DM8 连接泄漏并扩容',
      mentions: ['ops_bob'],
      created_at: '2026-05-01T09:10:00Z',
    })
    const promoteSpy = vi.spyOn(bankApi, 'promoteCollaborationToWiki').mockResolvedValue({
      collaboration_id: 10,
      status: 'resolved',
      promoted_wiki_id: 88,
      wiki_page: {
        id: 88,
        app_id: 101,
        parent_id: null,
        title: '[故障复盘] [core-db-01] 核心库连接池过高',
        slug: 'postmortem-collab-10',
        category: 'postmortem',
        version: 1,
        updated_by: 'admin',
        created_at: '2026-05-01T09:15:00Z',
        updated_at: '2026-05-01T09:15:00Z',
      },
    })
    vi.spyOn(bankApi, 'listNotifications').mockResolvedValue({ unread_count: 0, total: 0, items: [] })

    const wrapper = mount(MonitorCollabView, {
      attachTo: document.body,
      global: {
        plugins: [pinia],
        stubs: {
          ObservabilityView: { template: '<div data-testid="obs-stub">Observability</div>' },
          AlertsView: { template: '<div data-testid="alerts-stub">Alerts</div>' },
        },
      },
    })
    await flushPromises()

    expect(listCollabSpy).toHaveBeenCalledWith(expect.objectContaining({ app_id: 101 }))
    expect(wrapper.text()).toContain('核心库连接池过高')

    // One-click start @collaboration from firing alert
    await wrapper.get('[data-testid="alert-start-collab-51"]').trigger('click')
    await flushPromises()

    const modal = document.body.querySelector('[data-testid="create-collab-modal"]')
    expect(modal).not.toBeNull()
    const submitCollabBtn = document.body.querySelector<HTMLButtonElement>('[data-testid="create-collab-submit"]')
    expect(submitCollabBtn).not.toBeNull()
    listCollabSpy.mockResolvedValueOnce([initialCollab])
    submitCollabBtn!.click()
    await flushPromises()

    expect(createCollabSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        app_id: 101,
        alert_event_id: 51,
      }),
    )
    expect(getCollabSpy).toHaveBeenCalledWith(10)

    // Send @ops comment
    await wrapper.get('[data-testid="collab-comment-input"]').setValue('请 @ops_bob 协助排查 DM8 连接泄漏并扩容')
    await wrapper.get('[data-testid="collab-comment-submit"]').trigger('click')
    await flushPromises()

    expect(commentSpy).toHaveBeenCalledWith(10, '请 @ops_bob 协助排查 DM8 连接泄漏并扩容')
    expect(wrapper.text()).toContain('@ops_bob')

    // One-click promote to business Wiki
    await wrapper.get('[data-testid="promote-to-wiki-btn"]').trigger('click')
    await flushPromises()

    expect(promoteSpy).toHaveBeenCalledWith(10, expect.any(Object))
    expect(wrapper.text()).toContain('Wiki #88')

    // Can switch sub-tabs (指标与实时日志 / 告警规则中心)
    await wrapper.get('[data-testid="monitor-tab-observability"]').trigger('click')
    expect(wrapper.find('[data-testid="obs-stub"]').exists()).toBe(true)
    await wrapper.get('[data-testid="monitor-tab-alerts"]').trigger('click')
    expect(wrapper.find('[data-testid="alerts-stub"]').exists()).toBe(true)

    wrapper.unmount()
  })

  it('WikiView loads per-app tree, filters via ?q= search, renders safe Markdown, and creates a new page', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = adminUser
    const appContext = useAppContextStore()
    appContext.authorizedApps = [mockApp, { ...mockApp, id: 102, code: 'unified-payment', name: '统一支付网关' }]
    appContext.selectedAppId = 101
    mockRoute.path = '/wiki'

    const existingPage: bankApi.WikiPageItem = {
      id: 1,
      app_id: 101,
      parent_id: null,
      title: '核心账务部署 Runbook',
      slug: 'core-deploy-runbook',
      category: 'runbook',
      version: 3,
      updated_by: 'ops_bob',
      created_at: '2026-05-01T08:00:00Z',
      updated_at: '2026-05-01T10:00:00Z',
      content_md: '# 部署手册\n\n确认 **DM8** 主备状态。<script>alert(1)</script>',
      children: [],
    }

    const listWikiSpy = vi.spyOn(bankApi, 'listWikiPages').mockResolvedValue({
      app_id: 101,
      view: 'tree',
      total: 1,
      items: [existingPage],
    })
    vi.spyOn(bankApi, 'getWikiPage').mockResolvedValue(existingPage)
    const createWikiSpy = vi.spyOn(bankApi, 'createWikiPage').mockResolvedValue({
      id: 2,
      app_id: 101,
      parent_id: 1,
      title: '达梦主备切换应急预案',
      slug: 'dm8-failover',
      category: 'runbook',
      version: 1,
      updated_by: 'admin',
      created_at: '2026-05-01T11:00:00Z',
      updated_at: '2026-05-01T11:00:00Z',
      content_md: '## 切换步骤\n1. 检查主备同步延迟',
    })

    const wrapper = mount(WikiView, {
      attachTo: document.body,
      global: { plugins: [pinia] },
    })
    await flushPromises()

    expect(listWikiSpy).toHaveBeenCalledWith(expect.objectContaining({ app_id: 101, view: 'tree' }))
    expect(wrapper.text()).toContain('核心账务部署 Runbook')
    expect(wrapper.text()).toContain('v3')
    expect(wrapper.text()).toContain('ops_bob')
    // Ensure XSS script tag is escaped and never rendered as an executable element
    expect(wrapper.find('script').exists()).toBe(false)
    expect(wrapper.html()).not.toContain('<script>')

    // Keyword search ?q=
    await wrapper.get('[data-testid="wiki-search-input"]').setValue('DM8')
    await wrapper.get('[data-testid="wiki-search-btn"]').trigger('click')
    await flushPromises()
    expect(listWikiSpy).toHaveBeenLastCalledWith(expect.objectContaining({ app_id: 101, q: 'DM8' }))

    // Create & save new Wiki document
    await wrapper.get('[data-testid="wiki-new-page-btn"]').trigger('click')
    await wrapper.get('[data-testid="wiki-title-input"]').setValue('达梦主备切换应急预案')
    await wrapper.get('[data-testid="wiki-category-select"]').setValue('runbook')
    await wrapper.get('[data-testid="wiki-content-input"]').setValue('## 切换步骤\n1. 检查主备同步延迟')
    await wrapper.get('[data-testid="wiki-save-btn"]').trigger('click')
    await flushPromises()

    expect(createWikiSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        app_id: 101,
        title: '达梦主备切换应急预案',
        category: 'runbook',
        content_md: '## 切换步骤\n1. 检查主备同步延迟',
      }),
    )

    // Switching app via the header selector reloads Wiki tree for new app without cross-app residue
    listWikiSpy.mockResolvedValueOnce({ app_id: 102, view: 'tree', total: 0, items: [] })
    const appSwitch = wrapper.get('[data-testid="wiki-app-switch"]')
    await appSwitch.setValue('102')
    await flushPromises()
    expect(appContext.selectedAppId).toBe(102)
    expect(listWikiSpy).toHaveBeenLastCalledWith(expect.objectContaining({ app_id: 102, view: 'tree' }))
    expect(wrapper.text()).not.toContain('核心账务部署 Runbook')

    // Choosing the empty option returns to the authorized-app picker grid
    await appSwitch.setValue('')
    await flushPromises()
    expect(appContext.selectedAppId).toBeNull()
    expect(wrapper.text()).toContain('业务 Wiki 按应用隔离存储')
    expect(wrapper.text()).toContain('统一支付网关')

    wrapper.unmount()
  })

  it('SoftwarePackagesView filters by category, displays SHA256, registers/uploads via dual-mode modal, and triggers download', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = adminUser
    mockRoute.path = '/packages'

    const shaExternal = 'a'.repeat(64)
    const shaUpload = 'b'.repeat(64)
    const packagesList: bankApi.SoftwarePackageItem[] = [
      {
        id: 1,
        name: '达梦数据库 DM8 企业版',
        category: 'database',
        version: '8.1.3.140',
        os_arch: 'linux-x86_64',
        storage_mode: 'external_url',
        file_path: '',
        external_url: 'https://repo.bank.internal/db/dm8_x86.iso',
        file_size: 1_200_000_000,
        sha256: shaExternal,
        is_baseline: true,
        status: 'active',
        release_notes: '行内信创数据库基线版本',
        uploaded_by: 'admin',
        download_count: 14,
        created_at: '2026-05-01T00:00:00Z',
        updated_at: '2026-05-01T00:00:00Z',
      },
      {
        id: 2,
        name: 'Nginx 安全升级包',
        category: 'middleware_patch',
        version: '1.26.2',
        os_arch: 'linux-x86_64',
        storage_mode: 'upload',
        file_path: 'nginx-1.26.2.tar.gz',
        external_url: '',
        file_size: 18_874_368,
        sha256: shaUpload,
        is_baseline: false,
        status: 'active',
        release_notes: '国密补丁',
        uploaded_by: 'admin',
        download_count: 5,
        created_at: '2026-05-01T00:00:00Z',
        updated_at: '2026-05-01T00:00:00Z',
      },
    ]

    const listPkgSpy = vi.spyOn(bankApi, 'listPackages').mockResolvedValue(packagesList)
    const regExternalSpy = vi.spyOn(bankApi, 'registerExternalPackage').mockResolvedValue(packagesList[0])
    const uploadPkgSpy = vi.spyOn(bankApi, 'uploadPackage').mockResolvedValue(packagesList[1])
    const dlExternalSpy = vi.spyOn(bankApi, 'getExternalPackageDownload').mockResolvedValue({
      id: 1,
      name: '达梦数据库 DM8 企业版',
      version: '8.1.3.140',
      os_arch: 'linux-x86_64',
      storage_mode: 'external_url',
      download_url: 'https://repo.bank.internal/db/dm8_x86.iso',
      sha256: shaExternal,
      file_size: 1_200_000_000,
    })
    const dlUploadSpy = vi.spyOn(bankApi, 'downloadUploadedPackage').mockResolvedValue(undefined)
    const auditSpy = vi.spyOn(bankApi, 'listPackageDownloads').mockResolvedValue([
      {
        id: 1,
        package_id: 1,
        user_id: 1,
        username: 'admin',
        client_ip: '10.10.0.5',
        downloaded_at: '2026-05-01T10:00:00Z',
      },
    ])

    const wrapper = mount(SoftwarePackagesView, {
      attachTo: document.body,
      global: { plugins: [pinia] },
    })
    await flushPromises()

    expect(wrapper.text()).toContain('达梦数据库 DM8 企业版')
    expect(wrapper.text()).toContain(shaExternal)
    expect(wrapper.text()).toContain('推荐基线')

    // Category filter: database & baseline filter
    await wrapper.get('[data-testid="pkg-cat-database"]').trigger('click')
    await flushPromises()
    expect(listPkgSpy).toHaveBeenLastCalledWith(expect.objectContaining({ category: 'database' }))

    await wrapper.get('[data-testid="pkg-baseline-filter"]').setValue(true)
    await flushPromises()
    expect(listPkgSpy).toHaveBeenLastCalledWith(expect.objectContaining({ category: 'database', is_baseline: true }))

    // Admin download audit modal
    await wrapper.get('[data-testid="pkg-audit-btn-1"]').trigger('click')
    await flushPromises()
    expect(auditSpy).toHaveBeenCalledWith(1, 100)
    expect(document.body.textContent).toContain('10.10.0.5')
    document.body.querySelector<HTMLButtonElement>('button[aria-label="关闭对话框"]')?.click()
    await flushPromises()

    // Download external_url & upload packages
    await wrapper.get('[data-testid="pkg-download-1"]').trigger('click')
    await flushPromises()
    expect(dlExternalSpy).toHaveBeenCalledWith(1)

    await wrapper.get('[data-testid="pkg-download-2"]').trigger('click')
    await flushPromises()
    expect(dlUploadSpy).toHaveBeenCalledWith(2, expect.stringContaining('nginx'))

    // Open admin dual-mode add modal
    await wrapper.get('[data-testid="pkg-open-add-modal-btn"]').trigger('click')
    await flushPromises()
    const modal = document.body.querySelector('[data-testid="pkg-add-modal"]')
    expect(modal).not.toBeNull()

    // Mode 1: External NAS/Nexus URL registration
    const extBtn = document.body.querySelector<HTMLButtonElement>('[data-testid="pkg-mode-external"]')
    extBtn!.click()
    await flushPromises()

    const setModalField = (selector: string, val: string) => {
      const el = document.body.querySelector<HTMLInputElement | HTMLSelectElement>(selector)
      expect(el, `missing ${selector}`).not.toBeNull()
      el!.value = val
      el!.dispatchEvent(new Event('input', { bubbles: true }))
      el!.dispatchEvent(new Event('change', { bubbles: true }))
    }

    setModalField('[data-testid="pkg-form-name"]', '人大金仓 KingbaseES V8')
    setModalField('[data-testid="pkg-form-category"]', 'database')
    setModalField('[data-testid="pkg-form-version"]', 'V008R006C008')
    setModalField('[data-testid="pkg-external-url-input"]', 'https://nas.bank.local/db/kingbase-v8.iso')
    setModalField('[data-testid="pkg-sha256-input"]', 'c'.repeat(64))
    await flushPromises()

    document.body.querySelector<HTMLButtonElement>('[data-testid="pkg-submit-btn"]')!.click()
    await flushPromises()

    expect(regExternalSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        name: '人大金仓 KingbaseES V8',
        category: 'database',
        version: 'V008R006C008',
        external_url: 'https://nas.bank.local/db/kingbase-v8.iso',
        sha256: 'c'.repeat(64),
      }),
    )

    // Mode 2: Direct file upload
    await wrapper.get('[data-testid="pkg-open-add-modal-btn"]').trigger('click')
    await flushPromises()
    document.body.querySelector<HTMLButtonElement>('[data-testid="pkg-mode-upload"]')!.click()
    await flushPromises()

    const fileInput = document.body.querySelector<HTMLInputElement>('[data-testid="pkg-file-input"]')
    const pkgFile = new File(['binary-pkg'], 'redis-7.2.6.tar.gz', { type: 'application/gzip' })
    Object.defineProperty(fileInput!, 'files', { value: [pkgFile], configurable: true })
    fileInput!.dispatchEvent(new Event('change', { bubbles: true }))

    setModalField('[data-testid="pkg-form-name"]', 'Redis 安全升级包')
    setModalField('[data-testid="pkg-form-category"]', 'middleware_patch')
    setModalField('[data-testid="pkg-form-version"]', '7.2.6')
    await flushPromises()

    document.body.querySelector<HTMLButtonElement>('[data-testid="pkg-submit-btn"]')!.click()
    await flushPromises()

    expect(uploadPkgSpy).toHaveBeenCalledWith(
      pkgFile,
      expect.objectContaining({
        name: 'Redis 安全升级包',
        category: 'middleware_patch',
        version: '7.2.6',
      }),
    )

    wrapper.unmount()
  })

  it('GovernanceView renders pending permission requests and approves via reviewPermissionRequest', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = adminUser
    mockRoute.path = '/governance'

    const pendingList: bankApi.PermissionRequestItem[] = [
      {
        id: 31,
        app_id: 101,
        app_code: 'core-ledger',
        app_name: '核心账务系统',
        applicant_user_id: 5,
        applicant_username: 'dev_alice',
        role: 'ops',
        envs: 'preprod,prod',
        env_list: ['preprod', 'prod'],
        duration_days: 7,
        requested_expires_at: '2026-05-08T00:00:00Z',
        reason: '五一账务系统压测与发布值守',
        status: 'pending',
        reviewer_user_id: null,
        reviewer_username: '',
        review_comment: '',
        reviewed_at: null,
        created_at: '2026-05-01T08:00:00Z',
      },
    ]

    const listPendingSpy = vi.spyOn(bankApi, 'listPendingPermissionRequests').mockResolvedValue(pendingList)
    vi.spyOn(bankApi, 'listAppPermissionGrants').mockResolvedValue([])
    vi.spyOn(bankApi, 'listMyActivePermissions').mockResolvedValue([])
    vi.spyOn(bankApi, 'listMyApps').mockResolvedValue([mockApp])
    const reviewSpy = vi.spyOn(bankApi, 'reviewPermissionRequest').mockResolvedValue({
      ...pendingList[0],
      status: 'approved',
      reviewer_username: 'admin',
    })

    const wrapper = mount(GovernanceView, {
      attachTo: document.body,
      global: {
        plugins: [pinia],
        stubs: {
          UsersView: { template: '<div data-testid="users-stub">Users</div>' },
          AuditView: { template: '<div data-testid="audit-stub">Audit</div>' },
          ReleaseSettingsView: { template: '<div data-testid="settings-stub">Settings</div>' },
        },
      },
    })
    await flushPromises()

    expect(listPendingSpy).toHaveBeenCalled()
    expect(wrapper.text()).toContain('dev_alice')
    expect(wrapper.text()).toContain('核心账务系统')
    expect(wrapper.text()).toContain('五一账务系统压测与发布值守')

    await wrapper.get('[data-testid="perm-duration-31"]').setValue('14')
    await wrapper.get('[data-testid="perm-approve-31"]').trigger('click')
    await flushPromises()

    expect(reviewSpy).toHaveBeenCalledWith(
      31,
      expect.objectContaining({
        action: 'approve',
        duration_days: 14,
      }),
    )

    // Verify governance tabs switch cleanly
    await wrapper.get('[data-testid="gov-tab-users"]').trigger('click')
    expect(wrapper.find('[data-testid="users-stub"]').exists()).toBe(true)
    await wrapper.get('[data-testid="gov-tab-audit"]').trigger('click')
    expect(wrapper.find('[data-testid="audit-stub"]').exists()).toBe(true)
    await wrapper.get('[data-testid="gov-tab-settings"]').trigger('click')
    expect(wrapper.find('[data-testid="settings-stub"]').exists()).toBe(true)

    wrapper.unmount()
  })

  it('DashboardView keeps cluster overview and adds bank pending todos and maintenance calendar', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = adminUser
    const appContext = useAppContextStore()
    appContext.authorizedApps = [mockApp]
    appContext.unreadCount = 3

    const system = useSystemStore()
    const overview: DashboardData = {
      kpis: {
        total_nodes: 2,
        online_nodes: 2,
        warning_nodes: 0,
        critical_nodes: 0,
        offline_nodes: 0,
        unknown_nodes: 0,
        health_score: 100,
        avg_cpu: 28,
        avg_mem: 42,
        avg_disk: 31,
        total_net_in_mbps: 1.5,
        total_net_out_mbps: 1.1,
        firing_alerts_count: 0,
        total_batch_jobs: 4,
        total_audit_logs: 12,
      },
      timeseries: { timestamps: [], avg_cpu: [], avg_mem: [], total_io_mbps: [], total_net_mbps: [] },
      topology: { nodes: [], links: [] },
      heatmap: { hosts: [], metrics: [], data: [] },
      firing_alerts: [],
      server_time: '2026-05-01T10:00:00Z',
    }
    system.overview = overview
    vi.spyOn(system, 'loadOverview').mockResolvedValue(undefined)

    vi.spyOn(bankApi, 'listPendingPermissionRequests').mockResolvedValue([
      {
        id: 1,
        app_id: 101,
        app_code: 'core-ledger',
        app_name: '核心账务系统',
        applicant_user_id: 2,
        applicant_username: 'dev_alice',
        role: 'dev',
        envs: 'dev',
        env_list: ['dev'],
        duration_days: 7,
        requested_expires_at: null,
        reason: '联调',
        status: 'pending',
        reviewer_user_id: null,
        reviewer_username: '',
        review_comment: '',
        reviewed_at: null,
        created_at: null,
      },
    ])
    vi.spyOn(bankApi, 'listCollaborations').mockResolvedValue([
      {
        id: 10,
        app_id: 101,
        app_code: 'core-ledger',
        app_name: '核心账务系统',
        alert_event_id: 51,
        title: '核心库慢查询协同',
        severity: 'warning',
        status: 'open',
        summary: '',
        assignee_user_id: null,
        assignee_username: '',
        created_by: 'ops_bob',
        promoted_wiki_id: null,
        comment_count: 1,
        created_at: '2026-05-01T09:00:00Z',
        updated_at: '2026-05-01T09:00:00Z',
      },
    ])
    vi.spyOn(bankApi, 'listPipelineRuns').mockResolvedValue([])
    vi.spyOn(bankApi, 'listAppAnnouncements').mockResolvedValue([
      {
        id: 7,
        app_id: 101,
        title: '核心账务 V2.5 停机窗口公告',
        content: '凌晨 02:00-03:00 滚动升级',
        planned_update_time: '2026-05-10T02:00:00Z',
        env: 'prod',
        severity: 'warning',
        is_pinned: true,
        created_by: 'admin',
        created_at: '2026-05-01T08:00:00Z',
      },
    ])

    const wrapper = mount(DashboardView, {
      attachTo: document.body,
      global: { plugins: [pinia] },
    })
    await flushPromises()

    const summaryStrip = wrapper.get('[data-testid="bank-summary-strip"]')
    expect(summaryStrip.text()).toContain('待审批权限')
    expect(summaryStrip.text()).toContain('待处理告警协同')
    expect(summaryStrip.text()).toContain('已纳管业务系统')

    const cal = wrapper.get('[data-testid="dashboard-maintenance-calendar"]')
    expect(cal.text()).toContain('核心账务 V2.5 停机窗口公告')
    expect(cal.text()).toContain('核心账务系统')

    // Original monitoring KPIs remain intact
    expect(wrapper.text()).toContain('集群健康指数')
    expect(wrapper.text()).toContain('100%')

    wrapper.unmount()
  })
})
