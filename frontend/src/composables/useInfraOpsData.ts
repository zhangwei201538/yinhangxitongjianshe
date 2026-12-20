import { computed, reactive, ref, type ComputedRef } from 'vue'
import type { BankSidebarItem } from '@/components/BankOpsShell.vue'
import {
  fetchDrDrills,
  fetchInfraClusters,
  fetchInfraHosts,
  fetchInfraOverview,
  fetchInspections,
  fetchMiddlewareParams,
  fetchNetworkPolicies,
  inspectInfraHost,
  inspectInfraHosts,
  type DrDrill,
  type HostInspection,
  type InfraCluster,
  type InfraHost,
  type InfraOverview,
  type MiddlewareParam,
  type NetworkPolicy,
} from '@/api/infraOps'
import { INSPECTION_STATUS, infraErrorMessage } from '@/utils/infraFormat'

export function useInfraOpsData(
  canWrite: ComputedRef<boolean>,
  onClusterLoaded?: (cid: number | null, firstClusterId: number, activeName: string) => void,
) {
  const activeClusterId = ref<number | null>(null)
  const loading = ref(false)
  const busy = ref('')
  const flash = ref<{ tone: 'ok' | 'bad'; text: string } | null>(null)
  const error = ref('')

  const clusters = ref<InfraCluster[]>([])
  const overview = ref<InfraOverview | null>(null)
  const hosts = ref<InfraHost[]>([])
  const inspections = ref<HostInspection[]>([])
  const drills = ref<DrDrill[]>([])
  const params = ref<MiddlewareParam[]>([])
  const policies = ref<NetworkPolicy[]>([])

  const hostFilters = reactive({ q: '', idc: '', env: '', status: '' })
  const paramFilters = reactive({ component: '', env: '' })
  const policyFilters = reactive({ kind: '' })

  const activeCluster = computed(() => clusters.value.find((c) => c.id === activeClusterId.value) || null)
  const clusterName = computed(() => activeCluster.value?.name || '全部业务集群')

  const sidebarItems = computed<BankSidebarItem[]>(() => [
    {
      id: 'all',
      name: '全部业务集群',
      code: 'ALL · 全局视角',
      count: clusters.value.reduce((n, c) => n + (c.host_count || 0), 0),
    },
    ...clusters.value.map((c) => ({
      id: c.id,
      name: c.name,
      code: c.code,
      count: `${c.online_count ?? 0}/${c.host_count ?? 0}`,
    })),
  ])
  const activeSidebarId = computed(() => (activeClusterId.value === null ? 'all' : activeClusterId.value))
  const sideFootLines = computed(() => [
    clusterName.value,
    `在线 ${overview.value?.hosts_online ?? 0}/${overview.value?.hosts_total ?? 0} 台`,
    `指纹异常 ${overview.value?.key_alerts ?? 0} 项`,
  ])

  const idcOptions = computed(() => Array.from(new Set(hosts.value.map((h) => h.idc).filter(Boolean))))
  const envOptions = computed(() => Array.from(new Set(hosts.value.map((h) => h.env).filter(Boolean))))
  const componentOptions = computed(() => Array.from(new Set(params.value.map((p) => p.component).filter(Boolean))))

  const filteredHosts = computed(() => {
    const q = hostFilters.q.trim().toLowerCase()
    return hosts.value.filter((h) => {
      if (hostFilters.idc && h.idc !== hostFilters.idc) return false
      if (hostFilters.env && h.env !== hostFilters.env) return false
      if (hostFilters.status && h.status !== hostFilters.status) return false
      if (q && !`${h.hostname} ${h.ip} ${h.role}`.toLowerCase().includes(q)) return false
      return true
    })
  })
  const filteredParams = computed(() =>
    params.value.filter((p) => {
      if (paramFilters.component && p.component !== paramFilters.component) return false
      if (paramFilters.env && p.env !== paramFilters.env) return false
      return true
    }),
  )
  const filteredPolicies = computed(() =>
    policies.value.filter((p) => !policyFilters.kind || p.kind === policyFilters.kind),
  )

  function notify(text: string, tone: 'ok' | 'bad' = 'ok'): void {
    flash.value = { tone, text }
    error.value = tone === 'bad' ? text : ''
  }

  function clusterNameById(id: number): string {
    return clusters.value.find((c) => c.id === id)?.name || `集群 #${id}`
  }

  async function loadClusterData(): Promise<void> {
    loading.value = true
    error.value = ''
    try {
      const cid = activeClusterId.value
      const [ov, hs, ins, dr, pm, pol] = await Promise.all([
        fetchInfraOverview(cid),
        fetchInfraHosts(cid),
        fetchInspections(cid, 80),
        fetchDrDrills(cid),
        fetchMiddlewareParams(cid),
        fetchNetworkPolicies(cid),
      ])
      overview.value = ov
      hosts.value = hs
      inspections.value = ins
      drills.value = dr
      params.value = pm
      policies.value = pol
      onClusterLoaded?.(cid, clusters.value[0]?.id ?? 0, activeCluster.value?.name || '核心业务集群')
    } catch (err) {
      notify(infraErrorMessage(err), 'bad')
    } finally {
      loading.value = false
    }
  }

  async function loadClusters(): Promise<void> {
    clusters.value = await fetchInfraClusters()
    if (activeClusterId.value === null && clusters.value.length > 0) {
      activeClusterId.value = clusters.value[0].id
    }
  }

  async function refreshClusters(): Promise<void> {
    clusters.value = await fetchInfraClusters()
  }

  async function init(): Promise<void> {
    try {
      loading.value = true
      await loadClusters()
      await loadClusterData()
    } catch (err) {
      notify(infraErrorMessage(err), 'bad')
    } finally {
      loading.value = false
    }
  }

  async function selectCluster(id: string | number): Promise<void> {
    activeClusterId.value = id === 'all' ? null : Number(id)
    flash.value = null
    await loadClusterData()
  }

  async function inspectOne(host: InfraHost): Promise<void> {
    if (!canWrite.value) return
    busy.value = `inspect-${host.id}`
    try {
      const result = await inspectInfraHost(host.id)
      notify(`${host.hostname}：${INSPECTION_STATUS[result.status]?.label || result.status} · ${result.summary}`)
      await Promise.all([loadClusterData(), refreshClusters()])
    } catch (err) {
      notify(infraErrorMessage(err), 'bad')
    } finally {
      busy.value = ''
    }
  }

  async function inspectAll(): Promise<void> {
    if (!canWrite.value) return
    busy.value = 'inspect-all'
    try {
      const payload =
        activeClusterId.value !== null
          ? { cluster_id: activeClusterId.value }
          : { host_ids: hosts.value.map((h) => h.id) }
      const result = await inspectInfraHosts(payload)
      notify(`已完成 ${result.total} 台主机巡检，结果已写入巡检记录与操作审计`)
      await Promise.all([loadClusterData(), refreshClusters()])
    } catch (err) {
      notify(infraErrorMessage(err), 'bad')
    } finally {
      busy.value = ''
    }
  }

  return {
    activeClusterId,
    loading,
    busy,
    flash,
    error,
    clusters,
    overview,
    hosts,
    inspections,
    drills,
    params,
    policies,
    hostFilters,
    paramFilters,
    policyFilters,
    activeCluster,
    clusterName,
    sidebarItems,
    activeSidebarId,
    sideFootLines,
    idcOptions,
    envOptions,
    componentOptions,
    filteredHosts,
    filteredParams,
    filteredPolicies,
    notify,
    clusterNameById,
    loadClusterData,
    refreshClusters,
    init,
    selectCluster,
    inspectOne,
    inspectAll,
  }
}
