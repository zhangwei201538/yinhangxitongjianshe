// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import InfraOpsView from '@/views/InfraOpsView.vue'
import ObservabilityCollabView from '@/views/ObservabilityCollabView.vue'
import * as infraApi from '@/api/infraOps'
import * as obsApi from '@/api/obsCollab'
import * as bankApi from '@/api/bankPlatform'
import * as itsmApi from '@/api/itsm'
import * as aiopsApi from '@/api/aiops'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import type { Role, User } from '@/api/types'

const mountedWrappers: Array<{ unmount: () => void }> = []
function trackMount<T extends { unmount: () => void }>(wrapper: T): T {
  mountedWrappers.push(wrapper)
  return wrapper
}

afterEach(() => {
  while (mountedWrappers.length > 0) {
    mountedWrappers.pop()?.unmount()
  }
})

const mockPush = vi.fn()
const mockRouterState = vi.hoisted(() => ({ fullPath: '/subsystems/infra' }))
vi.mock('vue-router', () => ({
  useRouter: () => ({
    push: mockPush,
    currentRoute: {
      get value() {
        return { fullPath: mockRouterState.fullPath }
      },
    },
  }),
}))

vi.mock('@/api/infraOps', () => ({
  fetchInfraClusters: vi.fn(),
  fetchInfraOverview: vi.fn(),
  fetchInfraHosts: vi.fn(),
  createInfraHost: vi.fn(),
  updateInfraHost: vi.fn(),
  deleteInfraHost: vi.fn(),
  inspectInfraHost: vi.fn(),
  inspectInfraHosts: vi.fn(),
  fetchInspections: vi.fn(),
  fetchDrDrills: vi.fn(),
  createDrDrill: vi.fn(),
  executeDrDrill: vi.fn(),
  rollbackDrDrill: vi.fn(),
  fetchMiddlewareParams: vi.fn(),
  createMiddlewareParam: vi.fn(),
  updateMiddlewareParam: vi.fn(),
  deleteMiddlewareParam: vi.fn(),
  fetchNetworkPolicies: vi.fn(),
  createNetworkPolicy: vi.fn(),
  updateNetworkPolicy: vi.fn(),
  deleteNetworkPolicy: vi.fn(),
}))

vi.mock('@/api/obsCollab', () => ({
  fetchObsOverview: vi.fn(),
  fetchObsRules: vi.fn(),
  createObsRule: vi.fn(),
  updateObsRule: vi.fn(),
  deleteObsRule: vi.fn(),
  evaluateObsRule: vi.fn(),
  fetchObsRoutingRules: vi.fn(),
  createObsRoutingRule: vi.fn(),
  updateObsRoutingRule: vi.fn(),
  deleteObsRoutingRule: vi.fn(),
  searchObsLogs: vi.fn(),
  fetchObsTraces: vi.fn(),
  fetchObsTrace: vi.fn(),
  fetchObsOncall: vi.fn(),
  updateObsOncall: vi.fn(),
  fetchObsIncidents: vi.fn(),
  fetchObsIncident: vi.fn(),
  createObsIncident: vi.fn(),
  updateObsIncidentStatus: vi.fn(),
  addObsIncidentTimeline: vi.fn(),
  addObsIncidentResponder: vi.fn(),
  ackObsIncidentResponder: vi.fn(),
  promoteObsIncidentToWiki: vi.fn(),
  fetchObsWiki: vi.fn(),
  createObsWiki: vi.fn(),
  updateObsWiki: vi.fn(),
  deleteObsWiki: vi.fn(),
}))

