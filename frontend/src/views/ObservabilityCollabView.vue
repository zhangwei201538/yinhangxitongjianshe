<script setup lang="ts">
import { computed, defineAsyncComponent, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import BankOpsShell, { type BankSidebarItem, type BankTabItem } from '@/components/BankOpsShell.vue'
import SafeMarkdownView from '@/components/SafeMarkdownView.vue'

const DashboardView = defineAsyncComponent(() => import('@/views/DashboardView.vue'))
const MonitorCollabView = defineAsyncComponent(() => import('@/views/MonitorCollabView.vue'))
const WikiView = defineAsyncComponent(() => import('@/views/WikiView.vue'))
import { useAuthStore } from '@/stores/auth'
import {
  ackObsIncidentResponder,
  addObsIncidentResponder,
  addObsIncidentTimeline,
  createObsIncident,
  createObsRoutingRule,
  createObsRule,
  createObsWiki,
  deleteObsRoutingRule,
  deleteObsRule,
  deleteObsWiki,
  evaluateObsRule,
  fetchObsIncident,
  fetchObsIncidents,
  fetchObsOncall,
  fetchObsOverview,
  fetchObsRoutingRules,
  fetchObsRules,
  fetchObsTrace,
  fetchObsTraces,
  fetchObsWiki,
  promoteObsIncidentToWiki,
  searchObsLogs,
  updateObsIncidentStatus,
  updateObsOncall,
  updateObsRoutingRule,
  updateObsRule,
  updateObsWiki,
  type ObsAlertRule,
  type ObsIncident,
  type ObsLogEntry,
  type ObsOncallShift,
  type ObsOverview,
  type ObsRoutingRule,
  type ObsTraceDetail,
  type ObsTraceSummary,
  type ObsWikiDoc,
} from '@/api/obsCollab'

type TabId = 'dashboard' | 'logs' | 'alerts' | 'incident' | 'wiki' | 'ops-overview' | 'monitor-collab' | 'legacy-wiki'

const router = useRouter()
const auth = useAuthStore()
const canWrite = computed(() => auth.can('operator'))
const isAdmin = computed(() => auth.can('admin'))

function resolveInitialTab(): TabId {
  const fullPath = router?.currentRoute?.value?.fullPath || window.location.pathname || ''
  const path = fullPath.split('?')[0]
  if (path === '/dashboard') return 'ops-overview'
  if (path === '/monitor-collab' || path === '/observability' || path === '/alerts') return 'monitor-collab'
  if (path === '/wiki') return 'legacy-wiki'
  return 'dashboard'
}

const activeTab = ref<TabId>(resolveInitialTab())
watch(
  () => router?.currentRoute?.value?.fullPath,
  () => {
    const path = (router?.currentRoute?.value?.fullPath || '').split('?')[0]
    if (path === '/dashboard') activeTab.value = 'ops-overview'
    else if (path === '/monitor-collab' || path === '/observability' || path === '/alerts')
      activeTab.value = 'monitor-collab'
    else if (path === '/wiki') activeTab.value = 'legacy-wiki'
  },
)
const activeApp = ref('all')
const loading = ref(false)
const busy = ref('')
const flash = ref<{ tone: 'ok' | 'bad'; text: string } | null>(null)

const overview = ref<ObsOverview | null>(null)
const rules = ref<ObsAlertRule[]>([])
const routingRules = ref<ObsRoutingRule[]>([])
const logs = ref<ObsLogEntry[]>([])
const traces = ref<ObsTraceSummary[]>([])
const oncall = ref<ObsOncallShift[]>([])
const incidents = ref<ObsIncident[]>([])
const wikiDocs = ref<ObsWikiDoc[]>([])
const knownServices = ref<string[]>([])

const logFilters = reactive({ service: 'all', level: 'all', keyword: '', trace_id: '' })
const traceFilters = reactive({ service: 'all', status: 'all' })
const wikiQuery = reactive({ query: '', category: '' })

const tabs = computed<BankTabItem[]>(() => [
  { id: 'dashboard', label: '指标监控大盘' },
  { id: 'logs', label: '实时日志与链路' },
  { id: 'alerts', label: '告警规则与路由', badge: overview.value?.rules_firing || undefined },
  { id: 'incident', label: '应急协同与排班' },
  { id: 'wiki', label: '复盘知识库' },
  { id: 'ops-overview', label: '运营总览' },
  { id: 'monitor-collab', label: '监控协同' },
  { id: 'legacy-wiki', label: '业务 Wiki' },
])

const sidebarItems = computed<BankSidebarItem[]>(() => {
  const targets = Array.from(new Set(rules.value.map((r) => r.target).filter(Boolean)))
  return [
    { id: 'all', name: '全局聚合视角', code: 'ALL · 全部监控目标', count: rules.value.length },
    ...targets.map((t) => ({
      id: t,
      name: targetName(t),
      code: t,
      count: rules.value.filter((r) => r.target === t).length,
    })),
  ]
})
const sideFootLines = computed(() => [
  '生产环境 · 上海 / 北京双活',
  `今日值班：${overview.value?.today_oncall?.primary_name || '未排班'}`,
  `规则健康率 ${overview.value?.rule_health_rate ?? 100}% · 触发中 ${overview.value?.rules_firing ?? 0} 条`,
])
const pageMeta = computed(() => {
  const map: Record<TabId, { title: string; desc: string }> = {
    dashboard: { title: '指标监控大盘', desc: '全行核心系统运行态势 · 告警规则健康度 · 生效路由与当日值班' },
    logs: { title: '实时日志与链路追踪', desc: '按服务、级别与关键字检索日志 · 通过 Trace 串联分布式调用链与耗时瀑布' },
    alerts: { title: '告警阈值与路由规则', desc: '阈值比较条件、持续窗口、告警分级、通知渠道与去重路由集中配置' },
    incident: {
      title: '应急协同与值班排班',
      desc: '事件处置指挥、响应人确认、时间线记录、恢复关闭与一键沉淀复盘 Wiki',
    },
    wiki: { title: '复盘知识库', desc: '应急手册、处置预案与告警沉淀的 Postmortem 文档统一检索' },
    'ops-overview': { title: '运营总览与待办看板', desc: '全局业务健康度、发布审批待办、拓扑与热力图下钻' },
    'monitor-collab': { title: '监控与协同工作台', desc: '可观测指标、告警事件与应急协同联动视图' },
    'legacy-wiki': { title: '业务系统 Wiki', desc: '业务系统知识文档、架构说明与运维 SOP 检索' },
  }
  return map[activeTab.value]
})

function targetName(code: string): string {
  const names: Record<string, string> = {
    CBS: '核心账务系统',
    PCC: '支付清算平台',
    RISK: '反欺诈引擎',
    DW: '数据仓库',
    MQ: '消息中台',
    MB: '手机银行',
    IAM: '统一认证',
    ECIF: '客户主数据',
    TELLER: '柜面系统',
    EB: '网上银行',
    LOS: '信贷审批',
    OPENAPI: '开放银行网关',
    GLOBAL: '全局聚合视角',
  }
  return names[code] || code
}
function fmtTime(value: string | null | undefined, withSeconds = false): string {
  if (!value) return '—'
  const d = new Date(value)
  if (Number.isNaN(d.getTime())) return '—'
  const p = (n: number) => String(n).padStart(2, '0')
  const base = `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
  return withSeconds ? `${base}:${p(d.getSeconds())}` : base
}
function fmtDuration(seconds: number): string {
  if (seconds % 60 === 0 && seconds >= 60) return `${seconds / 60} 分钟`
  return `${seconds} 秒`
}
function fmtMs(ms: number): string {
  return ms >= 1000 ? `${(ms / 1000).toFixed(2)} s` : `${Math.round(ms)} ms`
}
function errorMessage(err: unknown): string {
  return err instanceof Error ? err.message : '操作失败，请稍后重试'
}
function notify(text: string, tone: 'ok' | 'bad' = 'ok') {
  flash.value = { tone, text }
}

const SEVERITY_TONE: Record<string, string> = { P1: 'bad', P2: 'warn', P3: 'info', P4: 'neutral' }
const INCIDENT_STATUS: Record<string, { label: string; tone: string }> = {
  open: { label: '待认领', tone: 'bad' },
  investigating: { label: '处置中', tone: 'warn' },
  resolved: { label: '已恢复', tone: 'ok' },
}
const LEVEL_TONE: Record<string, string> = {
  ERROR: 'bad',
  CRITICAL: 'bad',
  WARN: 'warn',
  INFO: 'info',
  DEBUG: 'neutral',
}
const WIKI_CATEGORY: Record<string, string> = {
  sop: '应急手册',
  runbook: '处置预案',
  postmortem: '故障复盘',
  faq: '常见问题',
}
const TIMELINE_KIND: Record<string, string> = { system: '系统', notify: '通知', human: '人工', comms: '协同' }
const CHANNEL_OPTIONS = ['钉钉', '企微', '短信', '邮件', 'Webhook']

const filteredRules = computed(() =>
  activeApp.value === 'all' ? rules.value : rules.value.filter((r) => r.target === activeApp.value),
)
const firingRules = computed(() => rules.value.filter((r) => r.enabled && r.state === 'firing'))
const recentIncidents = computed(() => incidents.value.slice(0, 4))
const filteredWiki = computed(() => {
  const q = wikiQuery.query.trim().toLowerCase()
  return wikiDocs.value.filter((doc) => {
    if (wikiQuery.category && doc.category !== wikiQuery.category) return false
    if (q && !`${doc.title} ${doc.summary} ${doc.tags.join(' ')} ${doc.content_md}`.toLowerCase().includes(q))
      return false
    return true
  })
})
const wikiFilterActive = computed(() => Boolean(wikiQuery.query.trim() || wikiQuery.category))
const wikiCountLabel = computed(() =>
  wikiFilterActive.value ? `当前筛选命中 ${filteredWiki.value.length} 篇` : `共 ${filteredWiki.value.length} 篇`,
)
const firingBreakdown = computed(() => {
  const entries: Array<[string, number]> = Object.entries(overview.value?.firing_by_severity || {})
  return entries.length ? entries : ([['无触发告警', 0]] as Array<[string, number]>)
})
const maxFiring = computed(() => Math.max(1, ...firingBreakdown.value.map(([, n]) => n)))

async function loadOverview() {
  overview.value = await fetchObsOverview()
}
async function loadRules() {
  rules.value = await fetchObsRules()
}
async function loadRouting() {
  routingRules.value = await fetchObsRoutingRules()
}
async function loadLogs(updateServices = false) {
  const params: Record<string, string> = {
    service: logFilters.service,
    level: logFilters.level,
    keyword: logFilters.keyword,
    trace_id: logFilters.trace_id,
  }
  logs.value = await searchObsLogs(params)
  if (updateServices) knownServices.value = Array.from(new Set(logs.value.map((l) => l.service))).sort()
}
async function loadTraces() {
  traces.value = await fetchObsTraces({ service: traceFilters.service, status: traceFilters.status })
}
async function loadOncall() {
  oncall.value = await fetchObsOncall()
}
async function loadIncidents() {
  incidents.value = await fetchObsIncidents()
}
async function loadWiki() {
  wikiDocs.value = await fetchObsWiki({ query: wikiQuery.query, category: wikiQuery.category })
  if (selectedWikiId.value !== null) {
    const fresh = wikiDocs.value.find((d) => d.id === selectedWikiId.value)
    if (fresh) selectedWiki.value = fresh
    else if (wikiDocs.value.length) selectWiki(wikiDocs.value[0])
  } else if (wikiDocs.value.length && !selectedWiki.value) {
    selectWiki(wikiDocs.value[0])
  }
}

async function refreshAll() {
  loading.value = true
  try {
    await Promise.all([
      loadOverview(),
      loadRules(),
      loadRouting(),
      loadLogs(true),
      loadTraces(),
      loadOncall(),
      loadIncidents(),
      loadWiki(),
    ])
    if (incidents.value.length && selectedIncidentId.value === null) await selectIncident(incidents.value[0].id)
  } catch (err) {
    notify(errorMessage(err), 'bad')
  } finally {
    loading.value = false
  }
}

async function refreshTab(tab: TabId) {
  try {
    if (tab === 'dashboard') await Promise.all([loadOverview(), loadRules(), loadIncidents()])
    else if (tab === 'logs') await Promise.all([loadLogs(), loadTraces()])
    else if (tab === 'alerts') await Promise.all([loadRules(), loadRouting(), loadOverview()])
    else if (tab === 'incident') await Promise.all([loadIncidents(), loadOncall(), loadOverview()])
    else if (tab === 'wiki') await loadWiki()
  } catch (err) {
    notify(errorMessage(err), 'bad')
  }
}

function selectTab(id: string) {
  activeTab.value = id as TabId
  flash.value = null
  void refreshTab(activeTab.value)
}
function selectApp(id: string | number) {
  activeApp.value = String(id)
  if (activeTab.value === 'logs') {
    traceFilters.service = 'all'
  }
}

// ---------------------------------------------------------------------------
// Logs & traces
// ---------------------------------------------------------------------------
const traceDetail = ref<ObsTraceDetail | null>(null)
const traceModal = ref(false)
const traceError = ref('')
async function openTrace(traceId: string) {
  if (!traceId) return
  traceError.value = ''
  busy.value = `trace-${traceId}`
  try {
    traceDetail.value = await fetchObsTrace(traceId)
    traceModal.value = true
  } catch (err) {
    traceError.value = errorMessage(err)
    notify(traceError.value, 'bad')
  } finally {
    busy.value = ''
  }
}
async function filterByTrace(traceId: string) {
  logFilters.trace_id = traceId
  activeTab.value = 'logs'
  try {
    await loadLogs()
  } catch (err) {
    notify(errorMessage(err), 'bad')
  }
  await openTrace(traceId)
}
async function applyLogFilters() {
  busy.value = 'logs'
  try {
    await loadLogs()
  } catch (err) {
    notify(errorMessage(err), 'bad')
  } finally {
    busy.value = ''
  }
}
function resetLogFilters() {
  logFilters.service = 'all'
  logFilters.level = 'all'
  logFilters.keyword = ''
  logFilters.trace_id = ''
  void applyLogFilters()
}
async function applyTraceFilters() {
  busy.value = 'traces'
  try {
    await loadTraces()
  } catch (err) {
    notify(errorMessage(err), 'bad')
  } finally {
    busy.value = ''
  }
}
const traceBounds = computed(() => {
  const spans = traceDetail.value?.spans || []
  if (!spans.length) return { min: 0, total: 1 }
  const starts = spans.map((s) => new Date(s.started_at || 0).getTime())
  const min = Math.min(...starts)
  const max = Math.max(...starts.map((t, i) => t + spans[i].duration_ms))
  return { min, total: Math.max(1, max - min) }
})
function barStyle(span: { started_at: string | null; duration_ms: number }) {
  const start = new Date(span.started_at || 0).getTime()
  const left = Math.max(0, ((start - traceBounds.value.min) / traceBounds.value.total) * 100)
  const width = Math.max(1.2, (span.duration_ms / traceBounds.value.total) * 100)
  return { left: `${left}%`, width: `${Math.min(100 - left, width)}%` }
}

// ---------------------------------------------------------------------------
// Rules & routing
// ---------------------------------------------------------------------------
const ruleModal = ref(false)
const editingRuleId = ref<number | null>(null)
const ruleError = ref('')
const ruleForm = reactive({
  name: '',
  target: 'CBS',
  metric: '',
  operator: '>',
  threshold: 0,
  unit: '',
  duration_seconds: 300,
  severity: 'P2',
  enabled: true,
  channels: ['钉钉'] as string[],
})
function openRuleModal(rule?: ObsAlertRule) {
  ruleError.value = ''
  editingRuleId.value = rule?.id ?? null
  Object.assign(
    ruleForm,
    rule
      ? {
          name: rule.name,
          target: rule.target,
          metric: rule.metric,
          operator: rule.operator,
          threshold: rule.threshold,
          unit: rule.unit,
          duration_seconds: rule.duration_seconds,
          severity: rule.severity,
          enabled: rule.enabled,
          channels: [...rule.channels],
        }
      : {
          name: '',
          target: activeApp.value !== 'all' ? activeApp.value : 'CBS',
          metric: '',
          operator: '>',
          threshold: 0,
          unit: '',
          duration_seconds: 300,
          severity: 'P2',
          enabled: true,
          channels: ['钉钉'],
        },
  )
  ruleModal.value = true
}
async function saveRule() {
  ruleError.value = ''
  if (!ruleForm.name.trim() || !ruleForm.metric.trim() || !ruleForm.target.trim()) {
    ruleError.value = '规则名称、监控目标与指标名称为必填项'
    return
  }
  if (!Number.isFinite(Number(ruleForm.threshold))) {
    ruleError.value = '阈值必须为有效数值'
    return
  }
  try {
    const payload = {
      ...ruleForm,
      threshold: Number(ruleForm.threshold),
      duration_seconds: Number(ruleForm.duration_seconds),
    }
    if (editingRuleId.value !== null) {
      await updateObsRule(editingRuleId.value, payload)
      notify(`告警规则「${ruleForm.name}」已更新`)
    } else {
      await createObsRule(payload)
      notify(`告警规则「${ruleForm.name}」已创建`)
    }
    ruleModal.value = false
    await Promise.all([loadRules(), loadOverview()])
  } catch (err) {
    ruleError.value = errorMessage(err)
  }
}
async function toggleRule(rule: ObsAlertRule) {
  if (!canWrite.value) return
  try {
    await updateObsRule(rule.id, { enabled: !rule.enabled })
    notify(`规则「${rule.name}」已${rule.enabled ? '停用' : '启用'}`)
    await Promise.all([loadRules(), loadOverview()])
  } catch (err) {
    notify(errorMessage(err), 'bad')
  }
}
async function removeRule(rule: ObsAlertRule) {
  if (!isAdmin.value || !window.confirm(`确认删除告警规则「${rule.name}」？`)) return
  try {
    await deleteObsRule(rule.id)
    notify(`告警规则「${rule.name}」已删除`)
    await Promise.all([loadRules(), loadOverview()])
  } catch (err) {
    notify(errorMessage(err), 'bad')
  }
}

const evalModal = ref(false)
const evalRule = ref<ObsAlertRule | null>(null)
const evalForm = reactive({ value: 0, create_incident: false })
const evalResult = ref('')
const evalError = ref('')
function openEvalModal(rule: ObsAlertRule) {
  evalRule.value = rule
  evalForm.value = rule.threshold
  evalForm.create_incident = false
  evalResult.value = ''
  evalError.value = ''
  evalModal.value = true
}
async function submitEvaluate() {
  if (!evalRule.value) return
  evalError.value = ''
  evalResult.value = ''
  try {
    const res = await evaluateObsRule(evalRule.value.id, {
      value: Number(evalForm.value),
      create_incident: evalForm.create_incident,
    })
    const routes = res.matched_routing_rules.map((r) => `${r.name} → ${r.channels.join('/')}`).join('；')
    evalResult.value = res.firing
      ? `触发告警：${res.rule.metric} = ${evalForm.value}${res.rule.unit}，命中 ${res.matched_routing_rules.length} 条路由${routes ? `（${routes}）` : ''}${res.incident ? `；事件 ${res.incident.code}` : ''}`
      : `未触发：${res.rule.metric} = ${evalForm.value}${res.rule.unit}，规则保持正常状态`
    await Promise.all([loadRules(), loadOverview(), loadIncidents()])
  } catch (err) {
    evalError.value = errorMessage(err)
  }
}

const routingModal = ref(false)
const editingRoutingId = ref<number | null>(null)
const routingError = ref('')
const routingForm = reactive({
  name: '',
  match_severity: '',
  match_target: '',
  channels: ['钉钉'] as string[],
  dedup_window_seconds: 300,
  enabled: true,
  description: '',
})
function openRoutingModal(route?: ObsRoutingRule) {
  routingError.value = ''
  editingRoutingId.value = route?.id ?? null
  Object.assign(
    routingForm,
    route
      ? {
          name: route.name,
          match_severity: route.match_severity,
          match_target: route.match_target,
          channels: [...route.channels],
          dedup_window_seconds: route.dedup_window_seconds,
          enabled: route.enabled,
          description: route.description,
        }
      : {
          name: '',
          match_severity: '',
          match_target: '',
          channels: ['钉钉'],
          dedup_window_seconds: 300,
          enabled: true,
          description: '',
        },
  )
  routingModal.value = true
}
async function saveRouting() {
  routingError.value = ''
  if (!routingForm.name.trim()) {
    routingError.value = '请填写路由规则名称'
    return
  }
  try {
    if (editingRoutingId.value !== null) {
      await updateObsRoutingRule(editingRoutingId.value, {
        ...routingForm,
        dedup_window_seconds: Number(routingForm.dedup_window_seconds),
      })
      notify(`路由规则「${routingForm.name}」已更新`)
    } else {
      await createObsRoutingRule({ ...routingForm, dedup_window_seconds: Number(routingForm.dedup_window_seconds) })
      notify(`路由规则「${routingForm.name}」已创建`)
    }
    routingModal.value = false
    await Promise.all([loadRouting(), loadOverview()])
  } catch (err) {
    routingError.value = errorMessage(err)
  }
}
async function toggleRouting(route: ObsRoutingRule) {
  if (!canWrite.value) return
  try {
    await updateObsRoutingRule(route.id, { enabled: !route.enabled })
    notify(`路由规则「${route.name}」已${route.enabled ? '停用' : '启用'}`)
    await Promise.all([loadRouting(), loadOverview()])
  } catch (err) {
    notify(errorMessage(err), 'bad')
  }
}
async function removeRouting(route: ObsRoutingRule) {
  if (!isAdmin.value || !window.confirm(`确认删除路由规则「${route.name}」？`)) return
  try {
    await deleteObsRoutingRule(route.id)
    notify(`路由规则「${route.name}」已删除`)
    await Promise.all([loadRouting(), loadOverview()])
  } catch (err) {
    notify(errorMessage(err), 'bad')
  }
}

// ---------------------------------------------------------------------------
// Incidents & oncall
// ---------------------------------------------------------------------------
const selectedIncidentId = ref<number | null>(null)
const selectedIncident = ref<ObsIncident | null>(null)
const incidentLoading = ref(false)
const timelineText = ref('')
const timelineKind = ref('human')
const responderForm = reactive({ name: '', role: '处置成员', team: '' })

async function selectIncident(id: number) {
  selectedIncidentId.value = id
  incidentLoading.value = true
  try {
    selectedIncident.value = await fetchObsIncident(id)
  } catch (err) {
    notify(errorMessage(err), 'bad')
  } finally {
    incidentLoading.value = false
  }
}
async function reloadIncident() {
  if (selectedIncidentId.value !== null) await selectIncident(selectedIncidentId.value)
  await Promise.all([loadIncidents(), loadOverview()])
}
async function changeIncidentStatus(status: string) {
  if (!selectedIncident.value || !canWrite.value) return
  busy.value = `incident-status-${status}`
  try {
    selectedIncident.value = await updateObsIncidentStatus(selectedIncident.value.id, { status })
    notify(`事件 ${selectedIncident.value.code} 状态已更新为「${INCIDENT_STATUS[status]?.label || status}」`)
    await Promise.all([loadIncidents(), loadOverview()])
  } catch (err) {
    notify(errorMessage(err), 'bad')
  } finally {
    busy.value = ''
  }
}
async function submitTimeline() {
  if (!selectedIncident.value || !timelineText.value.trim()) return
  busy.value = 'timeline'
  try {
    await addObsIncidentTimeline(selectedIncident.value.id, {
      kind: timelineKind.value,
      text: timelineText.value.trim(),
    })
    timelineText.value = ''
    await reloadIncident()
    notify('处置进展已追加')
  } catch (err) {
    notify(errorMessage(err), 'bad')
  } finally {
    busy.value = ''
  }
}
async function ackResponder(responderId: number) {
  if (!selectedIncident.value) return
  try {
    await ackObsIncidentResponder(selectedIncident.value.id, responderId)
    await reloadIncident()
    notify('响应人已确认响应')
  } catch (err) {
    notify(errorMessage(err), 'bad')
  }
}
async function submitResponder() {
  if (!selectedIncident.value || !responderForm.name.trim()) {
    notify('请填写响应人姓名', 'bad')
    return
  }
  try {
    await addObsIncidentResponder(selectedIncident.value.id, { ...responderForm })
    responderForm.name = ''
    responderForm.team = ''
    responderForm.role = '处置成员'
    await reloadIncident()
    notify('响应人已添加')
  } catch (err) {
    notify(errorMessage(err), 'bad')
  }
}
async function promoteToWiki() {
  if (!selectedIncident.value || !canWrite.value) return
  busy.value = 'promote-wiki'
  try {
    const res = await promoteObsIncidentToWiki(selectedIncident.value.id, { extra_notes: '' })
    selectedIncident.value = res.incident
    notify(
      res.created
        ? `已沉淀为复盘 Wiki 文档 #${res.wiki_doc.id}《${res.wiki_doc.title}》`
        : `该事件已沉淀为 Wiki 文档 #${res.wiki_doc.id}`,
    )
    await Promise.all([loadIncidents(), loadWiki()])
  } catch (err) {
    notify(errorMessage(err), 'bad')
  } finally {
    busy.value = ''
  }
}
function openWikiFromIncident(docId: number) {
  selectedWikiId.value = docId
  selectedWiki.value = wikiDocs.value.find((d) => d.id === docId) || null
  activeTab.value = 'wiki'
  void loadWiki()
}

