import { computed, reactive, ref } from 'vue'
import type { BankSidebarItem, BankTabItem } from '@/components/BankOpsShell.vue'
import {
  fetchObsIncidents,
  fetchObsOncall,
  fetchObsOverview,
  fetchObsRoutingRules,
  fetchObsRules,
  fetchObsTraces,
  fetchObsWiki,
  searchObsLogs,
  type ObsAlertRule,
  type ObsIncident,
  type ObsLogEntry,
  type ObsOncallShift,
  type ObsOverview,
  type ObsRoutingRule,
  type ObsTraceSummary,
  type ObsWikiDoc,
} from '@/api/obsCollab'
import { obsErrorMessage, obsTargetName, type ObsTabId } from '@/utils/obsFormat'

export function useObsData() {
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

  const selectedWikiId = ref<number | null>(null)
  const selectedWiki = ref<ObsWikiDoc | null>(null)

  const logFilters = reactive({ service: 'all', level: 'all', keyword: '', trace_id: '' })
  const traceFilters = reactive({ service: 'all', status: 'all' })
  const wikiQuery = reactive({ query: '', category: '' })

  const tabs = computed<BankTabItem[]>(() => [
    { id: 'dashboard', label: '指标监控大盘' },
    { id: 'logs', label: '实时日志与链路' },
    { id: 'alerts', label: '告警规则与路由', badge: overview.value?.rules_firing || undefined },
    { id: 'incident', label: '应急协同与排班' },
    { id: 'handover', label: '值班交接班' },
    { id: 'topology', label: '业务影响拓扑' },
    { id: 'portal', label: '业务状态门户' },
    { id: 'wiki', label: '复盘知识库' },
    { id: 'executive', label: '管理层度量与合规' },
    { id: 'ops-overview', label: '运营总览' },
    { id: 'monitor-collab', label: '监控协同' },
  ])

  const sidebarItems = computed<BankSidebarItem[]>(() => {
    const targets = Array.from(new Set(rules.value.map((r) => r.target).filter(Boolean)))
    return [
      { id: 'all', name: '全局聚合视角', code: 'ALL · 全部监控目标', count: rules.value.length },
      ...targets.map((t) => ({
        id: t,
        name: obsTargetName(t),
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

  const filteredRules = computed(() =>
    activeApp.value === 'all' ? rules.value : rules.value.filter((r) => r.target === activeApp.value),
  )
  const firingRules = computed(() => rules.value.filter((r) => r.enabled && r.state === 'firing'))
  const recentIncidents = computed(() => incidents.value.slice(0, 4))
  const filteredWiki = computed(() => {
    const q = wikiQuery.query.trim().toLowerCase()
    return wikiDocs.value.filter((doc) => {
      if (wikiQuery.category && doc.category !== wikiQuery.category) return false
      if (q && !`${doc.title} ${doc.summary} ${doc.tags.join(' ')} ${doc.content_md}`.toLowerCase().includes(q)) {
        return false
      }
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

  function notify(text: string, tone: 'ok' | 'bad' = 'ok'): void {
    flash.value = { tone, text }
  }

  function selectWiki(doc: ObsWikiDoc): void {
    selectedWikiId.value = doc.id
    selectedWiki.value = doc
  }

  async function loadOverview(): Promise<void> {
    overview.value = await fetchObsOverview()
  }
  async function loadRules(): Promise<void> {
    rules.value = await fetchObsRules()
  }
  async function loadRouting(): Promise<void> {
    routingRules.value = await fetchObsRoutingRules()
  }
  async function loadLogs(updateServices = false): Promise<void> {
    logs.value = await searchObsLogs({
      service: logFilters.service,
      level: logFilters.level,
      keyword: logFilters.keyword,
      trace_id: logFilters.trace_id,
    })
    if (updateServices) knownServices.value = Array.from(new Set(logs.value.map((l) => l.service))).sort()
  }
  async function loadTraces(): Promise<void> {
    traces.value = await fetchObsTraces({ service: traceFilters.service, status: traceFilters.status })
  }
  async function loadOncall(): Promise<void> {
    oncall.value = await fetchObsOncall()
  }
  async function loadIncidents(): Promise<void> {
    incidents.value = await fetchObsIncidents()
  }
  async function loadWiki(): Promise<void> {
    wikiDocs.value = await fetchObsWiki({ query: wikiQuery.query, category: wikiQuery.category })
    if (selectedWikiId.value !== null) {
      const fresh = wikiDocs.value.find((d) => d.id === selectedWikiId.value)
      if (fresh) selectedWiki.value = fresh
      else if (wikiDocs.value.length) selectWiki(wikiDocs.value[0])
    } else if (wikiDocs.value.length && !selectedWiki.value) {
      selectWiki(wikiDocs.value[0])
    }
  }

  async function refreshTab(tab: ObsTabId): Promise<void> {
    try {
      if (tab === 'dashboard') await Promise.all([loadOverview(), loadRules(), loadIncidents()])
      else if (tab === 'logs') await Promise.all([loadLogs(), loadTraces()])
      else if (tab === 'alerts') await Promise.all([loadRules(), loadRouting(), loadOverview()])
      else if (tab === 'incident') await Promise.all([loadIncidents(), loadOncall(), loadOverview()])
      else if (tab === 'wiki') await loadWiki()
    } catch (err) {
      notify(obsErrorMessage(err), 'bad')
    }
  }

  async function refreshAll(onFirstIncident?: (id: number) => Promise<void>): Promise<void> {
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
      if (incidents.value.length && onFirstIncident) await onFirstIncident(incidents.value[0].id)
    } catch (err) {
      notify(obsErrorMessage(err), 'bad')
    } finally {
      loading.value = false
    }
  }

  return {
    activeApp,
    loading,
    busy,
    flash,
    overview,
    rules,
    routingRules,
    logs,
    traces,
    oncall,
    incidents,
    wikiDocs,
    knownServices,
    selectedWikiId,
    selectedWiki,
    logFilters,
    traceFilters,
    wikiQuery,
    tabs,
    sidebarItems,
    sideFootLines,
    filteredRules,
    firingRules,
    recentIncidents,
    filteredWiki,
    wikiCountLabel,
    firingBreakdown,
    maxFiring,
    notify,
    selectWiki,
    loadOverview,
    loadRules,
    loadRouting,
    loadLogs,
    loadTraces,
    loadOncall,
    loadIncidents,
    loadWiki,
    refreshTab,
    refreshAll,
  }
}