const clusters: infraApi.InfraCluster[] = [
  {
    id: 1,
    code: 'CL-CORE',
    name: '核心账务集群',
    description: '账务批处理与核心数据库',
    region: '张江 / 亦庄',
    host_count: 2,
    online_count: 1,
  },
  {
    id: 2,
    code: 'CL-PAY',
    name: '支付网关集群',
    description: '支付网关与开放接口',
    region: '张江 / 亦庄',
    host_count: 1,
    online_count: 1,
  },
]
const hosts: infraApi.InfraHost[] = [
  {
    id: 11,
    cluster_id: 1,
    hostname: 'core-batch-01',
    role: '核心批处理',
    ip: '10.20.32.21',
    port: 22,
    ssh_user: 'ops',
    conn_timeout: 10,
    tofu_policy: 'record',
    idc: '张江',
    env: '生产',
    spec: '32C / 256G',
    os_info: 'Kylin V10',
    key_state: 'trusted',
    fingerprint: 'b41e7c0d8a2f6935e1c4b7d0a9f26e33',
    latency_ms: 8,
    status: 'online',
    cpu_usage: 46,
    mem_usage: 61,
    disk_usage: 58,
    last_inspected_at: '2026-12-17T00:00:00Z',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-12-17T00:00:00Z',
  },
  {
    id: 12,
    cluster_id: 1,
    hostname: 'cache-redis-01',
    role: '缓存集群',
    ip: '10.20.35.8',
    port: 22,
    ssh_user: 'ops',
    conn_timeout: 10,
    tofu_policy: 'reject',
    idc: '张江',
    env: '生产',
    spec: '8C / 32G',
    os_info: 'Anolis 23',
    key_state: 'expired',
    fingerprint: 'c95e0a47f3d18b6e27a4c0f9d5b81372',
    latency_ms: 5,
    status: 'degraded',
    cpu_usage: 71,
    mem_usage: 84,
    disk_usage: 72,
    last_inspected_at: null,
    created_at: null,
    updated_at: null,
  },
]
const infraOverview: infraApi.InfraOverview = {
  hosts_total: 2,
  hosts_online: 1,
  hosts_degraded: 1,
  hosts_offline: 0,
  key_alerts: 1,
  gateway_routes: 4,
  network_policies: 3,
  middleware_params: 1,
  drills_total: 1,
  drills_completed: 0,
}
const inspections: infraApi.HostInspection[] = [
  {
    id: 31,
    host_id: 11,
    cluster_id: 1,
    hostname: 'core-batch-01',
    status: 'passed',
    summary: '巡检通过：连通性、SSH 指纹与资源水位均正常',
    metrics: { cpu_usage: 46, mem_usage: 61, disk_usage: 58 },
    issues: [],
    inspected_by: 'admin',
    inspected_at: '2026-12-17T00:00:00Z',
  },
]
const drills: infraApi.DrDrill[] = [
  {
    id: 21,
    code: 'DR-2026-001',
    cluster_id: 1,
    name: '核心账务同城双活切换演练',
    mode: 'switchover',
    status: 'planned',
    target_rpo_seconds: 0,
    target_rto_seconds: 300,
    actual_rpo_seconds: null,
    actual_rto_seconds: null,
    steps: [
      { name: '冻结生产写入并校验主备数据一致性', status: 'pending', at_seconds: null },
      { name: '切换 DNS / 负载均衡流量至灾备', status: 'pending', at_seconds: null },
    ],
    note: '待评审',
    created_by: 'admin',
    started_by: '',
    started_at: null,
    finished_at: null,
    created_at: '2026-12-16T00:00:00Z',
  },
]
const params: infraApi.MiddlewareParam[] = [
  {
    id: 41,
    cluster_id: 1,
    component: 'Nginx',
    instance: 'core-gw-01',
    env: '生产',
    param_key: 'worker_connections',
    param_value: '8192',
    unit: '连接',
    risk_level: 'high',
    description: '单 worker 最大并发连接数',
    updated_by: 'admin',
    created_at: null,
    updated_at: '2026-12-17T00:00:00Z',
  },
]
const policies: infraApi.NetworkPolicy[] = [
  {
    id: 51,
    cluster_id: 1,
    name: '核心区应用访问达梦主库',
    kind: 'network',
    source: '10.20.32.0/24',
    destination: '10.20.33.5',
    port: 5236,
    protocol: 'TCP',
    action: 'allow',
    priority: 10,
    tls_mode: '',
    enabled: true,
    description: '仅允许核心批处理网段访问',
    updated_by: 'admin',
    created_at: null,
    updated_at: null,
  },
  {
    id: 52,
    cluster_id: 1,
    name: 'batch.bank.internal 网关入口',
    kind: 'gateway',
    source: '0.0.0.0/0',
    destination: 'batch-scheduler:8082',
    port: 443,
    protocol: 'HTTPS',
    action: 'allow',
    priority: 100,
    tls_mode: '内部 CA · 自动续期',
    enabled: true,
    description: '',
    updated_by: 'admin',
    created_at: null,
    updated_at: null,
  },
]