const incidentModal = ref(false)
const incidentError = ref('')
const incidentForm = reactive({
  title: '',
  severity: 'P2',
  summary: '',
  commander: '',
  owner: '',
  impactText: '',
  systemsText: '',
  alert_rule_id: null as number | null,
})
function openIncidentModal(rule?: ObsAlertRule) {
  incidentError.value = ''
  Object.assign(incidentForm, {
    title: rule ? `${rule.name}（${rule.target}）` : '',
    severity: rule?.severity || 'P2',
    summary: rule
      ? `规则 ${rule.code} 触发：${rule.metric} ${rule.operator} ${rule.threshold}${rule.unit}，持续 ${fmtDuration(rule.duration_seconds)}`
      : '',
    commander: auth.user?.full_name || auth.user?.username || '',
    owner: '',
    impactText: '',
    systemsText: rule ? rule.target : '',
    alert_rule_id: rule?.id ?? null,
  })
  incidentModal.value = true
}
async function saveIncident() {
  incidentError.value = ''
  if (!incidentForm.title.trim()) {
    incidentError.value = '请填写事件标题'
    return
  }
  try {
    const split = (s: string) =>
      s
        .split(/[,，]/)
        .map((x) => x.trim())
        .filter(Boolean)
    const created = await createObsIncident({
      title: incidentForm.title.trim(),
      severity: incidentForm.severity,
      summary: incidentForm.summary,
      commander: incidentForm.commander,
      owner: incidentForm.owner,
      impact: split(incidentForm.impactText),
      systems: split(incidentForm.systemsText),
      alert_rule_id: incidentForm.alert_rule_id,
    })
    incidentModal.value = false
    notify(`应急事件 ${created.code} 已创建`)
    await loadIncidents()
    await loadOverview()
    selectedIncidentId.value = null
    activeTab.value = 'incident'
    await selectIncident(created.id)
  } catch (err) {
    incidentError.value = errorMessage(err)
  }
}