const overview: obsApi.ObsOverview = {
  rules_total: 8,
  rules_enabled: 7,
  rules_firing: 3,
  rule_health_rate: 57.14,
  firing_by_severity: { P1: 2, P2: 1 },
  routing_rules_enabled: 3,
  logs_total: 12,
  traces_total: 3,
  open_incidents: 1,
  wiki_docs: 1,
  today_oncall: {
    id: 1,
    shift_date: '2026-12-17',
    day_label: '周四',
    primary_name: '周珂',
    secondary_name: '林默',
    phone_masked: '136****7731',
    shift_range: '09:00 – 次日 09:00',
    changed: false,
    change_note: '',
    changed_by: '',
    updated_at: null,
  },
}
const rules: obsApi.ObsAlertRule[] = [
  {
    id: 61,
    code: 'R-CBS-P99',
    name: '核心账务 P99 延迟',
    target: 'CBS',
    metric: 'http_request_duration_seconds_p99',
    operator: '>',
    threshold: 300,
    unit: 'ms',
    duration_seconds: 300,
    severity: 'P1',
    enabled: true,
    state: 'firing',
    channels: ['钉钉', '企微'],
    last_fired_at: '2026-12-17T01:00:00Z',
    created_by: 'admin',
    created_at: null,
    updated_at: null,
  },
  {
    id: 62,
    code: 'R-DW-DISK',
    name: '数据仓库磁盘水位',
    target: 'DW',
    metric: 'node_filesystem_used_percent',
    operator: '>',
    threshold: 80,
    unit: '%',
    duration_seconds: 600,
    severity: 'P2',
    enabled: true,
    state: 'ok',
    channels: ['企微'],
    last_fired_at: null,
    created_by: 'admin',
    created_at: null,
    updated_at: null,
  },
]
const routing: obsApi.ObsRoutingRule[] = [
  {
    id: 71,
    name: 'P1 核心告警即时路由',
    match_severity: 'P1',
    match_target: '',
    channels: ['钉钉', '企微'],
    dedup_window_seconds: 120,
    enabled: true,
    description: '2 分钟内相同指纹去重',
    updated_by: 'admin',
    created_at: null,
    updated_at: null,
  },
]
const logEntries: obsApi.ObsLogEntry[] = [
  {
    id: 81,
    ts: '2026-12-17T01:02:03Z',
    service: 'core-ledger',
    level: 'ERROR',
    message: 'TransactionTimeout: 转账交易 5s 超时',
    trace_id: 'tr-cbs-001',
    host: 'cbs-app-01',
  },
]
const traceSummary: obsApi.ObsTraceSummary[] = [
  {
    trace_id: 'tr-cbs-001',
    root_service: 'mobile-bank',
    root_operation: 'POST /api/v1/transfer',
    status: 'error',
    duration_ms: 612,
    span_count: 2,
    started_at: '2026-12-17T01:02:03Z',
    services: ['mobile-bank', 'core-ledger'],
  },
]
const traceDetail: obsApi.ObsTraceDetail = {
  ...traceSummary[0],
  spans: [
    {
      id: 91,
      trace_id: 'tr-cbs-001',
      span_id: 'span-1',
      parent_span_id: '',
      service: 'mobile-bank',
      operation: 'POST /api/v1/transfer',
      status: 'error',
      duration_ms: 612,
      started_at: '2026-12-17T01:02:03Z',
      attributes: { 'http.status_code': 504 },
    },
    {
      id: 92,
      trace_id: 'tr-cbs-001',
      span_id: 'span-2',
      parent_span_id: 'span-1',
      service: 'core-ledger',
      operation: 'ledger.transfer',
      status: 'error',
      duration_ms: 590,
      started_at: '2026-12-17T01:02:03.012Z',
      attributes: { pool: 'HikariPool-1' },
    },
  ],
}
const oncall: obsApi.ObsOncallShift[] = [overview.today_oncall!]
const incidentDetail: obsApi.ObsIncident = {
  id: 101,
  code: 'INC-DEMO-014',
  title: '核心账务系统交易 P99 延迟突增',
  severity: 'P1',
  status: 'investigating',
  summary: '核心账务转账链路 P99 由 180ms 升至 520ms，已定位为连接池参数变更并完成回滚。',
  commander: '王砚',
  owner: '周珂',
  impact: ['手机银行转账'],
  systems: ['CBS', 'PCC'],
  alert_rule_id: 61,
  created_by: 'admin',
  created_at: '2026-12-17T00:10:00Z',
  updated_at: '2026-12-17T01:00:00Z',
  resolved_at: null,
  promoted_wiki_id: null,
  timeline_count: 2,
  responder_count: 2,
  timeline: [
    {
      id: 111,
      kind: 'system',
      actor: 'Prometheus',
      text: '规则「核心账务 P99 延迟」触发：P99 = 520ms，持续 5 分钟',
      created_at: '2026-12-17T00:10:00Z',
    },
    { id: 112, kind: 'human', actor: '王砚', text: '认领事件并担任处置指挥', created_at: '2026-12-17T00:13:00Z' },
  ],
  responders: [
    { id: 121, name: '王砚', role: '处置指挥', team: 'SRE', state: 'acked', acked_at: '2026-12-17T00:13:00Z' },
    { id: 122, name: '李维', role: '核心账务', team: '核心研发一组', state: 'pending', acked_at: null },
  ],
}
const wikiDoc: obsApi.ObsWikiDoc = {
  id: 201,
  title: '核心账务系统应急手册（SOP）',
  category: 'sop',
  tags: ['CBS', 'P1'],
  summary: '覆盖交易超时与 P99 延迟突增的处置路径。',
  content_md: '# 核心账务系统应急手册\n\n## 快速判断\n查看 cbs_tx_success_rate。',
  source_incident_id: null,
  created_by: 'admin',
  created_at: '2026-12-01T00:00:00Z',
  updated_at: '2026-12-10T00:00:00Z',
}
const wikiDoc2: obsApi.ObsWikiDoc = {
  id: 202,
  title: '支付清算降级与熔断预案',
  category: 'runbook',
  tags: ['PCC', '降级'],
  summary: '下游超时时的分级降级策略。',
  content_md: '# 支付清算降级与熔断预案\n\n## 分级策略\n- L1：开启本地结果缓存',
  source_incident_id: null,
  created_by: 'admin',
  created_at: '2026-12-02T00:00:00Z',
  updated_at: '2026-12-11T00:00:00Z',
}

function authFor(role: Role) {
  const pinia = createPinia()
  setActivePinia(pinia)
  const auth = useAuthStore()
  const user: User = {
    id: 1,
    username: 'ops_zhang',
    full_name: '张伟',
    role,
    email: 'zhangwei@bank.internal',
    is_active: true,
    last_login_at: null,
  }
  auth.user = user
  return pinia
}

async function settle() {
  for (let i = 0; i < 6; i += 1) {
    await flushPromises()
    await new Promise((resolve) => setTimeout(resolve, 10))
  }
  await flushPromises()
}

async function waitForText(wrapper: { text(): string }, text: string) {
  await vi.waitFor(
    () => {
      expect(wrapper.text()).toContain(text)
    },
    { timeout: 3000, interval: 20 },
  )
  await flushPromises()
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.spyOn(itsmApi, 'fetchInboxUnreadCount').mockResolvedValue({
    unread_count: 0,
    p1_unclaimed_count: 0,
    source: 'live',
  })
  vi.spyOn(aiopsApi, 'fetchAiopsContext').mockResolvedValue({
    related_changes: [],
    similar_wikis: [],
    recommended_runbooks: [],
    source: 'live',
  })
  vi.mocked(infraApi.fetchInfraClusters).mockResolvedValue(clusters)
  vi.mocked(infraApi.fetchInfraOverview).mockResolvedValue(infraOverview)
  vi.mocked(infraApi.fetchInfraHosts).mockResolvedValue(hosts)
  vi.mocked(infraApi.fetchInspections).mockResolvedValue(inspections)
  vi.mocked(infraApi.fetchDrDrills).mockResolvedValue(drills)
  vi.mocked(infraApi.fetchMiddlewareParams).mockResolvedValue(params)
  vi.mocked(infraApi.fetchNetworkPolicies).mockResolvedValue(policies)

  vi.mocked(obsApi.fetchObsOverview).mockResolvedValue(overview)
  vi.mocked(obsApi.fetchObsRules).mockResolvedValue(rules)
  vi.mocked(obsApi.fetchObsRoutingRules).mockResolvedValue(routing)
  vi.mocked(obsApi.searchObsLogs).mockResolvedValue(logEntries)
  vi.mocked(obsApi.fetchObsTraces).mockResolvedValue(traceSummary)
  vi.mocked(obsApi.fetchObsTrace).mockResolvedValue(traceDetail)
  vi.mocked(obsApi.fetchObsOncall).mockResolvedValue(oncall)
  vi.mocked(obsApi.fetchObsIncidents).mockResolvedValue([incidentDetail])
  vi.mocked(obsApi.fetchObsIncident).mockResolvedValue(incidentDetail)
  vi.mocked(obsApi.fetchObsWiki).mockResolvedValue([wikiDoc])
})