const shiftModal = ref(false)
const shiftError = ref('')
const shiftForm = reactive({ shift_date: '', primary_name: '', secondary_name: '', phone_masked: '', change_note: '' })
function openShiftModal(shift?: ObsOncallShift) {
  shiftError.value = ''
  const today = new Date().toISOString().slice(0, 10)
  Object.assign(
    shiftForm,
    shift
      ? {
          shift_date: shift.shift_date,
          primary_name: shift.primary_name,
          secondary_name: shift.secondary_name,
          phone_masked: shift.phone_masked,
          change_note: '',
        }
      : {
          shift_date: oncall.value.find((s) => s.shift_date === today)?.shift_date || today,
          primary_name: '',
          secondary_name: '',
          phone_masked: '',
          change_note: '',
        },
  )
  shiftModal.value = true
}
async function saveShift() {
  shiftError.value = ''
  if (!shiftForm.shift_date || !shiftForm.primary_name.trim()) {
    shiftError.value = '请选择值班日期并填写主值班人'
    return
  }
  try {
    await updateObsOncall(shiftForm.shift_date, {
      primary_name: shiftForm.primary_name.trim(),
      secondary_name: shiftForm.secondary_name.trim(),
      phone_masked: shiftForm.phone_masked.trim(),
      change_note: shiftForm.change_note.trim(),
    })
    shiftModal.value = false
    notify(`${shiftForm.shift_date} 值班安排已更新`)
    await Promise.all([loadOncall(), loadOverview()])
  } catch (err) {
    shiftError.value = errorMessage(err)
  }
}

// ---------------------------------------------------------------------------
// Wiki
// ---------------------------------------------------------------------------
const selectedWikiId = ref<number | null>(null)
const selectedWiki = ref<ObsWikiDoc | null>(null)
const wikiModal = ref(false)
const editingWikiId = ref<number | null>(null)
const wikiError = ref('')
const wikiForm = reactive({ title: '', category: 'runbook', tagsText: '', summary: '', content_md: '' })

function selectWiki(doc: ObsWikiDoc) {
  selectedWikiId.value = doc.id
  selectedWiki.value = doc
}
function openWikiModal(doc?: ObsWikiDoc) {
  wikiError.value = ''
  editingWikiId.value = doc?.id ?? null
  Object.assign(
    wikiForm,
    doc
      ? {
          title: doc.title,
          category: doc.category,
          tagsText: doc.tags.join('，'),
          summary: doc.summary,
          content_md: doc.content_md,
        }
      : { title: '', category: 'runbook', tagsText: '', summary: '', content_md: '' },
  )
  wikiModal.value = true
}
async function saveWiki() {
  wikiError.value = ''
  if (!wikiForm.title.trim()) {
    wikiError.value = '请填写文档标题'
    return
  }
  try {
    const payload = {
      title: wikiForm.title.trim(),
      category: wikiForm.category,
      summary: wikiForm.summary,
      content_md: wikiForm.content_md,
      tags: wikiForm.tagsText
        .split(/[,，\s]+/)
        .map((x) => x.trim())
        .filter(Boolean),
    }
    let saved: ObsWikiDoc
    if (editingWikiId.value !== null) {
      saved = await updateObsWiki(editingWikiId.value, payload)
      notify(`Wiki 文档《${saved.title}》已更新`)
    } else {
      saved = await createObsWiki(payload)
      notify(`Wiki 文档《${saved.title}》已创建`)
    }
    wikiModal.value = false
    await loadWiki()
    selectWiki(wikiDocs.value.find((d) => d.id === saved.id) || saved)
  } catch (err) {
    wikiError.value = errorMessage(err)
  }
}
async function removeWiki(doc: ObsWikiDoc) {
  if (!isAdmin.value || !window.confirm(`确认删除 Wiki 文档《${doc.title}》？`)) return
  try {
    await deleteObsWiki(doc.id)
    if (selectedWikiId.value === doc.id) {
      selectedWikiId.value = null
      selectedWiki.value = null
    }
    notify(`Wiki 文档《${doc.title}》已删除`)
    await Promise.all([loadWiki(), loadIncidents()])
  } catch (err) {
    notify(errorMessage(err), 'bad')
  }
}
async function applyWikiFilters() {
  try {
    await loadWiki()
  } catch (err) {
    notify(errorMessage(err), 'bad')
  }
}

onMounted(() => {
  void refreshAll()
})
</script>