describe('InfraOpsView 基础设施与运维中心', () => {
  it('operator 可见写操作入口，展示红黑壳、主机台账并可切换到中间件参数配置', async () => {
    const pinia = authFor('operator')
    const wrapper = trackMount(mount(InfraOpsView, { global: { plugins: [pinia], stubs: { teleport: true } } }))
    await settle()
    expect(wrapper.text()).toContain('基础设施与运维中心')
    expect(wrapper.text()).toContain('INFRASTRUCTURE & OPERATIONS CENTER')
    expect(wrapper.text()).toContain('张伟')
    expect(wrapper.text()).toContain('核心账务集群')
    expect(wrapper.text()).toContain('core-batch-01')
    expect(wrapper.text()).toContain('cache-redis-01')
    expect(wrapper.find('[data-testid="add-host-btn"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="infra-readonly-tip"]').exists()).toBe(false)

    const tab = wrapper.findAll('.bank-tab').find((b) => b.text().includes('中间件参数配置'))
    expect(tab).toBeTruthy()
    await tab!.trigger('click')
    await waitForText(wrapper, '中间件参数清单')
    expect(wrapper.text()).toContain('worker_connections')
    expect(wrapper.text()).toContain('8192')

    const editBtn = wrapper.findAll('button').find((b) => b.text() === '修改')
    expect(editBtn).toBeTruthy()
    await editBtn!.trigger('click')
    await waitForText(wrapper, '修改中间件参数')
    expect(wrapper.find('[role="dialog"]').text()).toContain('修改中间件参数')
    const valueInput = wrapper
      .findAll('[role="dialog"] input')
      .find((i) => (i.element as HTMLInputElement).value === '8192')
    expect(valueInput).toBeTruthy()
  })

  it('viewer 只读：不显示新增 / 修改 / 删除入口并给出只读提示', async () => {
    const pinia = authFor('viewer')
    const wrapper = trackMount(mount(InfraOpsView, { global: { plugins: [pinia] } }))
    await settle()
    expect(wrapper.find('[data-testid="infra-readonly-tip"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="add-host-btn"]').exists()).toBe(false)
    expect(
      wrapper.findAll('button').some((b) => b.text() === '编辑' || b.text() === '移除' || b.text() === '巡检'),
    ).toBe(false)
    expect(wrapper.text()).toContain('core-batch-01')
  })

  it('灾备演练与网络策略页签可渲染并触发执行动作', async () => {
    const pinia = authFor('operator')
    vi.mocked(infraApi.executeDrDrill).mockResolvedValue({
      ...drills[0],
      status: 'completed',
      actual_rto_seconds: 118,
      actual_rpo_seconds: 0,
      started_by: 'ops_zhang',
    })
    const wrapper = trackMount(mount(InfraOpsView, { global: { plugins: [pinia] } }))
    await settle()
    const drTab = wrapper.findAll('.bank-tab').find((b) => b.text().includes('灾备切换演练'))
    await drTab!.trigger('click')
    await waitForText(wrapper, '核心账务同城双活切换演练')
    expect(wrapper.text()).toContain('目标 RPO / RTO')
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    const execBtn = wrapper.findAll('button').find((b) => b.text() === '执行切换')
    expect(execBtn).toBeTruthy()
    await execBtn!.trigger('click')
    await settle()
    expect(infraApi.executeDrDrill).toHaveBeenCalledWith(21)

    const policyTab = wrapper.findAll('.bank-tab').find((b) => b.text().includes('网络与网关策略'))
    await policyTab!.trigger('click')
    await settle()
    expect(wrapper.text()).toContain('核心区应用访问达梦主库')
    expect(wrapper.text()).toContain('batch.bank.internal 网关入口')
    expect(wrapper.text()).toContain('内部 CA · 自动续期')
  })

  it('A-34 resolves ?tab= query deep-links and falls back invalid tab to cmdb', async () => {
    const pinia = authFor('operator')
    mockRouterState.fullPath = '/subsystems/infra?tab=dr-bcm'
    try {
      const wrapper = mount(InfraOpsView, {
        global: {
          plugins: [pinia],
          stubs: {
            DrBcmPanel: { template: '<div data-testid="dr-bcm-stub">灾备 BCM 工作台</div>' },
            SshView: { template: '<div data-testid="ssh-stub">Web 终端工作台</div>' },
          },
        },
      })
      await settle()
      expect(wrapper.find('[data-testid="dr-bcm-stub"]').exists()).toBe(true)
      wrapper.unmount()

      mockRouterState.fullPath = '/subsystems/infra?tab=ssh'
      const sshWrapper = mount(InfraOpsView, {
        global: {
          plugins: [pinia],
          stubs: {
            DrBcmPanel: { template: '<div data-testid="dr-bcm-stub">灾备 BCM 工作台</div>' },
            SshView: { template: '<div data-testid="ssh-stub">Web 终端工作台</div>' },
          },
        },
      })
      await settle()
      expect(sshWrapper.find('[data-testid="ssh-stub"]').exists()).toBe(true)
      sshWrapper.unmount()

      mockRouterState.fullPath = '/subsystems/infra?tab=not-a-tab'
      const fallbackWrapper = mount(InfraOpsView, { global: { plugins: [pinia] } })
      await settle()
      expect(fallbackWrapper.find('[data-testid="add-host-btn"]').exists()).toBe(true)
      fallbackWrapper.unmount()
    } finally {
      mockRouterState.fullPath = '/subsystems/infra'
    }
  })
})

describe('ObservabilityCollabView 可观测性与协同中心', () => {
  it('独立 obs 平台挂载时加载授权应用与通知（修复运营总览/业务 Wiki 空数据）', async () => {
    const pinia = authFor('operator')
    const appsSpy = vi.spyOn(bankApi, 'listMyApps').mockResolvedValue([])
    const notifSpy = vi.spyOn(bankApi, 'listNotifications').mockResolvedValue({ unread_count: 0, total: 0, items: [] })
    const appContext = useAppContextStore()
    const wrapper = trackMount(mount(ObservabilityCollabView, { global: { plugins: [pinia] } }))
    await settle()
    expect(appsSpy).toHaveBeenCalledTimes(1)
    expect(notifSpy).toHaveBeenCalledTimes(1)
    expect(appContext.authorizedApps).toEqual([])
    expect(wrapper.find('.bank-tabs').exists()).toBe(true)
  })

  it('A-22 支持通过 ?tab= 直达应急事件页签（待办跳转）', async () => {
    mockRouterState.fullPath = '/?tab=incident'
    try {
      const pinia = authFor('operator')
      const wrapper = trackMount(mount(ObservabilityCollabView, { global: { plugins: [pinia] } }))
      await settle()
      expect(wrapper.find('[data-testid="add-incident-btn"]').exists()).toBe(true)
      expect(wrapper.text()).toContain('INC-DEMO-014')
    } finally {
      mockRouterState.fullPath = '/subsystems/infra'
    }
  })

  it('operator 展示大盘、告警规则与路由、应急事件并可一键沉淀 Wiki', async () => {
    const pinia = authFor('operator')
    const promoted: obsApi.ObsIncident = { ...incidentDetail, promoted_wiki_id: 301 }
    vi.mocked(obsApi.promoteObsIncidentToWiki).mockResolvedValue({
      incident: promoted,
      wiki_doc: { ...wikiDoc, id: 301, title: '[故障复盘] 核心账务系统交易 P99 延迟突增', category: 'postmortem' },
      created: true,
    })
    const wrapper = trackMount(
      mount(ObservabilityCollabView, { global: { plugins: [pinia], stubs: { teleport: true } } }),
    )
    await settle()
    expect(wrapper.text()).toContain('可观测性与协同中心')
    expect(wrapper.text()).toContain('OBSERVABILITY & COLLABORATION HUB')
    expect(wrapper.text()).toContain('57.14')
    expect(wrapper.text()).toContain('核心账务 P99 延迟')
    expect(wrapper.text()).toContain('周珂')
    expect(wrapper.find('[data-testid="obs-readonly-tip"]').exists()).toBe(false)

    const alertsTab = wrapper.findAll('.bank-tab').find((b) => b.text().includes('告警规则与路由'))
    await alertsTab!.trigger('click')
    await waitForText(wrapper, '告警阈值规则')
    expect(wrapper.find('[data-testid="add-rule-btn"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('R-CBS-P99')
    expect(wrapper.text()).toContain('P1 核心告警即时路由')
    expect(wrapper.text()).toContain('http_request_duration_seconds_p99')

    const editRule = wrapper
      .findAll('.bank-table')[0]
      .findAll('button')
      .find((b) => b.text() === '编辑')
    expect(editRule).toBeTruthy()
    await editRule!.trigger('click')
    await waitForText(wrapper, '编辑告警阈值规则')
    expect(wrapper.find('[role="dialog"]').text()).toContain('编辑告警阈值规则')
    const ruleNameInput = wrapper.find('[role="dialog"] input[type="text"]')
    expect((ruleNameInput.element as HTMLInputElement).value).toBe('核心账务 P99 延迟')
    await wrapper.find('[role="dialog"] button[aria-label="关闭对话框"]').trigger('click')

    const incidentTab = wrapper.findAll('.bank-tab').find((b) => b.text().includes('应急协同与排班'))
    await incidentTab!.trigger('click')
    await waitForText(wrapper, '认领事件并担任处置指挥')
    expect(wrapper.text()).toContain('INC-DEMO-014')
    expect(wrapper.find('[data-testid="add-incident-btn"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('待响应')
    const promoteBtn = wrapper.findAll('button').find((b) => b.text().includes('一键沉淀 Wiki'))
    expect(promoteBtn).toBeTruthy()
    await promoteBtn!.trigger('click')
    await settle()
    expect(obsApi.promoteObsIncidentToWiki).toHaveBeenCalledWith(101, { extra_notes: '' })
    expect(wrapper.text()).toContain('已沉淀为复盘 Wiki 文档 #301')
    expect(wrapper.text()).toContain('查看复盘文档 #301')

    const wikiTab = wrapper.findAll('.bank-tab').find((b) => b.text().includes('复盘知识库'))
    await wikiTab!.trigger('click')
    await waitForText(wrapper, '核心账务系统应急手册（SOP）')
    expect(wrapper.text()).toContain('cbs_tx_success_rate')
  })

  it('日志与链路页签可检索日志并打开 Trace 瀑布详情', async () => {
    const pinia = authFor('viewer')
    const wrapper = trackMount(
      mount(ObservabilityCollabView, { global: { plugins: [pinia], stubs: { teleport: true } } }),
    )
    await settle()
    expect(wrapper.find('[data-testid="obs-readonly-tip"]').exists()).toBe(true)
    const logsTab = wrapper.findAll('.bank-tab').find((b) => b.text().includes('实时日志与链路'))
    await logsTab!.trigger('click')
    await waitForText(wrapper, 'TransactionTimeout: 转账交易 5s 超时')
    expect(wrapper.find('[data-testid="add-rule-btn"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('tr-cbs-001')
    expect(wrapper.text()).toContain('POST /api/v1/transfer')
    const traceBtn = wrapper
      .findAll('.bank-table')[1]
      .findAll('button')
      .find((b) => b.text() === 'tr-cbs-001')
    expect(traceBtn).toBeTruthy()
    await traceBtn!.trigger('click')
    await waitForText(wrapper, '链路详情 · tr-cbs-001')
    expect(wrapper.find('[role="dialog"]').text()).toContain('链路详情 · tr-cbs-001')
    expect(wrapper.find('[role="dialog"]').text()).toContain('调用链耗时瀑布')
    expect(wrapper.find('[role="dialog"]').text()).toContain('HikariPool-1')
    expect(wrapper.find('[role="dialog"]').text()).toContain('POST /api/v1/transfer')
    expect(wrapper.find('[role="dialog"]').findAll('.bank-waterfall-bar').length).toBe(2)
  })

  it('D-1 复盘知识库正文以安全 Markdown 渲染标题、列表与加粗，空正文保留提示', async () => {
    const markdownDoc: obsApi.ObsWikiDoc = {
      ...wikiDoc,
      id: 210,
      title: 'Markdown 复盘文档',
      content_md:
        '# 一级标题\n\n## 二级小节\n\n- 列表项一\n- **加粗列表项**\n\n<script>window.__wikiXss = 1</script>\n<img src=x onerror="window.__wikiXss = 2">',
    }
    vi.mocked(obsApi.fetchObsWiki).mockResolvedValue([markdownDoc])
    const pinia = authFor('operator')
    const wrapper = trackMount(mount(ObservabilityCollabView, { global: { plugins: [pinia] } }))
    await settle()
    const wikiTab = wrapper.findAll('.bank-tab').find((b) => b.text().includes('复盘知识库'))
    await wikiTab!.trigger('click')
    await waitForText(wrapper, '一级标题')
    const content = wrapper.find('.bank-wiki-content')
    expect(content.exists()).toBe(true)
    expect(content.find('h1').text()).toBe('一级标题')
    expect(content.find('h2').text()).toBe('二级小节')
    const items = content.findAll('li')
    expect(items.length).toBe(2)
    expect(items[0].text()).toContain('列表项一')
    expect(items[1].text()).toContain('加粗列表项')
    expect(items[1].find('strong').text()).toBe('加粗列表项')
    // 原始 Markdown 标记不再直接显示，且危险标签不会成为可执行 DOM 节点
    expect(content.text()).not.toContain('# 一级标题')
    expect(content.text()).not.toContain('## 二级小节')
    expect(content.text()).not.toContain('- 列表项一')
    expect(content.find('script').exists()).toBe(false)
    expect(content.find('img').exists()).toBe(false)
    expect(content.find('[onerror]').exists()).toBe(false)
    expect((window as unknown as Record<string, unknown>).__wikiXss).toBeUndefined()

    // 空正文：保留明确提示，不渲染 Markdown 容器
    vi.mocked(obsApi.fetchObsWiki).mockResolvedValue([{ ...wikiDoc, id: 211, title: '空正文文档', content_md: '' }])
    const emptyPinia = authFor('viewer')
    const emptyWrapper = trackMount(mount(ObservabilityCollabView, { global: { plugins: [emptyPinia] } }))
    await settle()
    const emptyTab = emptyWrapper.findAll('.bank-tab').find((b) => b.text().includes('复盘知识库'))
    await emptyTab!.trigger('click')
    await waitForText(emptyWrapper, '（文档正文为空）')
    expect(emptyWrapper.text()).toContain('（文档正文为空）')
    expect(emptyWrapper.find('.bank-wiki-content').exists()).toBe(false)
  })

  it('D-2 追加处置进展、确认响应、添加响应人成功后均有明确提示', async () => {
    vi.mocked(obsApi.addObsIncidentTimeline).mockResolvedValue({
      id: 113,
      kind: 'human',
      actor: '张伟',
      text: '已回滚连接池配置',
      created_at: '2026-12-17T01:05:00Z',
    })
    vi.mocked(obsApi.ackObsIncidentResponder).mockResolvedValue({
      id: 122,
      name: '李维',
      role: '核心账务',
      team: '核心研发一组',
      state: 'acked',
      acked_at: '2026-12-17T01:06:00Z',
    })
    vi.mocked(obsApi.addObsIncidentResponder).mockResolvedValue({
      id: 123,
      name: '赵敏',
      role: '处置成员',
      team: '网络组',
      state: 'pending',
      acked_at: null,
    })
    const pinia = authFor('operator')
    const wrapper = trackMount(mount(ObservabilityCollabView, { global: { plugins: [pinia] } }))
    await settle()
    const incidentTab = wrapper.findAll('.bank-tab').find((b) => b.text().includes('应急协同与排班'))
    await incidentTab!.trigger('click')
    await waitForText(wrapper, '追加进展')

    const timelineInput = wrapper.find('input[placeholder="记录处置进展、回滚结果或 @协作人"]')
    expect(timelineInput.exists()).toBe(true)
    await timelineInput.setValue('已回滚连接池配置')
    const timelineForm = wrapper.find('form.bank-inline-edit')
    expect(timelineForm.exists()).toBe(true)
    expect(timelineForm.find('button[type="submit"]').text()).toBe('追加进展')
    await timelineForm.trigger('submit.prevent')
    await settle()
    expect(obsApi.addObsIncidentTimeline).toHaveBeenCalledWith(101, { kind: 'human', text: '已回滚连接池配置' })
    expect(wrapper.text()).toContain('处置进展已追加')

    const ackBtn = wrapper.findAll('button').find((b) => b.text() === '确认响应')
    expect(ackBtn).toBeTruthy()
    await ackBtn!.trigger('click')
    await settle()
    expect(obsApi.ackObsIncidentResponder).toHaveBeenCalledWith(101, 122)
    expect(wrapper.text()).toContain('响应人已确认响应')

    const nameInput = wrapper.find('input[placeholder="姓名"]')
    const teamInput = wrapper.find('input[placeholder="所属团队"]')
    await nameInput.setValue('赵敏')
    await teamInput.setValue('网络组')
    const addBtn = wrapper.findAll('button').find((b) => b.text() === '添加响应人')
    expect(addBtn).toBeTruthy()
    await addBtn!.trigger('click')
    await settle()
    expect(obsApi.addObsIncidentResponder).toHaveBeenCalledWith(101, { name: '赵敏', role: '处置成员', team: '网络组' })
    expect(wrapper.text()).toContain('响应人已添加')
  })

  it('D-3 知识库计数在搜索/分类筛选与恢复空筛选后语义清晰', async () => {
    const allWikiDocs = [wikiDoc, wikiDoc2]
    vi.mocked(obsApi.fetchObsWiki).mockImplementation(async (params: Record<string, string> = {}) => {
      const q = (params.query || '').trim().toLowerCase()
      const category = params.category || ''
      return allWikiDocs.filter((doc) => {
        if (category && doc.category !== category) return false
        if (q && !`${doc.title} ${doc.summary} ${doc.content_md}`.toLowerCase().includes(q)) return false
        return true
      })
    })
    const pinia = authFor('operator')
    const wrapper = trackMount(mount(ObservabilityCollabView, { global: { plugins: [pinia] } }))
    await settle()
    const wikiTab = wrapper.findAll('.bank-tab').find((b) => b.text().includes('复盘知识库'))
    await wikiTab!.trigger('click')
    await waitForText(wrapper, '共 2 篇')
    expect(wrapper.text()).toContain('共 2 篇')

    const searchInput = wrapper.find('input[placeholder="搜索标题 / 摘要 / 正文"]')
    const searchBtn = wrapper.findAll('button').find((b) => b.text() === '检索')
    await searchInput.setValue('支付')
    await searchBtn!.trigger('click')
    await settle()
    expect(obsApi.fetchObsWiki).toHaveBeenLastCalledWith({ query: '支付', category: '' })
    expect(wrapper.text()).toContain('当前筛选命中 1 篇')
    expect(wrapper.text()).not.toContain('1 / 1 篇')

    await searchInput.setValue('不存在的关键字')
    await searchBtn!.trigger('click')
    await settle()
    expect(wrapper.text()).toContain('当前筛选命中 0 篇')
    expect(wrapper.text()).toContain('没有匹配的知识文档。')

    await searchInput.setValue('')
    await searchBtn!.trigger('click')
    await settle()
    expect(wrapper.text()).toContain('共 2 篇')

    const categorySelect = wrapper.find('select[aria-label="知识文档分类"]')
    await categorySelect.setValue('runbook')
    await settle()
    expect(wrapper.text()).toContain('当前筛选命中 1 篇')
    expect(wrapper.text()).toContain('支付清算降级与熔断预案')
    await categorySelect.setValue('')
    await settle()
    expect(wrapper.text()).toContain('共 2 篇')
  })
})