<template>
  <BankOpsShell
    system-code="OBS-COLLAB"
    system-name="可观测性与协同中心"
    system-en="OBSERVABILITY & COLLABORATION HUB"
    system-tag="总行运维支撑平台 · 监控 / 应急 / 复盘"
    :tabs="tabs"
    :active-tab="activeTab"
    sidebar-label="监控应用 / APPLICATION"
    :sidebar-items="sidebarItems"
    :active-sidebar-id="activeApp"
    side-note-title="视角说明"
    side-note="左侧选择监控目标后，告警规则与触发状态按目标过滤；日志、链路、值班与事件保持全局视图，可按 Trace 关联定位。"
    :side-foot-lines="sideFootLines"
    @update:active-tab="selectTab"
    @select-sidebar="selectApp"
  >
    <div class="bank-view-head">
      <div>
        <p class="bank-crumb">
          当前视角 / <b>{{ activeApp === 'all' ? '全局聚合视角' : targetName(activeApp) }}</b> / {{ pageMeta.title }}
        </p>
        <h1>{{ pageMeta.title }}</h1>
        <p class="bank-desc">{{ pageMeta.desc }}</p>
      </div>
      <div class="bank-actions">
        <button
          v-if="activeTab === 'logs'"
          type="button"
          class="bank-btn"
          :disabled="busy === 'logs'"
          @click="applyLogFilters"
        >
          刷新日志
        </button>
        <button
          v-if="activeTab === 'alerts' && canWrite"
          type="button"
          class="bank-btn is-red"
          data-testid="add-rule-btn"
          @click="openRuleModal()"
        >
          ＋ 新增阈值规则
        </button>
        <button v-if="activeTab === 'alerts' && canWrite" type="button" class="bank-btn" @click="openRoutingModal()">
          ＋ 新增路由规则
        </button>
        <button
          v-if="activeTab === 'incident' && canWrite"
          type="button"
          class="bank-btn is-red"
          data-testid="add-incident-btn"
          @click="openIncidentModal()"
        >
          ＋ 发起应急事件
        </button>
        <button v-if="activeTab === 'wiki' && canWrite" type="button" class="bank-btn is-red" @click="openWikiModal()">
          ＋ 新增文档
        </button>
      </div>
    </div>

    <div v-if="!canWrite" class="bank-readonly-tip" data-testid="obs-readonly-tip">
      当前为只读角色（viewer）：可检索日志、链路、规则、事件与知识库；规则配置、事件处置与 Wiki 编辑需要 operator
      及以上角色。
    </div>
    <div
      v-if="flash"
      :class="flash.tone === 'ok' ? 'bank-info-box' : 'bank-error-box'"
      role="status"
      style="margin-bottom: 12px; display: flex; justify-content: space-between; gap: 12px"
    >
      <span>{{ flash.text }}</span>
      <button type="button" class="bank-link-btn" @click="flash = null">关闭</button>
    </div>

    <!-- ============ Dashboard ============ -->
    <template v-if="activeTab === 'dashboard'">
      <section class="bank-card" style="border-top: 3px solid var(--b-red)">
        <div
          class="bank-card-body"
          style="display: flex; gap: 24px; align-items: center; flex-wrap: wrap; justify-content: space-between"
        >
          <div>
            <p class="bank-ov-k">告警规则健康率 · 生产环境</p>
            <div class="bank-ov-v" style="font-size: 38px">{{ overview?.rule_health_rate ?? 100 }}<em>%</em></div>
            <p class="bank-desc">
              启用规则 {{ overview?.rules_enabled ?? 0 }} / 共 {{ overview?.rules_total ?? 0 }} 条 · 触发中
              {{ overview?.rules_firing ?? 0 }} 条 · 目标健康率 ≥ 95%
            </p>
          </div>
          <div style="display: flex; gap: 22px; flex-wrap: wrap">
            <div class="bank-kv">
              <span>生效路由规则</span
              ><b style="font-family: var(--b-serif); font-size: 22px">{{ overview?.routing_rules_enabled ?? 0 }} 条</b>
            </div>
            <div class="bank-kv">
              <span>进行中应急事件</span
              ><b style="font-family: var(--b-serif); font-size: 22px; color: var(--b-bad)"
                >{{ overview?.open_incidents ?? 0 }} 起</b
              >
            </div>
            <div class="bank-kv">
              <span>日志 / 链路</span
              ><b style="font-family: var(--b-serif); font-size: 22px"
                >{{ overview?.logs_total ?? 0 }} / {{ overview?.traces_total ?? 0 }}</b
              >
            </div>
            <div class="bank-kv">
              <span>复盘知识文档</span
              ><b style="font-family: var(--b-serif); font-size: 22px">{{ overview?.wiki_docs ?? 0 }} 篇</b>
            </div>
          </div>
        </div>
      </section>

      <dl class="bank-overview">
        <div class="bank-ov-cell">
          <dt class="bank-ov-k">启用告警规则</dt>
          <dd class="bank-ov-v">
            {{ overview?.rules_enabled ?? 0 }}<em>/ {{ overview?.rules_total ?? 0 }} 条</em>
          </dd>
          <span class="bank-ov-sub">按应用维度配置阈值与持续窗口</span>
        </div>
        <div class="bank-ov-cell">
          <dt class="bank-ov-k">触发中告警</dt>
          <dd class="bank-ov-v" :class="(overview?.rules_firing ?? 0) > 0 ? 'is-bad' : 'is-ok'">
            {{ overview?.rules_firing ?? 0 }}<em>条</em>
          </dd>
          <span class="bank-ov-sub">{{ firingBreakdown.map(([k, v]) => `${k} ${v}`).join(' · ') }}</span>
        </div>
        <div class="bank-ov-cell">
          <dt class="bank-ov-k">进行中事件</dt>
          <dd class="bank-ov-v" :class="(overview?.open_incidents ?? 0) > 0 ? 'is-warn' : 'is-ok'">
            {{ overview?.open_incidents ?? 0 }}<em>起</em>
          </dd>
          <span class="bank-ov-sub">应急协同工单未关闭</span>
        </div>
        <div class="bank-ov-cell">
          <dt class="bank-ov-k">今日值班主岗</dt>
          <dd class="bank-ov-v" style="font-size: 21px">{{ overview?.today_oncall?.primary_name || '未排班' }}</dd>
          <span class="bank-ov-sub">{{
            overview?.today_oncall
              ? `备岗 ${overview.today_oncall.secondary_name} · ${overview.today_oncall.shift_range}`
              : '请在应急协同中登记排班'
          }}</span>
        </div>
        <div class="bank-ov-cell">
          <dt class="bank-ov-k">生效路由规则</dt>
          <dd class="bank-ov-v">{{ overview?.routing_rules_enabled ?? 0 }}<em>条</em></dd>
          <span class="bank-ov-sub">分级通知与去重窗口</span>
        </div>
        <div class="bank-ov-cell">
          <dt class="bank-ov-k">日志与链路</dt>
          <dd class="bank-ov-v">{{ overview?.logs_total ?? 0 }}<em>条</em></dd>
          <span class="bank-ov-sub">{{ overview?.traces_total ?? 0 }} 条分布式链路</span>
        </div>
      </dl>

      <div class="bank-two-col">
        <section class="bank-card">
          <div class="bank-card-head">
            <h2>触发中的告警</h2>
            <span class="bank-card-meta">{{ firingRules.length }} 条 · 点击规则查看全部</span>
          </div>
          <div class="bank-table-wrap">
            <table class="bank-table">
              <thead>
                <tr>
                  <th>级别</th>
                  <th>规则 / 目标</th>
                  <th>触发条件</th>
                  <th>通知渠道</th>
                  <th>最近触发</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="rule in firingRules"
                  :key="rule.id"
                  style="cursor: pointer"
                  @click="
                    () => {
                      activeTab = 'alerts'
                      activeApp = rule.target
                      void refreshTab('alerts')
                    }
                  "
                >
                  <td>
                    <span class="bank-badge" :class="`is-${SEVERITY_TONE[rule.severity] || 'neutral'}`">{{
                      rule.severity
                    }}</span>
                  </td>
                  <td>
                    <span class="bank-cell-main">{{ rule.name }}</span><span class="bank-cell-sub"
                      >{{ rule.target }} · {{ targetName(rule.target) }}</span
                    >
                  </td>
                  <td class="bank-rule-condition">
                    {{ rule.metric }} {{ rule.operator }} {{ rule.threshold }}{{ rule.unit
                    }}<span class="bank-cell-sub">持续 {{ fmtDuration(rule.duration_seconds) }}</span>
                  </td>
                  <td>{{ rule.channels.join(' / ') || '未绑定' }}</td>
                  <td class="is-nowrap">{{ fmtTime(rule.last_fired_at) }}</td>
                </tr>
                <tr v-if="!firingRules.length">
                  <td colspan="5"><div class="bank-empty">当前没有触发中的告警，全部启用规则运行正常。</div></td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <section class="bank-card">
          <div class="bank-card-head">
            <h2>告警级别分布</h2>
            <span class="bank-card-meta">触发中规则按级别统计</span>
          </div>
          <div class="bank-card-body">
            <div v-for="[label, count] in firingBreakdown" :key="label" style="margin-bottom: 12px">
              <div style="display: flex; justify-content: space-between; font-size: 12px; margin-bottom: 4px">
                <span>{{ label }}</span><b>{{ count }}</b>
              </div>
              <div class="bank-progress"><span :style="{ width: `${(Number(count) / maxFiring) * 100}%` }"></span></div>
            </div>
            <hr class="bank-sep" />
            <h3 class="bank-section-heading">近期应急事件</h3>
            <div
              v-for="inc in recentIncidents"
              :key="inc.id"
              style="
                padding: 7px 0;
                border-bottom: 1px solid var(--b-line-soft);
                display: flex;
                gap: 8px;
                justify-content: space-between;
                align-items: center;
                cursor: pointer;
              "
              @click="
                () => {
                  activeTab = 'incident'
                  void selectIncident(inc.id)
                }
              "
            >
              <span style="min-width: 0"
                ><span class="bank-list-title">{{ inc.title }}</span
                ><span class="bank-list-sub">{{ inc.code }} · {{ inc.systems.join(' / ') || '—' }}</span></span
              >
              <span class="bank-badge" :class="`is-${INCIDENT_STATUS[inc.status]?.tone || 'neutral'}`">{{
                INCIDENT_STATUS[inc.status]?.label || inc.status
              }}</span>
            </div>
            <p v-if="!recentIncidents.length" class="bank-muted" style="font-size: 12px">暂无应急事件。</p>
          </div>
        </section>
      </div>
    </template>

    <!-- ============ Logs & traces ============ -->
    <template v-else-if="activeTab === 'logs'">
      <section class="bank-card">
        <div class="bank-card-head">
          <h2>日志检索条件</h2>
          <span class="bank-card-meta">支持服务、级别、关键字与 Trace ID 组合检索</span>
        </div>
        <div class="bank-card-body">
          <form class="bank-form-grid" @submit.prevent="applyLogFilters">
            <label class="bank-field"
              ><span>服务</span>
              <select v-model="logFilters.service" class="bank-select" aria-label="日志服务筛选">
                <option value="all">全部服务</option>
                <option v-for="svc in knownServices" :key="svc" :value="svc">{{ svc }}</option>
              </select>
            </label>
            <label class="bank-field"
              ><span>日志级别</span>
              <select v-model="logFilters.level" class="bank-select" aria-label="日志级别筛选">
                <option value="all">全部级别</option>
                <option value="ERROR">ERROR</option>
                <option value="WARN">WARN</option>
                <option value="INFO">INFO</option>
              </select>
            </label>
            <label class="bank-field"
              ><span>Trace ID</span
              ><input
                v-model.trim="logFilters.trace_id"
                class="bank-input bank-mono"
                type="text"
                placeholder="tr-cbs-001"
            /></label>
            <label class="bank-field span-2"
              ><span>关键字</span
              ><input
                v-model="logFilters.keyword"
                class="bank-input"
                type="search"
                placeholder="例如：timeout / 连接池 / Connection"
            /></label>
            <div class="bank-field" style="justify-content: flex-end">
              <span>&nbsp;</span>
              <div class="bank-actions">
                <button type="submit" class="bank-btn is-primary" :disabled="busy === 'logs'">
                  {{ busy === 'logs' ? '检索中…' : '查询日志' }}</button><button
                  type="button"
                  class="bank-btn"
                  @click="resetLogFilters"
                >
                  重置
                </button>
              </div>
            </div>
          </form>
        </div>
      </section>

      <section class="bank-card">
        <div class="bank-card-head">
          <h2>日志流</h2>
          <span class="bank-card-meta">命中 {{ logs.length }} 条 · 点击 Trace 打开链路详情</span>
        </div>
        <div class="bank-table-wrap">
          <table class="bank-table">
            <thead>
              <tr>
                <th>时间</th>
                <th>级别</th>
                <th>服务 / 主机</th>
                <th>日志内容</th>
                <th>Trace</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="log in logs" :key="log.id">
                <td class="is-nowrap bank-mono">{{ fmtTime(log.ts, true) }}</td>
                <td>
                  <span class="bank-badge" :class="`is-${LEVEL_TONE[log.level] || 'neutral'}`">{{ log.level }}</span>
                </td>
                <td>
                  <span class="bank-cell-main">{{ log.service }}</span><span class="bank-cell-sub">{{
                    log.host || '—'
                  }}</span>
                </td>
                <td class="bank-log-message">{{ log.message }}</td>
                <td>
                  <button
                    v-if="log.trace_id"
                    type="button"
                    class="bank-link-btn bank-mono"
                    :disabled="busy === `trace-${log.trace_id}`"
                    @click="filterByTrace(log.trace_id)"
                  >
                    {{ log.trace_id }}</button><span v-else class="bank-muted">—</span>
                </td>
              </tr>
              <tr v-if="!logs.length">
                <td colspan="5"><div class="bank-empty">没有符合条件的日志，请调整筛选条件。</div></td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section class="bank-card">
        <div class="bank-card-head">
          <h2>链路追踪列表</h2>
          <div class="bank-actions">
            <select
              v-model="traceFilters.service"
              class="bank-select"
              style="width: auto; min-height: 28px"
              aria-label="链路服务筛选"
              @change="applyTraceFilters"
            >
              <option value="all">全部服务</option>
              <option v-for="svc in knownServices" :key="svc" :value="svc">{{ svc }}</option>
            </select>
            <select
              v-model="traceFilters.status"
              class="bank-select"
              style="width: auto; min-height: 28px"
              aria-label="链路状态筛选"
              @change="applyTraceFilters"
            >
              <option value="all">全部状态</option>
              <option value="ok">正常</option>
              <option value="error">异常</option>
            </select>
          </div>
        </div>
        <div class="bank-table-wrap">
          <table class="bank-table">
            <thead>
              <tr>
                <th>Trace ID</th>
                <th>入口服务 / 操作</th>
                <th>涉及服务</th>
                <th>耗时</th>
                <th>Span 数</th>
                <th>状态</th>
                <th>开始时间</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="tr in traces" :key="tr.trace_id">
                <td>
                  <button type="button" class="bank-link-btn bank-mono" @click="openTrace(tr.trace_id)">
                    {{ tr.trace_id }}
                  </button>
                </td>
                <td>
                  <span class="bank-cell-main">{{ tr.root_service }}</span><span class="bank-cell-sub bank-mono">{{
                    tr.root_operation
                  }}</span>
                </td>
                <td>{{ tr.services.join(' → ') }}</td>
                <td class="bank-mono">{{ fmtMs(tr.duration_ms) }}</td>
                <td class="bank-mono">{{ tr.span_count }}</td>
                <td>
                  <span class="bank-badge" :class="tr.status === 'ok' ? 'is-ok' : 'is-bad'">{{
                    tr.status === 'ok' ? '正常' : '异常'
                  }}</span>
                </td>
                <td class="is-nowrap">{{ fmtTime(tr.started_at, true) }}</td>
              </tr>
              <tr v-if="!traces.length">
                <td colspan="7"><div class="bank-empty">暂无链路数据。</div></td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>

    <!-- ============ Alert rules & routing ============ -->
    <template v-else-if="activeTab === 'alerts'">
      <section class="bank-card">
        <div class="bank-card-head">
          <h2>告警阈值规则</h2>
          <span class="bank-card-meta"
            >{{ activeApp === 'all' ? '全部监控目标' : targetName(activeApp) }} ·
            {{ filteredRules.length }} 条规则</span
          >
        </div>
        <div class="bank-table-wrap">
          <table class="bank-table">
            <thead>
              <tr>
                <th>规则名称 / 编号</th>
                <th>目标</th>
                <th>阈值触发条件</th>
                <th>持续窗口</th>
                <th>级别</th>
                <th>通知渠道</th>
                <th>状态</th>
                <th>最近触发</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="rule in filteredRules" :key="rule.id">
                <td>
                  <span class="bank-cell-main">{{ rule.name }}</span><span class="bank-cell-sub bank-mono"
                    >{{ rule.code }} · 创建人 {{ rule.created_by || '—' }}</span
                  >
                </td>
                <td>
                  <span class="bank-badge is-neutral">{{ rule.target }}</span><span class="bank-cell-sub">{{
                    targetName(rule.target)
                  }}</span>
                </td>
                <td>
                  <span class="bank-rule-condition"
                    >{{ rule.metric }} {{ rule.operator }} {{ rule.threshold }}{{ rule.unit }}</span
                  >
                </td>
                <td>{{ fmtDuration(rule.duration_seconds) }}</td>
                <td>
                  <span class="bank-badge" :class="`is-${SEVERITY_TONE[rule.severity] || 'neutral'}`">{{
                    rule.severity
                  }}</span>
                </td>
                <td>{{ rule.channels.join(' / ') || '—' }}</td>
                <td>
                  <span class="bank-badge" :class="rule.state === 'firing' && rule.enabled ? 'is-bad' : 'is-ok'"
                    ><i class="bank-dot"></i
                    >{{ !rule.enabled ? '已停用' : rule.state === 'firing' ? '触发中' : '正常' }}</span
                  >
                </td>
                <td class="is-nowrap">{{ fmtTime(rule.last_fired_at) }}</td>
                <td>
                  <div class="bank-actions-cell">
                    <button v-if="canWrite" type="button" class="bank-btn is-sm" @click="toggleRule(rule)">
                      {{ rule.enabled ? '停用' : '启用' }}
                    </button>
                    <button v-if="canWrite" type="button" class="bank-btn is-sm" @click="openEvalModal(rule)">
                      评估
                    </button>
                    <button v-if="canWrite" type="button" class="bank-btn is-sm" @click="openRuleModal(rule)">
                      编辑
                    </button>
                    <button
                      v-if="canWrite && rule.state === 'firing'"
                      type="button"
                      class="bank-btn is-sm is-danger"
                      @click="openIncidentModal(rule)"
                    >
                      发起协同
                    </button>
                    <button v-if="isAdmin" type="button" class="bank-btn is-sm is-danger" @click="removeRule(rule)">
                      删除
                    </button>
                    <span v-if="!canWrite" class="bank-muted">只读</span>
                  </div>
                </td>
              </tr>
              <tr v-if="!filteredRules.length">
                <td colspan="9">
                  <div class="bank-empty">{{ loading ? '加载中…' : '当前目标暂无告警阈值规则。' }}</div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section class="bank-card">
        <div class="bank-card-head">
          <h2>告警路由规则</h2>
          <span class="bank-card-meta">按级别与目标匹配通知渠道 · 支持去重窗口</span>
        </div>
        <div class="bank-table-wrap">
          <table class="bank-table">
            <thead>
              <tr>
                <th>路由名称 / 说明</th>
                <th>匹配级别</th>
                <th>匹配目标</th>
                <th>通知渠道</th>
                <th>去重窗口</th>
                <th>状态</th>
                <th>更新人</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="route in routingRules" :key="route.id">
                <td>
                  <span class="bank-cell-main">{{ route.name }}</span><span class="bank-cell-sub">{{
                    route.description || '—'
                  }}</span>
                </td>
                <td>
                  <span class="bank-badge is-neutral">{{ route.match_severity || '任意级别' }}</span>
                </td>
                <td>{{ route.match_target || '全部目标' }}</td>
                <td>{{ route.channels.join(' / ') || '—' }}</td>
                <td>{{ fmtDuration(route.dedup_window_seconds) }}</td>
                <td>
                  <span class="bank-badge" :class="route.enabled ? 'is-ok' : 'is-neutral'"
                    ><i class="bank-dot"></i>{{ route.enabled ? '已启用' : '已停用' }}</span
                  >
                </td>
                <td>{{ route.updated_by || '—' }}</td>
                <td>
                  <div class="bank-actions-cell">
                    <button v-if="canWrite" type="button" class="bank-btn is-sm" @click="toggleRouting(route)">
                      {{ route.enabled ? '停用' : '启用' }}
                    </button>
                    <button v-if="canWrite" type="button" class="bank-btn is-sm" @click="openRoutingModal(route)">
                      编辑
                    </button>
                    <button v-if="isAdmin" type="button" class="bank-btn is-sm is-danger" @click="removeRouting(route)">
                      删除
                    </button>
                    <span v-if="!canWrite" class="bank-muted">只读</span>
                  </div>
                </td>
              </tr>
              <tr v-if="!routingRules.length">
                <td colspan="8">
                  <div class="bank-empty">{{ loading ? '加载中…' : '暂无告警路由规则。' }}</div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>

    <!-- ============ Incidents & oncall ============ -->
    <template v-else-if="activeTab === 'incident'">
      <div class="bank-split is-narrow-left">
        <div>
          <section class="bank-card">
            <div class="bank-card-head">
              <h2>应急事件</h2>
              <span class="bank-card-meta">{{ incidents.length }} 起</span>
            </div>
            <div class="bank-list">
              <button
                v-for="inc in incidents"
                :key="inc.id"
                type="button"
                class="bank-list-item"
                :class="{ 'is-active': selectedIncidentId === inc.id }"
                @click="selectIncident(inc.id)"
              >
                <span class="bank-list-title">
                  <span class="bank-badge" :class="`is-${SEVERITY_TONE[inc.severity] || 'neutral'}`">{{
                    inc.severity
                  }}</span>
                  {{ inc.title }}
                </span>
                <span class="bank-list-sub"
                  >{{ inc.code }} · {{ INCIDENT_STATUS[inc.status]?.label || inc.status }} ·
                  {{ inc.systems.join(' / ') || '—' }}</span
                >
              </button>
              <div v-if="!incidents.length" class="bank-empty">
                暂无应急事件。{{ canWrite ? '点击右上角「发起应急事件」。' : '' }}
              </div>
            </div>
          </section>
        </div>
        <div>
          <section v-if="selectedIncident" class="bank-card">
            <div class="bank-card-head">
              <div>
                <h2>{{ selectedIncident.title }}</h2>
                <span class="bank-card-meta bank-mono"
                  >{{ selectedIncident.code }} · 创建 {{ fmtTime(selectedIncident.created_at) }} · 创建人
                  {{ selectedIncident.created_by }}</span
                >
              </div>
              <div class="bank-actions">
                <span class="bank-badge" :class="`is-${SEVERITY_TONE[selectedIncident.severity] || 'neutral'}`">{{
                  selectedIncident.severity
                }}</span>
                <span class="bank-badge" :class="`is-${INCIDENT_STATUS[selectedIncident.status]?.tone || 'neutral'}`">{{
                  INCIDENT_STATUS[selectedIncident.status]?.label || selectedIncident.status
                }}</span>
              </div>
            </div>
            <div class="bank-card-body">
              <p style="font-size: 13px; line-height: 1.7">{{ selectedIncident.summary || '暂无事件摘要。' }}</p>
              <div class="bank-kv-grid" style="margin-top: 12px">
                <div class="bank-kv">
                  <span>处置指挥</span><b>{{ selectedIncident.commander || '—' }}</b>
                </div>
                <div class="bank-kv">
                  <span>责任人</span><b>{{ selectedIncident.owner || '—' }}</b>
                </div>
                <div class="bank-kv">
                  <span>影响系统</span><b>{{ selectedIncident.systems.join(' / ') || '—' }}</b>
                </div>
                <div class="bank-kv">
                  <span>影响业务</span><b>{{ selectedIncident.impact.join(' / ') || '—' }}</b>
                </div>
              </div>
              <div class="bank-form-actions" style="margin-top: 12px">
                <template v-if="canWrite">
                  <button
                    v-if="selectedIncident.status === 'open'"
                    type="button"
                    class="bank-btn is-primary"
                    :disabled="busy.startsWith('incident-status')"
                    @click="changeIncidentStatus('investigating')"
                  >
                    开始处置
                  </button>
                  <button
                    v-if="selectedIncident.status !== 'resolved'"
                    type="button"
                    class="bank-btn"
                    :disabled="busy.startsWith('incident-status')"
                    @click="changeIncidentStatus('resolved')"
                  >
                    标记恢复并关闭
                  </button>
                  <button
                    v-if="selectedIncident.status === 'resolved'"
                    type="button"
                    class="bank-btn"
                    :disabled="busy.startsWith('incident-status')"
                    @click="changeIncidentStatus('investigating')"
                  >
                    重新打开
                  </button>
                  <button
                    type="button"
                    class="bank-btn is-red"
                    :disabled="busy === 'promote-wiki'"
                    @click="promoteToWiki"
                  >
                    {{
                      busy === 'promote-wiki'
                        ? '沉淀中…'
                        : selectedIncident.promoted_wiki_id
                          ? '重新同步复盘 Wiki'
                          : '一键沉淀 Wiki'
                    }}
                  </button>
                </template>
                <button
                  v-if="selectedIncident.promoted_wiki_id"
                  type="button"
                  class="bank-btn"
                  @click="openWikiFromIncident(selectedIncident.promoted_wiki_id)"
                >
                  查看复盘文档 #{{ selectedIncident.promoted_wiki_id }}
                </button>
              </div>
            </div>
          </section>
          <div v-else-if="incidentLoading" class="bank-card"><div class="bank-empty">正在加载事件详情…</div></div>
          <div v-else class="bank-card"><div class="bank-empty">请选择左侧事件查看处置详情。</div></div>

          <section v-if="selectedIncident" class="bank-card">
            <div class="bank-card-head">
              <h2>处置时间线</h2>
              <span class="bank-card-meta">{{ selectedIncident.timeline?.length || 0 }} 条记录</span>
            </div>
            <div class="bank-card-body">
              <div class="bank-timeline">
                <div v-for="item in selectedIncident.timeline || []" :key="item.id" class="bank-timeline-item">
                  <div class="bank-timeline-meta">
                    <span class="bank-badge is-neutral" style="margin-right: 5px">{{
                      TIMELINE_KIND[item.kind] || item.kind
                    }}</span><b>{{ item.actor || '系统' }}</b> · {{ fmtTime(item.created_at, true) }}
                  </div>
                  <div>{{ item.text }}</div>
                </div>
              </div>
              <form v-if="canWrite" class="bank-inline-edit" style="margin-top: 14px" @submit.prevent="submitTimeline">
                <select
                  v-model="timelineKind"
                  class="bank-select"
                  style="width: 110px; min-height: 32px"
                  aria-label="进展类型"
                >
                  <option value="human">人工</option>
                  <option value="comms">协同</option>
                  <option value="system">系统</option>
                  <option value="notify">通知</option>
                </select>
                <input
                  v-model="timelineText"
                  class="bank-input"
                  style="flex: 1; min-width: 180px; width: auto"
                  type="text"
                  placeholder="记录处置进展、回滚结果或 @协作人"
                />
                <button
                  type="submit"
                  class="bank-btn is-primary"
                  :disabled="busy === 'timeline' || !timelineText.trim()"
                >
                  追加进展
                </button>
              </form>
            </div>
          </section>

          <section v-if="selectedIncident" class="bank-card">
            <div class="bank-card-head">
              <h2>响应人员</h2>
              <span class="bank-card-meta"
                >已响应 {{ selectedIncident.responders?.filter((r) => r.state === 'acked').length || 0 }} /
                {{ selectedIncident.responders?.length || 0 }}</span
              >
            </div>
            <div class="bank-table-wrap">
              <table class="bank-table">
                <thead>
                  <tr>
                    <th>姓名</th>
                    <th>角色</th>
                    <th>团队</th>
                    <th>响应状态</th>
                    <th>确认时间</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="resp in selectedIncident.responders || []" :key="resp.id">
                    <td>
                      <span class="bank-cell-main">{{ resp.name }}</span>
                    </td>
                    <td>{{ resp.role }}</td>
                    <td>{{ resp.team || '—' }}</td>
                    <td>
                      <span class="bank-badge" :class="resp.state === 'acked' ? 'is-ok' : 'is-warn'">{{
                        resp.state === 'acked' ? '已响应' : '待响应'
                      }}</span>
                    </td>
                    <td>{{ fmtTime(resp.acked_at, true) }}</td>
                    <td>
                      <button
                        v-if="canWrite && resp.state !== 'acked'"
                        type="button"
                        class="bank-btn is-sm"
                        @click="ackResponder(resp.id)"
                      >
                        确认响应
                      </button>
                    </td>
                  </tr>
                  <tr v-if="!(selectedIncident.responders || []).length">
                    <td colspan="6"><div class="bank-empty">暂无响应人员。</div></td>
                  </tr>
                </tbody>
              </table>
            </div>
            <div
              v-if="canWrite"
              class="bank-toolbar"
              style="border-bottom: 0; border-top: 1px solid var(--b-line-soft)"
            >
              <input
                v-model="responderForm.name"
                class="bank-input"
                style="width: 140px"
                type="text"
                placeholder="姓名"
                aria-label="响应人姓名"
              />
              <input
                v-model="responderForm.role"
                class="bank-input"
                style="width: 130px"
                type="text"
                placeholder="角色"
                aria-label="响应人角色"
              />
              <input
                v-model="responderForm.team"
                class="bank-input"
                style="width: 150px"
                type="text"
                placeholder="所属团队"
                aria-label="响应人团队"
              />
              <button type="button" class="bank-btn is-sm" @click="submitResponder">添加响应人</button>
            </div>
          </section>
        </div>
      </div>

      <section class="bank-card" style="margin-top: 14px">
        <div class="bank-card-head">
          <h2>值班排班表</h2>
          <span class="bank-card-meta">7 天轮值 · 换班登记将同步更新今日值班与操作审计</span>
        </div>
        <div class="bank-table-wrap">
          <table class="bank-table">
            <thead>
              <tr>
                <th>日期</th>
                <th>星期</th>
                <th>主值班</th>
                <th>备值班</th>
                <th>值班手机</th>
                <th>值班时段</th>
                <th>变更状态</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="shift in oncall" :key="shift.id">
                <td class="bank-mono">{{ shift.shift_date }}</td>
                <td>{{ shift.day_label }}</td>
                <td>
                  <span class="bank-cell-main">{{ shift.primary_name }}</span>
                </td>
                <td>{{ shift.secondary_name || '—' }}</td>
                <td class="bank-mono">{{ shift.phone_masked || '—' }}</td>
                <td>{{ shift.shift_range }}</td>
                <td>
                  <span class="bank-badge" :class="shift.changed ? 'is-warn' : 'is-neutral'">{{
                    shift.changed ? `已换班 · ${shift.changed_by}` : '原始排班'
                  }}</span><span v-if="shift.change_note" class="bank-cell-sub">{{ shift.change_note }}</span>
                </td>
                <td>
                  <button v-if="canWrite" type="button" class="bank-btn is-sm" @click="openShiftModal(shift)">
                    调整 / 换班</button
                  ><span v-else class="bank-muted">只读</span>
                </td>
              </tr>
              <tr v-if="!oncall.length">
                <td colspan="8">
                  <div class="bank-empty">
                    暂无值班排班记录。{{ canWrite ? '点击右上角「发起应急事件」旁可新增，或刷新页面。' : '' }}
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>

    <!-- ============ Wiki ============ -->
    <template v-else-if="activeTab === 'wiki'">
      <div class="bank-split is-narrow-left">
        <section class="bank-card">
          <div class="bank-card-head">
            <h2>知识文档</h2>
            <span class="bank-card-meta">{{ wikiCountLabel }}</span>
          </div>
          <div class="bank-card-body" style="padding-bottom: 10px">
            <div class="bank-inline-edit">
              <input
                v-model="wikiQuery.query"
                class="bank-input"
                style="flex: 1; min-width: 120px; width: auto"
                type="search"
                placeholder="搜索标题 / 摘要 / 正文"
                aria-label="搜索知识文档"
                @keyup.enter="applyWikiFilters"
              />
              <select
                v-model="wikiQuery.category"
                class="bank-select"
                style="width: 118px"
                aria-label="知识文档分类"
                @change="applyWikiFilters"
              >
                <option value="">全部分类</option>
                <option value="sop">应急手册</option>
                <option value="runbook">处置预案</option>
                <option value="postmortem">故障复盘</option>
                <option value="faq">常见问题</option>
              </select>
              <button type="button" class="bank-btn is-sm" @click="applyWikiFilters">检索</button>
            </div>
          </div>
          <div class="bank-list">
            <button
              v-for="doc in filteredWiki"
              :key="doc.id"
              type="button"
              class="bank-list-item"
              :class="{ 'is-active': selectedWikiId === doc.id }"
              @click="selectWiki(doc)"
            >
              <span class="bank-list-title">{{ doc.title }}</span>
              <span class="bank-list-sub"
                ><span
                  class="bank-badge"
                  :class="doc.category === 'postmortem' ? 'is-warn' : 'is-info'"
                  style="margin-right: 5px"
                  >{{ WIKI_CATEGORY[doc.category] || doc.category }}</span
                >{{ doc.tags.join(' · ') || '无标签' }}</span
              >
              <span class="bank-list-sub">{{ doc.summary }}</span>
            </button>
            <div v-if="!filteredWiki.length" class="bank-empty">没有匹配的知识文档。</div>
          </div>
        </section>
        <section class="bank-card">
          <template v-if="selectedWiki">
            <div class="bank-card-head">
              <div>
                <h2>{{ selectedWiki.title }}</h2>
                <span class="bank-card-meta"
                  >{{ WIKI_CATEGORY[selectedWiki.category] || selectedWiki.category }} · 更新于
                  {{ fmtTime(selectedWiki.updated_at) }} · {{ selectedWiki.created_by || 'system'
                  }}<template v-if="selectedWiki.source_incident_id">
                    · 来源事件 #{{ selectedWiki.source_incident_id }}</template
                  ></span
                >
              </div>
              <div v-if="canWrite" class="bank-actions">
                <button type="button" class="bank-btn is-sm" @click="openWikiModal(selectedWiki)">编辑</button>
                <button v-if="isAdmin" type="button" class="bank-btn is-sm is-danger" @click="removeWiki(selectedWiki)">
                  删除
                </button>
              </div>
            </div>
            <div class="bank-card-body">
              <div style="display: flex; gap: 6px; flex-wrap: wrap; margin-bottom: 10px">
                <span v-for="tag in selectedWiki.tags" :key="tag" class="bank-badge is-neutral">{{ tag }}</span>
              </div>
              <p v-if="selectedWiki.summary" class="bank-desc" style="margin-bottom: 12px">
                {{ selectedWiki.summary }}
              </p>
              <SafeMarkdownView
                v-if="selectedWiki.content_md"
                :content="selectedWiki.content_md"
                class="bank-wiki-content"
              />
              <p v-else class="bank-empty">（文档正文为空）</p>
            </div>
          </template>
          <div v-else class="bank-empty">请选择左侧知识文档查看内容。</div>
        </section>
      </div>
    </template>

    <!-- ============ Trace detail modal ============ -->
    <div
      v-if="traceModal && traceDetail"
      class="bank-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="链路详情"
      @click.self="traceModal = false"
    >
      <div class="bank-modal is-wide">
        <div class="bank-modal-head">
          <h3>链路详情 · {{ traceDetail.trace_id }}</h3>
          <button type="button" class="bank-modal-close" aria-label="关闭链路详情" @click="traceModal = false">
            ×
          </button>
        </div>
        <div class="bank-modal-body">
          <div class="bank-kv-grid" style="margin-bottom: 14px">
            <div class="bank-kv">
              <span>入口服务</span><b>{{ traceDetail.root_service }}</b>
            </div>
            <div class="bank-kv">
              <span>入口操作</span><b class="bank-mono">{{ traceDetail.root_operation }}</b>
            </div>
            <div class="bank-kv">
              <span>总耗时</span><b>{{ fmtMs(traceDetail.duration_ms) }}</b>
            </div>
            <div class="bank-kv">
              <span>状态</span
              ><b
                ><span class="bank-badge" :class="traceDetail.status === 'ok' ? 'is-ok' : 'is-bad'">{{
                  traceDetail.status === 'ok' ? '正常' : '存在异常 Span'
                }}</span></b
              >
            </div>
            <div class="bank-kv">
              <span>Span 数</span><b>{{ traceDetail.spans.length }}</b>
            </div>
            <div class="bank-kv">
              <span>开始时间</span><b>{{ fmtTime(traceDetail.started_at, true) }}</b>
            </div>
          </div>
          <h3 class="bank-section-heading">调用链耗时瀑布</h3>
          <div
            v-for="span in traceDetail.spans"
            :key="span.id"
            class="bank-waterfall-row"
            :class="{ 'is-error': span.status === 'error' }"
          >
            <div class="bank-wf-service">
              {{ span.service }}<span class="bank-wf-sub">{{ span.operation }}</span>
            </div>
            <div class="bank-waterfall-track" :title="`${span.span_id} · ${fmtMs(span.duration_ms)}`">
              <span
                class="bank-waterfall-bar"
                :class="{ 'is-error': span.status === 'error' }"
                :style="barStyle(span)"
              ></span>
            </div>
            <div class="bank-mono" style="text-align: right">{{ fmtMs(span.duration_ms) }}</div>
          </div>
          <div style="margin-top: 14px">
            <h3 class="bank-section-heading">Span 明细与属性</h3>
            <div class="bank-table-wrap">
              <table class="bank-table">
                <thead>
                  <tr>
                    <th>Span ID</th>
                    <th>父 Span</th>
                    <th>服务</th>
                    <th>操作</th>
                    <th>状态</th>
                    <th>耗时</th>
                    <th>属性</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="span in traceDetail.spans" :key="span.id">
                    <td class="bank-mono">{{ span.span_id }}</td>
                    <td class="bank-mono">{{ span.parent_span_id || '—' }}</td>
                    <td>{{ span.service }}</td>
                    <td class="bank-mono">{{ span.operation }}</td>
                    <td>
                      <span class="bank-badge" :class="span.status === 'ok' ? 'is-ok' : 'is-bad'">{{
                        span.status
                      }}</span>
                    </td>
                    <td class="bank-mono">{{ fmtMs(span.duration_ms) }}</td>
                    <td class="bank-mono">{{ JSON.stringify(span.attributes) }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </div>
        <div class="bank-modal-foot">
          <button type="button" class="bank-btn" @click="filterByTrace(traceDetail.trace_id)">查看该链路日志</button>
          <button type="button" class="bank-btn is-primary" @click="traceModal = false">关闭</button>
        </div>
      </div>
    </div>

    <!-- ============ Rule modal ============ -->
    <div
      v-if="ruleModal"
      class="bank-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="告警阈值规则"
      @click.self="ruleModal = false"
    >
      <div class="bank-modal">
        <div class="bank-modal-head">
          <h3>{{ editingRuleId !== null ? '编辑告警阈值规则' : '新增告警阈值规则' }}</h3>
          <button type="button" class="bank-modal-close" aria-label="关闭" @click="ruleModal = false">×</button>
        </div>
        <div class="bank-modal-body">
          <div class="bank-form-grid">
            <label class="bank-field span-2"
              ><span>规则名称 *</span
              ><input
                v-model="ruleForm.name"
                class="bank-input"
                type="text"
                maxlength="160"
                placeholder="核心账务 P99 延迟"
            /></label>
            <label class="bank-field"
              ><span>告警级别</span
              ><select v-model="ruleForm.severity" class="bank-select">
                <option v-for="s in ['P1', 'P2', 'P3', 'P4']" :key="s" :value="s">{{ s }}</option>
              </select></label
            >
            <label class="bank-field"
              ><span>监控目标 *</span
              ><input
                v-model.trim="ruleForm.target"
                class="bank-input bank-mono"
                type="text"
                maxlength="64"
                placeholder="CBS"
            /></label>
            <label class="bank-field span-2"
              ><span>指标名称 *</span
              ><input
                v-model.trim="ruleForm.metric"
                class="bank-input bank-mono"
                type="text"
                maxlength="128"
                placeholder="http_request_duration_seconds_p99"
            /></label>
            <label class="bank-field"
              ><span>比较运算符</span
              ><select v-model="ruleForm.operator" class="bank-select">
                <option v-for="op in ['>', '>=', '<', '<=', '==', '!=']" :key="op" :value="op">{{ op }}</option>
              </select></label
            >
            <label class="bank-field"
              ><span>阈值 *</span
              ><input v-model.number="ruleForm.threshold" class="bank-input" type="number" step="any"
            /></label>
            <label class="bank-field"
              ><span>单位</span
              ><input v-model="ruleForm.unit" class="bank-input" type="text" maxlength="32" placeholder="ms / % / 条"
            /></label>
            <label class="bank-field"
              ><span>持续窗口（秒）</span
              ><input v-model.number="ruleForm.duration_seconds" class="bank-input" type="number" min="0" max="86400"
            /></label>
            <div class="bank-field span-3">
              <span>通知渠道</span>
              <div class="bank-check-row">
                <label v-for="ch in CHANNEL_OPTIONS" :key="ch" class="bank-check"
                  ><input v-model="ruleForm.channels" type="checkbox" :value="ch" /> {{ ch }}</label
                >
              </div>
            </div>
            <label class="bank-check span-3"><input v-model="ruleForm.enabled" type="checkbox" /> 启用该阈值规则</label>
          </div>
          <p v-if="ruleError" class="bank-error-box" role="alert">{{ ruleError }}</p>
        </div>
        <div class="bank-modal-foot">
          <button type="button" class="bank-btn" @click="ruleModal = false">取消</button
          ><button type="button" class="bank-btn is-primary" @click="saveRule">保存规则</button>
        </div>
      </div>
    </div>

    <!-- ============ Routing modal ============ -->
    <div
      v-if="routingModal"
      class="bank-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="告警路由规则"
      @click.self="routingModal = false"
    >
      <div class="bank-modal">
        <div class="bank-modal-head">
          <h3>{{ editingRoutingId !== null ? '编辑告警路由规则' : '新增告警路由规则' }}</h3>
          <button type="button" class="bank-modal-close" aria-label="关闭" @click="routingModal = false">×</button>
        </div>
        <div class="bank-modal-body">
          <div class="bank-form-grid">
            <label class="bank-field span-2"
              ><span>路由名称 *</span
              ><input
                v-model="routingForm.name"
                class="bank-input"
                type="text"
                maxlength="160"
                placeholder="P1 核心告警即时路由"
            /></label>
            <label class="bank-field"
              ><span>匹配级别</span
              ><select v-model="routingForm.match_severity" class="bank-select">
                <option value="">任意级别</option>
                <option v-for="s in ['P1', 'P2', 'P3', 'P4']" :key="s" :value="s">{{ s }}</option>
              </select></label
            >
            <label class="bank-field"
              ><span>匹配目标（留空为全部）</span
              ><input
                v-model.trim="routingForm.match_target"
                class="bank-input bank-mono"
                type="text"
                maxlength="64"
                placeholder="CBS / PCC"
            /></label>
            <label class="bank-field"
              ><span>去重窗口（秒）</span
              ><input
                v-model.number="routingForm.dedup_window_seconds"
                class="bank-input"
                type="number"
                min="0"
                max="86400"
            /></label>
            <div class="bank-field span-3">
              <span>通知渠道</span>
              <div class="bank-check-row">
                <label v-for="ch in CHANNEL_OPTIONS" :key="ch" class="bank-check"
                  ><input v-model="routingForm.channels" type="checkbox" :value="ch" /> {{ ch }}</label
                >
              </div>
            </div>
            <label class="bank-field span-3"
              ><span>路由说明</span
              ><textarea v-model="routingForm.description" class="bank-textarea" rows="2" maxlength="512"></textarea>
            </label>
            <label class="bank-check span-3"
              ><input v-model="routingForm.enabled" type="checkbox" /> 启用该路由规则</label
            >
          </div>
          <p v-if="routingError" class="bank-error-box" role="alert">{{ routingError }}</p>
        </div>
        <div class="bank-modal-foot">
          <button type="button" class="bank-btn" @click="routingModal = false">取消</button
          ><button type="button" class="bank-btn is-primary" @click="saveRouting">保存路由</button>
        </div>
      </div>
    </div>

    <!-- ============ Evaluate modal ============ -->
    <div
      v-if="evalModal && evalRule"
      class="bank-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="阈值模拟评估"
      @click.self="evalModal = false"
    >
      <div class="bank-modal">
        <div class="bank-modal-head">
          <h3>阈值模拟评估 · {{ evalRule.name }}</h3>
          <button type="button" class="bank-modal-close" aria-label="关闭" @click="evalModal = false">×</button>
        </div>
        <div class="bank-modal-body">
          <p class="bank-desc" style="margin-bottom: 12px">
            规则条件：<span class="bank-mono"
              >{{ evalRule.metric }} {{ evalRule.operator }} {{ evalRule.threshold }}{{ evalRule.unit }}</span
            >（目标 {{ evalRule.target }}，级别
            {{ evalRule.severity }}）。输入一个指标采样值以评估是否触发并匹配路由规则。
          </p>
          <div class="bank-form-grid" style="grid-template-columns: repeat(2, minmax(0, 1fr))">
            <label class="bank-field"
              ><span>指标当前值（{{ evalRule.unit || '数值' }}）</span
              ><input v-model.number="evalForm.value" class="bank-input" type="number" step="any"
            /></label>
            <label class="bank-check" style="align-self: end; padding-bottom: 8px"
              ><input v-model="evalForm.create_incident" type="checkbox" /> 触发时自动创建应急事件</label
            >
          </div>
          <div v-if="evalResult" class="bank-info-box" style="margin-top: 12px" role="status">{{ evalResult }}</div>
          <p v-if="evalError" class="bank-error-box" role="alert">{{ evalError }}</p>
        </div>
        <div class="bank-modal-foot">
          <button type="button" class="bank-btn" @click="evalModal = false">关闭</button
          ><button type="button" class="bank-btn is-primary" @click="submitEvaluate">执行评估</button>
        </div>
      </div>
    </div>

    <!-- ============ Incident modal ============ -->
    <div
      v-if="incidentModal"
      class="bank-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="发起应急事件"
      @click.self="incidentModal = false"
    >
      <div class="bank-modal">
        <div class="bank-modal-head">
          <h3>发起应急事件</h3>
          <button type="button" class="bank-modal-close" aria-label="关闭" @click="incidentModal = false">×</button>
        </div>
        <div class="bank-modal-body">
          <div class="bank-form-grid">
            <label class="bank-field span-2"
              ><span>事件标题 *</span
              ><input v-model="incidentForm.title" class="bank-input" type="text" maxlength="200"
            /></label>
            <label class="bank-field"
              ><span>事件级别</span
              ><select v-model="incidentForm.severity" class="bank-select">
                <option v-for="s in ['P1', 'P2', 'P3', 'P4']" :key="s" :value="s">{{ s }}</option>
              </select></label
            >
            <label class="bank-field"
              ><span>处置指挥</span
              ><input v-model="incidentForm.commander" class="bank-input" type="text" maxlength="64"
            /></label>
            <label class="bank-field"
              ><span>责任人</span><input v-model="incidentForm.owner" class="bank-input" type="text" maxlength="64"
            /></label>
            <label class="bank-field"
              ><span>关联告警规则</span
              ><select v-model="incidentForm.alert_rule_id" class="bank-select">
                <option :value="null">不关联规则</option>
                <option v-for="r in rules" :key="r.id" :value="r.id">{{ r.code }} · {{ r.name }}</option>
              </select></label
            >
            <label class="bank-field"
              ><span>影响系统（逗号分隔）</span
              ><input v-model="incidentForm.systemsText" class="bank-input" type="text" placeholder="CBS, PCC, MB"
            /></label>
            <label class="bank-field span-2"
              ><span>影响业务（逗号分隔）</span
              ><input
                v-model="incidentForm.impactText"
                class="bank-input"
                type="text"
                placeholder="手机银行转账, 柜面开户"
            /></label>
            <label class="bank-field span-3"
              ><span>事件摘要</span
              ><textarea v-model="incidentForm.summary" class="bank-textarea" rows="3" maxlength="8000"></textarea>
            </label>
          </div>
          <p v-if="incidentError" class="bank-error-box" role="alert">{{ incidentError }}</p>
        </div>
        <div class="bank-modal-foot">
          <button type="button" class="bank-btn" @click="incidentModal = false">取消</button
          ><button type="button" class="bank-btn is-primary" @click="saveIncident">发起事件</button>
        </div>
      </div>
    </div>

    <!-- ============ Shift modal ============ -->
    <div
      v-if="shiftModal"
      class="bank-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="调整值班安排"
      @click.self="shiftModal = false"
    >
      <div class="bank-modal">
        <div class="bank-modal-head">
          <h3>调整值班安排</h3>
          <button type="button" class="bank-modal-close" aria-label="关闭" @click="shiftModal = false">×</button>
        </div>
        <div class="bank-modal-body">
          <div class="bank-form-grid" style="grid-template-columns: repeat(2, minmax(0, 1fr))">
            <label class="bank-field"
              ><span>值班日期 *</span><input v-model="shiftForm.shift_date" class="bank-input" type="date"
            /></label>
            <label class="bank-field"
              ><span>主值班人 *</span
              ><input v-model="shiftForm.primary_name" class="bank-input" type="text" maxlength="64"
            /></label>
            <label class="bank-field"
              ><span>备值班人</span
              ><input v-model="shiftForm.secondary_name" class="bank-input" type="text" maxlength="64"
            /></label>
            <label class="bank-field"
              ><span>值班手机（脱敏）</span
              ><input
                v-model="shiftForm.phone_masked"
                class="bank-input bank-mono"
                type="text"
                maxlength="32"
                placeholder="138****2210"
            /></label>
            <label class="bank-field span-2"
              ><span>换班备注</span
              ><textarea
                v-model="shiftForm.change_note"
                class="bank-textarea"
                rows="2"
                maxlength="512"
                placeholder="说明换班原因，将记录在值班变更日志中"
              ></textarea>
            </label>
          </div>
          <p v-if="shiftError" class="bank-error-box" role="alert">{{ shiftError }}</p>
        </div>
        <div class="bank-modal-foot">
          <button type="button" class="bank-btn" @click="shiftModal = false">取消</button
          ><button type="button" class="bank-btn is-primary" @click="saveShift">确认换班</button>
        </div>
      </div>
    </div>

    <!-- ============ Wiki modal ============ -->
    <div
      v-if="wikiModal"
      class="bank-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="知识文档编辑"
      @click.self="wikiModal = false"
    >
      <div class="bank-modal is-wide">
        <div class="bank-modal-head">
          <h3>{{ editingWikiId !== null ? '编辑知识文档' : '新增知识文档' }}</h3>
          <button type="button" class="bank-modal-close" aria-label="关闭" @click="wikiModal = false">×</button>
        </div>
        <div class="bank-modal-body">
          <div class="bank-form-grid">
            <label class="bank-field span-2"
              ><span>文档标题 *</span><input v-model="wikiForm.title" class="bank-input" type="text" maxlength="200"
            /></label>
            <label class="bank-field"
              ><span>分类</span
              ><select v-model="wikiForm.category" class="bank-select">
                <option value="sop">应急手册（sop）</option>
                <option value="runbook">处置预案（runbook）</option>
                <option value="postmortem">故障复盘（postmortem）</option>
                <option value="faq">常见问题（faq）</option>
              </select></label
            >
            <label class="bank-field span-3"
              ><span>标签（逗号分隔）</span
              ><input v-model="wikiForm.tagsText" class="bank-input" type="text" placeholder="CBS, P1, 交易超时"
            /></label>
            <label class="bank-field span-3"
              ><span>摘要</span
              ><textarea
                v-model="wikiForm.summary"
                class="bank-textarea"
                rows="2"
                maxlength="512"
                style="font-family: var(--b-sans)"
              ></textarea>
            </label>
            <label class="bank-field span-3"
              ><span>正文（Markdown 文本）</span
              ><textarea
                v-model="wikiForm.content_md"
                class="bank-textarea"
                rows="14"
                maxlength="100000"
                style="font-family: var(--b-mono)"
              ></textarea>
            </label>
          </div>
          <p v-if="wikiError" class="bank-error-box" role="alert">{{ wikiError }}</p>
        </div>
        <div class="bank-modal-foot">
          <button type="button" class="bank-btn" @click="wikiModal = false">取消</button
          ><button type="button" class="bank-btn is-primary" @click="saveWiki">保存文档</button>
        </div>
      </div>
    </div>

    <template v-if="activeTab === 'ops-overview'">
      <DashboardView />
    </template>
    <template v-else-if="activeTab === 'monitor-collab'">
      <MonitorCollabView />
    </template>
    <template v-else-if="activeTab === 'legacy-wiki'">
      <WikiView />
    </template>
  </BankOpsShell>
</template>
