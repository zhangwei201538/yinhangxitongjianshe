<script setup lang="ts">
import { computed, defineAsyncComponent, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import BankOpsShell, { type BankSidebarItem, type BankTabItem } from '@/components/BankOpsShell.vue'

const BatchView = defineAsyncComponent(() => import('@/views/BatchView.vue'))
const CmdbView = defineAsyncComponent(() => import('@/views/CmdbView.vue'))
const SshView = defineAsyncComponent(() => import('@/views/SshView.vue'))
import { useAuthStore } from '@/stores/auth'
import {
  createDrDrill,
  createInfraHost,
  createMiddlewareParam,
  createNetworkPolicy,
  deleteInfraHost,
  deleteMiddlewareParam,
  deleteNetworkPolicy,
  executeDrDrill,
  fetchDrDrills,
  fetchInfraClusters,
  fetchInfraHosts,
  fetchInfraOverview,
  fetchInspections,
  fetchMiddlewareParams,
  fetchNetworkPolicies,
  inspectInfraHost,
  inspectInfraHosts,
  rollbackDrDrill,
  updateInfraHost,
  updateMiddlewareParam,
  updateNetworkPolicy,
  type DrDrill,
  type HostInspection,
  type InfraCluster,
  type InfraHost,
  type InfraOverview,
  type MiddlewareParam,
  type NetworkPolicy,
} from '@/api/infraOps'

type TabId = 'cmdb' | 'inspect' | 'dr' | 'middleware' | 'policy' | 'legacy-cmdb' | 'batch' | 'ssh'

const router = useRouter()
const auth = useAuthStore()
const canWrite = computed(() => auth.can('operator'))
const isAdmin = computed(() => auth.can('admin'))

function resolveInitialTab(): TabId {
  const fullPath = router?.currentRoute?.value?.fullPath || window.location.pathname || ''
  const path = fullPath.split('?')[0]
  if (path === '/cmdb') return 'legacy-cmdb'
  if (path === '/batch') return 'batch'
  if (path === '/ssh') return 'ssh'
  return 'cmdb'
}

const activeTab = ref<TabId>(resolveInitialTab())
watch(
  () => router?.currentRoute?.value?.fullPath,
  () => {
    const path = (router?.currentRoute?.value?.fullPath || '').split('?')[0]
    if (path === '/cmdb') activeTab.value = 'legacy-cmdb'
    else if (path === '/batch') activeTab.value = 'batch'
    else if (path === '/ssh') activeTab.value = 'ssh'
  },
)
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

const tabs: BankTabItem[] = [
  { id: 'cmdb', label: 'CMDB 资产台账' },
  { id: 'inspect', label: '主机巡检' },
  { id: 'dr', label: '灾备切换演练' },
  { id: 'middleware', label: '中间件参数配置' },
  { id: 'policy', label: '网络与网关策略' },
  { id: 'legacy-cmdb', label: '资产视图' },
  { id: 'batch', label: '批量运维' },
  { id: 'ssh', label: 'Web 终端' },
]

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

const pageMeta = computed(() => {
  const map: Record<TabId, { title: string; desc: string }> = {
    cmdb: { title: 'CMDB 主机与容器资产台账', desc: '主机连接参数、SSH 密钥 TOFU 指纹校验、在线探活与批量巡检下发' },
    inspect: {
      title: 'CMDB 主机巡检中心',
      desc: '按集群批量巡检主机连通性、SSH 指纹与资源水位，所有巡检结果写入操作审计',
    },
    dr: { title: '灾备切换演练', desc: '演练计划编制、RTO / RPO 目标设定、切换执行与回切校验，完整记录演练步骤' },
    middleware: {
      title: '中间件参数配置',
      desc: 'Nginx / Tomcat / Redis / Kafka / DM8 等中间件实例参数集中维护，高风险变更留痕',
    },
    policy: { title: '网络与网关策略', desc: '东西向访问控制与 Traefik 网关路由策略统一配置、启停与优先级管理' },
    'legacy-cmdb': { title: 'CMDB 资产与集群视图', desc: '资产分组管理、应用上线向导与传统主机接入视图' },
    batch: { title: '批量运维执行中心', desc: '多主机并发命令与脚本下发、回显聚合与执行审计' },
    ssh: { title: 'Web SSH 安全终端', desc: '受控交互式终端会话、指令留痕与离线密钥校验' },
  }
  return map[activeTab.value]
})

function fmtTime(value: string | null | undefined): string {
  if (!value) return '—'
  const d = new Date(value)
  if (Number.isNaN(d.getTime())) return '—'
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}

function errorMessage(err: unknown): string {
  return err instanceof Error ? err.message : '操作失败，请稍后重试'
}

function notify(text: string, tone: 'ok' | 'bad' = 'ok') {
  flash.value = { tone, text }
  error.value = tone === 'bad' ? text : ''
}

const HOST_STATUS: Record<string, { label: string; tone: string }> = {
  online: { label: '在线', tone: 'ok' },
  degraded: { label: '降级', tone: 'warn' },
  offline: { label: '离线', tone: 'bad' },
}
const KEY_STATE: Record<string, { label: string; tone: string }> = {
  trusted: { label: '已信任', tone: 'ok' },
  pending: { label: '待确认', tone: 'warn' },
  expired: { label: '已过期', tone: 'bad' },
}
const TOFU_LABEL: Record<string, string> = { record: '记录并告警', auto: '自动信任', reject: '拒绝连接' }
const RISK_LABEL: Record<string, { label: string; tone: string }> = {
  low: { label: '低风险', tone: 'ok' },
  medium: { label: '中风险', tone: 'warn' },
  high: { label: '高风险', tone: 'bad' },
}
const DRILL_STATUS: Record<string, { label: string; tone: string }> = {
  planned: { label: '待执行', tone: 'info' },
  running: { label: '执行中', tone: 'warn' },
  completed: { label: '切换完成', tone: 'ok' },
  rolled_back: { label: '已回切', tone: 'neutral' },
  failed: { label: '执行失败', tone: 'bad' },
}
const DRILL_MODE: Record<string, string> = { switchover: '主备切换', failback: '回切演练' }
const INSPECTION_STATUS: Record<string, { label: string; tone: string }> = {
  passed: { label: '巡检通过', tone: 'ok' },
  warning: { label: '发现告警', tone: 'warn' },
  failed: { label: '巡检失败', tone: 'bad' },
}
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

function clusterNameById(id: number): string {
  return clusters.value.find((c) => c.id === id)?.name || `集群 #${id}`
}

async function loadClusterData() {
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
    if (!drillForm.name || !drillFormTouched.value) {
      drillForm.cluster_id = cid ?? clusters.value[0]?.id ?? 0
      if (!drillFormTouched.value) {
        drillForm.name = `${activeCluster.value?.name || '核心业务集群'}灾备切换演练`
      }
    }
    if (!paramForm.cluster_id) paramForm.cluster_id = cid ?? clusters.value[0]?.id ?? 0
    if (!policyForm.cluster_id) policyForm.cluster_id = cid ?? clusters.value[0]?.id ?? 0
  } catch (err) {
    notify(errorMessage(err), 'bad')
  } finally {
    loading.value = false
  }
}

async function loadClusters() {
  clusters.value = await fetchInfraClusters()
  if (activeClusterId.value === null && clusters.value.length > 0) {
    activeClusterId.value = clusters.value[0].id
  }
}

async function init() {
  try {
    loading.value = true
    await loadClusters()
    await loadClusterData()
  } catch (err) {
    notify(errorMessage(err), 'bad')
  } finally {
    loading.value = false
  }
}

async function selectCluster(id: string | number) {
  activeClusterId.value = id === 'all' ? null : Number(id)
  flash.value = null
  await loadClusterData()
}

function selectTab(id: string) {
  activeTab.value = id as TabId
  error.value = ''
}

async function refreshClusters() {
  clusters.value = await fetchInfraClusters()
}

async function inspectOne(host: InfraHost) {
  if (!canWrite.value) return
  busy.value = `inspect-${host.id}`
  try {
    const result = await inspectInfraHost(host.id)
    notify(`${host.hostname}：${INSPECTION_STATUS[result.status]?.label || result.status} · ${result.summary}`)
    await Promise.all([loadClusterData(), refreshClusters()])
  } catch (err) {
    notify(errorMessage(err), 'bad')
  } finally {
    busy.value = ''
  }
}

async function inspectAll() {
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
    notify(errorMessage(err), 'bad')
  } finally {
    busy.value = ''
  }
}

// ---- host modal ----
const hostModal = ref(false)
const editingHostId = ref<number | null>(null)
const hostForm = reactive({
  cluster_id: 0,
  hostname: '',
  role: '应用节点',
  ip: '',
  port: 22,
  ssh_user: 'ops',
  conn_timeout: 10,
  tofu_policy: 'record',
  idc: '张江',
  env: '生产',
  spec: '',
  os_info: '',
  key_state: 'pending',
  fingerprint: '',
  status: 'online',
})
const hostFormError = ref('')

function openHostModal(host?: InfraHost) {
  hostFormError.value = ''
  editingHostId.value = host?.id ?? null
  const defaults = {
    cluster_id: activeClusterId.value ?? clusters.value[0]?.id ?? 0,
    hostname: '',
    role: '应用节点',
    ip: '',
    port: 22,
    ssh_user: 'ops',
    conn_timeout: 10,
    tofu_policy: 'record',
    idc: '张江',
    env: '生产',
    spec: '',
    os_info: '',
    key_state: 'pending',
    fingerprint: '',
    status: 'online',
  }
  Object.assign(
    hostForm,
    host
      ? {
          cluster_id: host.cluster_id,
          hostname: host.hostname,
          role: host.role,
          ip: host.ip,
          port: host.port,
          ssh_user: host.ssh_user,
          conn_timeout: host.conn_timeout,
          tofu_policy: host.tofu_policy,
          idc: host.idc,
          env: host.env,
          spec: host.spec,
          os_info: host.os_info,
          key_state: host.key_state,
          fingerprint: host.fingerprint,
          status: host.status,
        }
      : defaults,
  )
  hostModal.value = true
}

async function saveHost() {
  if (!hostForm.hostname.trim() || !hostForm.ip.trim()) {
    hostFormError.value = '主机名与 IP 地址为必填项'
    return
  }
  if (!hostForm.cluster_id) {
    hostFormError.value = '请选择所属业务集群'
    return
  }
  try {
    if (editingHostId.value !== null) {
      await updateInfraHost(editingHostId.value, { ...hostForm, hostname: undefined })
      notify(`主机 ${hostForm.hostname} 参数已更新`)
    } else {
      await createInfraHost({ ...hostForm })
      notify(`主机 ${hostForm.hostname} 已纳管`)
    }
    hostModal.value = false
    await Promise.all([loadClusterData(), refreshClusters()])
  } catch (err) {
    hostFormError.value = errorMessage(err)
  }
}

async function removeHost(host: InfraHost) {
  if (!isAdmin.value || !window.confirm(`确认从 CMDB 移除主机 ${host.hostname} 及其巡检记录？`)) return
  try {
    await deleteInfraHost(host.id)
    notify(`主机 ${host.hostname} 已移除`)
    await Promise.all([loadClusterData(), refreshClusters()])
  } catch (err) {
    notify(errorMessage(err), 'bad')
  }
}

// ---- DR ----
const drillFormTouched = ref(false)
const drillForm = reactive({
  cluster_id: 0,
  name: '',
  mode: 'switchover',
  target_rpo_seconds: 0,
  target_rto_seconds: 300,
  note: '',
})
const drillError = ref('')

async function submitDrill() {
  drillError.value = ''
  if (!drillForm.name.trim()) {
    drillError.value = '请填写演练名称'
    return
  }
  if (!drillForm.cluster_id) {
    drillError.value = '请选择演练集群'
    return
  }
  busy.value = 'drill-create'
  try {
    const created = await createDrDrill({ ...drillForm })
    notify(`演练计划 ${created.code} 已创建`)
    drillFormTouched.value = false
    drillForm.note = ''
    await loadClusterData()
  } catch (err) {
    drillError.value = errorMessage(err)
  } finally {
    busy.value = ''
  }
}

async function runDrill(drill: DrDrill) {
  if (!canWrite.value || !window.confirm(`确认执行灾备切换演练「${drill.name}」？`)) return
  busy.value = `drill-${drill.id}`
  try {
    const done = await executeDrDrill(drill.id)
    notify(`${done.code} 演练完成，实际 RTO ${done.actual_rto_seconds}s / 目标 ${done.target_rto_seconds}s`)
    await loadClusterData()
  } catch (err) {
    notify(errorMessage(err), 'bad')
  } finally {
    busy.value = ''
  }
}

async function rollbackDrillAction(drill: DrDrill) {
  if (!canWrite.value || !window.confirm(`确认对「${drill.name}」执行回切并恢复主集群？`)) return
  busy.value = `drill-${drill.id}`
  try {
    await rollbackDrDrill(drill.id)
    notify(`${drill.code} 已回切，主集群恢复完成`)
    await loadClusterData()
  } catch (err) {
    notify(errorMessage(err), 'bad')
  } finally {
    busy.value = ''
  }
}

// ---- middleware modal ----
const paramModal = ref(false)
const editingParamId = ref<number | null>(null)
const paramError = ref('')
const paramForm = reactive({
  cluster_id: 0,
  component: 'Nginx',
  instance: '',
  env: '生产',
  param_key: '',
  param_value: '',
  unit: '',
  risk_level: 'medium',
  description: '',
})

function openParamModal(param?: MiddlewareParam) {
  paramError.value = ''
  editingParamId.value = param?.id ?? null
  Object.assign(
    paramForm,
    param
      ? {
          cluster_id: param.cluster_id,
          component: param.component,
          instance: param.instance,
          env: param.env,
          param_key: param.param_key,
          param_value: param.param_value,
          unit: param.unit,
          risk_level: param.risk_level,
          description: param.description,
        }
      : {
          cluster_id: activeClusterId.value ?? clusters.value[0]?.id ?? 0,
          component: 'Nginx',
          instance: '',
          env: '生产',
          param_key: '',
          param_value: '',
          unit: '',
          risk_level: 'medium',
          description: '',
        },
  )
  paramModal.value = true
}

async function saveParam() {
  paramError.value = ''
  if (!paramForm.param_key.trim() || !paramForm.param_value.trim()) {
    paramError.value = '参数键与参数值不能为空'
    return
  }
  if (!paramForm.cluster_id) {
    paramError.value = '请选择所属集群'
    return
  }
  try {
    if (editingParamId.value !== null) {
      await updateMiddlewareParam(editingParamId.value, {
        instance: paramForm.instance,
        env: paramForm.env,
        param_value: paramForm.param_value,
        unit: paramForm.unit,
        risk_level: paramForm.risk_level,
        description: paramForm.description,
      })
      notify(`参数 ${paramForm.component}/${paramForm.param_key} 已更新`)
    } else {
      await createMiddlewareParam({ ...paramForm })
      notify(`参数 ${paramForm.component}/${paramForm.param_key} 已新增`)
    }
    paramModal.value = false
    await loadClusterData()
  } catch (err) {
    paramError.value = errorMessage(err)
  }
}

async function removeParam(param: MiddlewareParam) {
  if (!isAdmin.value || !window.confirm(`确认删除参数 ${param.component}/${param.param_key}？`)) return
  try {
    await deleteMiddlewareParam(param.id)
    notify(`参数 ${param.param_key} 已删除`)
    await loadClusterData()
  } catch (err) {
    notify(errorMessage(err), 'bad')
  }
}

// ---- policy modal ----
const policyModal = ref(false)
const editingPolicyId = ref<number | null>(null)
const policyError = ref('')
const policyForm = reactive({
  cluster_id: 0,
  name: '',
  kind: 'network',
  source: '',
  destination: '',
  port: 443 as number | null,
  protocol: 'TCP',
  action: 'allow',
  priority: 100,
  tls_mode: '',
  enabled: true,
  description: '',
})

function openPolicyModal(policy?: NetworkPolicy) {
  policyError.value = ''
  editingPolicyId.value = policy?.id ?? null
  Object.assign(
    policyForm,
    policy
      ? {
          cluster_id: policy.cluster_id,
          name: policy.name,
          kind: policy.kind,
          source: policy.source,
          destination: policy.destination,
          port: policy.port,
          protocol: policy.protocol,
          action: policy.action,
          priority: policy.priority,
          tls_mode: policy.tls_mode,
          enabled: policy.enabled,
          description: policy.description,
        }
      : {
          cluster_id: activeClusterId.value ?? clusters.value[0]?.id ?? 0,
          name: '',
          kind: 'network',
          source: '',
          destination: '',
          port: 443,
          protocol: 'TCP',
          action: 'allow',
          priority: 100,
          tls_mode: '',
          enabled: true,
          description: '',
        },
  )
  policyModal.value = true
}

async function savePolicy() {
  policyError.value = ''
  if (!policyForm.name.trim() || !policyForm.destination.trim()) {
    policyError.value = '策略名称与目标地址为必填项'
    return
  }
  if (policyForm.kind === 'network' && !policyForm.source.trim()) {
    policyError.value = '网络策略必须填写源地址 / CIDR'
    return
  }
  if (!policyForm.cluster_id) {
    policyError.value = '请选择所属集群'
    return
  }
  try {
    const payload = { ...policyForm, port: policyForm.port || null }
    if (editingPolicyId.value !== null) {
      await updateNetworkPolicy(editingPolicyId.value, payload)
      notify(`策略「${policyForm.name}」已更新`)
    } else {
      await createNetworkPolicy(payload)
      notify(`策略「${policyForm.name}」已新增`)
    }
    policyModal.value = false
    await loadClusterData()
  } catch (err) {
    policyError.value = errorMessage(err)
  }
}

async function togglePolicy(policy: NetworkPolicy) {
  if (!canWrite.value) return
  try {
    await updateNetworkPolicy(policy.id, { enabled: !policy.enabled })
    notify(`策略「${policy.name}」已${policy.enabled ? '停用' : '启用'}`)
    await loadClusterData()
  } catch (err) {
    notify(errorMessage(err), 'bad')
  }
}

async function removePolicy(policy: NetworkPolicy) {
  if (!isAdmin.value || !window.confirm(`确认删除策略「${policy.name}」？`)) return
  try {
    await deleteNetworkPolicy(policy.id)
    notify(`策略「${policy.name}」已删除`)
    await loadClusterData()
  } catch (err) {
    notify(errorMessage(err), 'bad')
  }
}

onMounted(() => {
  void init()
})
</script>

<template>
  <BankOpsShell
    system-code="INFRA-OPS"
    system-name="基础设施与运维中心"
    system-en="INFRASTRUCTURE & OPERATIONS CENTER"
    system-tag="行内生产系统 · 全量操作审计"
    :tabs="tabs"
    :active-tab="activeTab"
    sidebar-label="业务集群 / CLUSTER"
    :sidebar-items="sidebarItems"
    :active-sidebar-id="activeSidebarId"
    side-note-title="操作须知"
    side-note="集群切换将同步切换主机清单、巡检记录、灾备演练、中间件参数与网关策略；所有下发动作写入行内审计库。"
    :side-foot-lines="sideFootLines"
    @update:active-tab="selectTab"
    @select-sidebar="selectCluster"
  >
    <div class="bank-view-head">
      <div>
        <p class="bank-crumb">
          当前集群 / <b>{{ clusterName }}</b> / {{ pageMeta.title }}
        </p>
        <h1>{{ pageMeta.title }}</h1>
        <p class="bank-desc">{{ pageMeta.desc }}</p>
      </div>
      <div class="bank-actions">
        <button
          v-if="activeTab === 'cmdb' && canWrite"
          type="button"
          class="bank-btn is-red"
          data-testid="add-host-btn"
          @click="openHostModal()"
        >
          ＋ 新增主机
        </button>
        <button
          v-if="(activeTab === 'cmdb' || activeTab === 'inspect') && canWrite"
          type="button"
          class="bank-btn"
          :disabled="busy === 'inspect-all' || loading"
          @click="inspectAll"
        >
          {{ busy === 'inspect-all' ? '巡检中…' : activeClusterId !== null ? '同步探活全集群' : '巡检全部纳管主机' }}
        </button>
        <button
          v-if="activeTab === 'middleware' && canWrite"
          type="button"
          class="bank-btn is-red"
          @click="openParamModal()"
        >
          ＋ 新增参数
        </button>
        <button
          v-if="activeTab === 'policy' && canWrite"
          type="button"
          class="bank-btn is-red"
          @click="openPolicyModal()"
        >
          ＋ 新增策略
        </button>
      </div>
    </div>

    <div v-if="!canWrite" class="bank-readonly-tip" data-testid="infra-readonly-tip">
      当前为只读角色（viewer）：可查看全部台账与配置，新增 / 修改 / 删除操作需要 operator 及以上角色。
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

    <!-- ============ CMDB ============ -->
    <template v-if="activeTab === 'cmdb'">
      <dl class="bank-overview" aria-label="基础设施概览">
        <div class="bank-ov-cell">
          <dt class="bank-ov-k">纳管主机</dt>
          <dd class="bank-ov-v">{{ overview?.hosts_total ?? 0 }}<em>台</em></dd>
          <span class="bank-ov-sub">{{ activeCluster ? activeCluster.code : '全部集群' }}</span>
        </div>
        <div class="bank-ov-cell">
          <dt class="bank-ov-k">在线主机</dt>
          <dd class="bank-ov-v is-ok">{{ overview?.hosts_online ?? 0 }}<em>台</em></dd>
          <span class="bank-ov-sub"
            >降级 {{ overview?.hosts_degraded ?? 0 }} · 离线 {{ overview?.hosts_offline ?? 0 }}</span
          >
        </div>
        <div class="bank-ov-cell">
          <dt class="bank-ov-k">SSH 指纹异常</dt>
          <dd class="bank-ov-v" :class="(overview?.key_alerts ?? 0) > 0 ? 'is-bad' : 'is-ok'">
            {{ overview?.key_alerts ?? 0 }}<em>项</em>
          </dd>
          <span class="bank-ov-sub">待确认 / 已过期密钥</span>
        </div>
        <div class="bank-ov-cell">
          <dt class="bank-ov-k">生效网关路由</dt>
          <dd class="bank-ov-v">{{ overview?.gateway_routes ?? 0 }}<em>条</em></dd>
          <span class="bank-ov-sub">网络策略 {{ overview?.network_policies ?? 0 }} 条</span>
        </div>
        <div class="bank-ov-cell">
          <dt class="bank-ov-k">中间件参数</dt>
          <dd class="bank-ov-v">{{ overview?.middleware_params ?? 0 }}<em>项</em></dd>
          <span class="bank-ov-sub">跨组件集中配置</span>
        </div>
        <div class="bank-ov-cell">
          <dt class="bank-ov-k">灾备演练</dt>
          <dd class="bank-ov-v">
            {{ overview?.drills_completed ?? 0 }}<em>/ {{ overview?.drills_total ?? 0 }}</em>
          </dd>
          <span class="bank-ov-sub">已完成切换演练</span>
        </div>
      </dl>

      <section class="bank-card">
        <div class="bank-card-head">
          <h2>主机资产清单</h2>
          <span class="bank-card-meta">匹配 {{ filteredHosts.length }} 台 / 共 {{ hosts.length }} 台</span>
        </div>
        <div class="bank-toolbar">
          <input
            v-model="hostFilters.q"
            type="search"
            class="bank-input bank-grow"
            placeholder="搜索主机名 / IP / 角色"
            aria-label="搜索主机"
          />
          <select v-model="hostFilters.idc" class="bank-select" aria-label="机房筛选">
            <option value="">全部机房</option>
            <option v-for="idc in idcOptions" :key="idc" :value="idc">{{ idc }}</option>
          </select>
          <select v-model="hostFilters.env" class="bank-select" aria-label="环境筛选">
            <option value="">全部环境</option>
            <option v-for="env in envOptions" :key="env" :value="env">{{ env }}</option>
          </select>
          <select v-model="hostFilters.status" class="bank-select" aria-label="状态筛选">
            <option value="">全部状态</option>
            <option value="online">在线</option>
            <option value="degraded">降级</option>
            <option value="offline">离线</option>
          </select>
        </div>
        <div class="bank-table-wrap">
          <table class="bank-table">
            <thead>
              <tr>
                <th>主机 / 角色</th>
                <th>管理地址</th>
                <th>环境 / 机房</th>
                <th>规格 / OS</th>
                <th>SSH 指纹</th>
                <th>状态</th>
                <th>最近巡检</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="host in filteredHosts" :key="host.id">
                <td>
                  <span class="bank-cell-main">{{ host.hostname }}</span>
                  <span class="bank-cell-sub">{{ host.role }} · {{ clusterNameById(host.cluster_id) }}</span>
                </td>
                <td>
                  <span class="bank-mono">{{ host.ssh_user }}@{{ host.ip }}:{{ host.port }}</span
                  ><span class="bank-cell-sub"
                    >连接超时 {{ host.conn_timeout }}s · {{ TOFU_LABEL[host.tofu_policy] || host.tofu_policy }}</span
                  >
                </td>
                <td>
                  {{ host.env }}<span class="bank-cell-sub">{{ host.idc }}</span>
                </td>
                <td>
                  {{ host.spec || '—' }}<span class="bank-cell-sub">{{ host.os_info || '—' }}</span>
                </td>
                <td>
                  <span class="bank-badge" :class="`is-${KEY_STATE[host.key_state]?.tone || 'neutral'}`">{{
                    KEY_STATE[host.key_state]?.label || host.key_state
                  }}</span>
                  <span class="bank-cell-sub bank-mono" :title="host.fingerprint">{{
                    host.fingerprint ? host.fingerprint.slice(0, 16) + '…' : '—'
                  }}</span>
                </td>
                <td>
                  <span class="bank-badge" :class="`is-${HOST_STATUS[host.status]?.tone || 'neutral'}`"
                    ><i class="bank-dot"></i>{{ HOST_STATUS[host.status]?.label || host.status }}</span
                  >
                  <span class="bank-cell-sub">{{ host.latency_ms !== null ? `${host.latency_ms} ms` : '无响应' }}</span>
                </td>
                <td class="is-nowrap">
                  {{ fmtTime(host.last_inspected_at)
                  }}<span class="bank-cell-sub"
                    >CPU {{ host.cpu_usage ?? '—' }}% · MEM {{ host.mem_usage ?? '—' }}%</span
                  >
                </td>
                <td>
                  <div class="bank-actions-cell">
                    <button
                      v-if="canWrite"
                      type="button"
                      class="bank-btn is-sm"
                      :disabled="busy === `inspect-${host.id}`"
                      @click="inspectOne(host)"
                    >
                      {{ busy === `inspect-${host.id}` ? '巡检中…' : '巡检' }}
                    </button>
                    <button v-if="canWrite" type="button" class="bank-btn is-sm" @click="openHostModal(host)">
                      编辑
                    </button>
                    <button v-if="isAdmin" type="button" class="bank-btn is-sm is-danger" @click="removeHost(host)">
                      移除
                    </button>
                  </div>
                </td>
              </tr>
              <tr v-if="!filteredHosts.length">
                <td colspan="8">
                  <div class="bank-empty">
                    {{ loading ? '正在加载主机台账…' : '当前筛选条件下暂无主机，可通过「新增主机」纳管资产。' }}
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>

    <!-- ============ Inspections ============ -->
    <template v-else-if="activeTab === 'inspect'">
      <section class="bank-card">
        <div class="bank-card-head">
          <h2>主机巡检操作台</h2>
          <span class="bank-card-meta">{{ clusterName }} · 共 {{ hosts.length }} 台</span>
        </div>
        <div class="bank-table-wrap">
          <table class="bank-table">
            <thead>
              <tr>
                <th>主机</th>
                <th>地址</th>
                <th>状态</th>
                <th>最近巡检时间</th>
                <th>最近结果</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="host in hosts" :key="host.id">
                <td>
                  <span class="bank-cell-main">{{ host.hostname }}</span><span class="bank-cell-sub"
                    >{{ host.role }} · {{ host.env }}</span
                  >
                </td>
                <td class="bank-mono">{{ host.ip }}:{{ host.port }}</td>
                <td>
                  <span class="bank-badge" :class="`is-${HOST_STATUS[host.status]?.tone || 'neutral'}`">{{
                    HOST_STATUS[host.status]?.label || host.status
                  }}</span>
                </td>
                <td class="is-nowrap">{{ fmtTime(host.last_inspected_at) }}</td>
                <td>
                  <template v-if="inspections.find((i) => i.host_id === host.id)">
                    <span
                      class="bank-badge"
                      :class="`is-${INSPECTION_STATUS[inspections.find((i) => i.host_id === host.id)!.status]?.tone || 'neutral'}`"
                      >{{ INSPECTION_STATUS[inspections.find((i) => i.host_id === host.id)!.status]?.label }}</span
                    >
                  </template>
                  <span v-else class="bank-muted">尚无巡检记录</span>
                </td>
                <td>
                  <button
                    v-if="canWrite"
                    type="button"
                    class="bank-btn is-sm"
                    :disabled="busy === `inspect-${host.id}`"
                    @click="inspectOne(host)"
                  >
                    {{ busy === `inspect-${host.id}` ? '巡检中…' : '立即巡检' }}</button><span v-else class="bank-muted"
                    >只读</span
                  >
                </td>
              </tr>
              <tr v-if="!hosts.length">
                <td colspan="6">
                  <div class="bank-empty">{{ loading ? '加载中…' : '当前集群暂无主机。' }}</div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section class="bank-card">
        <div class="bank-card-head">
          <h2>巡检记录</h2>
          <span class="bank-card-meta">最近 {{ inspections.length }} 条 · 巡检人 / 时间 / 指标 / 问题项</span>
        </div>
        <div class="bank-table-wrap">
          <table class="bank-table">
            <thead>
              <tr>
                <th>巡检时间</th>
                <th>主机</th>
                <th>结果</th>
                <th>巡检摘要</th>
                <th>CPU / 内存 / 磁盘</th>
                <th>巡检人</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in inspections" :key="row.id">
                <td class="is-nowrap">{{ fmtTime(row.inspected_at) }}</td>
                <td>
                  <span class="bank-cell-main">{{ row.hostname }}</span>
                </td>
                <td>
                  <span class="bank-badge" :class="`is-${INSPECTION_STATUS[row.status]?.tone || 'neutral'}`">{{
                    INSPECTION_STATUS[row.status]?.label || row.status
                  }}</span>
                </td>
                <td>
                  <span>{{ row.summary }}</span>
                  <span v-if="row.issues.length" class="bank-cell-sub">问题项：{{ row.issues.join('；') }}</span>
                </td>
                <td class="bank-mono is-nowrap">
                  {{ row.metrics.cpu_usage ?? '—' }}% / {{ row.metrics.mem_usage ?? '—' }}% /
                  {{ row.metrics.disk_usage ?? '—' }}%
                </td>
                <td>{{ row.inspected_by }}</td>
              </tr>
              <tr v-if="!inspections.length">
                <td colspan="6">
                  <div class="bank-empty">
                    暂无巡检记录。{{ canWrite ? '点击上方「同步探活全集群」或单台「立即巡检」生成结果。' : '' }}
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>

    <!-- ============ DR drills ============ -->
    <template v-else-if="activeTab === 'dr'">
      <div class="bank-two-col">
        <section class="bank-card">
          <div class="bank-card-head">
            <h2>新建灾备切换演练</h2>
            <span class="bank-card-meta">演练计划</span>
          </div>
          <div class="bank-card-body">
            <form novalidate @submit.prevent="submitDrill">
              <div class="bank-form-grid" style="grid-template-columns: repeat(2, minmax(0, 1fr))">
                <label class="bank-field span-2"
                  ><span>演练名称</span
                  ><input
                    v-model="drillForm.name"
                    class="bank-input"
                    type="text"
                    maxlength="160"
                    placeholder="例如：核心账务同城双活切换演练"
                    :disabled="!canWrite"
                    @input="drillFormTouched = true"
                /></label>
                <label class="bank-field"
                  ><span>演练集群</span>
                  <select v-model.number="drillForm.cluster_id" class="bank-select" :disabled="!canWrite">
                    <option v-for="c in clusters" :key="c.id" :value="c.id">{{ c.name }}（{{ c.code }}）</option>
                  </select>
                </label>
                <label class="bank-field"
                  ><span>演练模式</span>
                  <select v-model="drillForm.mode" class="bank-select" :disabled="!canWrite">
                    <option value="switchover">主备切换（switchover）</option>
                    <option value="failback">回切演练（failback）</option>
                  </select>
                </label>
                <label class="bank-field"
                  ><span>目标 RPO（秒）</span
                  ><input
                    v-model.number="drillForm.target_rpo_seconds"
                    class="bank-input"
                    type="number"
                    min="0"
                    max="86400"
                    :disabled="!canWrite"
                /></label>
                <label class="bank-field"
                  ><span>目标 RTO（秒）</span
                  ><input
                    v-model.number="drillForm.target_rto_seconds"
                    class="bank-input"
                    type="number"
                    min="1"
                    max="86400"
                    :disabled="!canWrite"
                /></label>
                <label class="bank-field span-2"
                  ><span>演练说明 / 窗口备注</span
                  ><textarea
                    v-model="drillForm.note"
                    class="bank-textarea"
                    rows="3"
                    maxlength="4000"
                    placeholder="填写变更评审单号、演练窗口与参与人员"
                    :disabled="!canWrite"
                  ></textarea>
                </label>
              </div>
              <p v-if="drillError" class="bank-error-box" role="alert">{{ drillError }}</p>
              <div class="bank-form-actions">
                <button v-if="canWrite" type="submit" class="bank-btn is-primary" :disabled="busy === 'drill-create'">
                  {{ busy === 'drill-create' ? '创建中…' : '创建演练计划' }}
                </button>
                <span class="bank-field-note"
                  >默认步骤：冻结写入 → 停止主集群 → 提升灾备 → 切换流量 → 验证交易 → 记录结论</span
                >
              </div>
            </form>
          </div>
        </section>

        <section class="bank-card">
          <div class="bank-card-head">
            <h2>演练计划与执行记录</h2>
            <span class="bank-card-meta">{{ drills.length }} 条 · 已完成 {{ overview?.drills_completed ?? 0 }} 条</span>
          </div>
          <div class="bank-card-body">
            <div v-if="!drills.length" class="bank-empty">暂无灾备演练记录，可在左侧编制新的演练计划。</div>
            <article
              v-for="drill in drills"
              :key="drill.id"
              style="border: 1px solid var(--b-line-soft); padding: 12px; margin-bottom: 10px"
            >
              <div
                style="
                  display: flex;
                  justify-content: space-between;
                  gap: 10px;
                  flex-wrap: wrap;
                  align-items: flex-start;
                "
              >
                <div>
                  <div class="bank-list-title">
                    <span class="bank-badge is-dark">{{ drill.code }}</span>
                    <span>{{ drill.name }}</span>
                    <span class="bank-badge" :class="`is-${DRILL_STATUS[drill.status]?.tone || 'neutral'}`">{{
                      DRILL_STATUS[drill.status]?.label || drill.status
                    }}</span>
                  </div>
                  <span class="bank-list-sub"
                    >{{ clusterNameById(drill.cluster_id) }} · {{ DRILL_MODE[drill.mode] || drill.mode }} · 创建人
                    {{ drill.created_by }} · {{ fmtTime(drill.created_at) }}</span
                  >
                </div>
                <div class="bank-actions-cell">
                  <button
                    v-if="canWrite && (drill.status === 'planned' || drill.status === 'failed')"
                    type="button"
                    class="bank-btn is-sm is-primary"
                    :disabled="busy === `drill-${drill.id}`"
                    @click="runDrill(drill)"
                  >
                    {{ busy === `drill-${drill.id}` ? '执行中…' : '执行切换' }}
                  </button>
                  <button
                    v-if="canWrite && drill.status === 'completed'"
                    type="button"
                    class="bank-btn is-sm is-danger"
                    :disabled="busy === `drill-${drill.id}`"
                    @click="rollbackDrillAction(drill)"
                  >
                    {{ busy === `drill-${drill.id}` ? '回切中…' : '演练回切' }}
                  </button>
                </div>
              </div>
              <div class="bank-kv-grid" style="margin-top: 10px">
                <div class="bank-kv">
                  <span>目标 RPO / RTO</span><b>{{ drill.target_rpo_seconds }}s / {{ drill.target_rto_seconds }}s</b>
                </div>
                <div class="bank-kv">
                  <span>实际 RPO / RTO</span
                  ><b
                    >{{ drill.actual_rpo_seconds !== null ? `${drill.actual_rpo_seconds}s` : '—' }} /
                    {{ drill.actual_rto_seconds !== null ? `${drill.actual_rto_seconds}s` : '—' }}</b
                  >
                </div>
                <div class="bank-kv">
                  <span>执行人</span><b>{{ drill.started_by || '—' }}</b>
                </div>
                <div class="bank-kv">
                  <span>完成时间</span><b>{{ fmtTime(drill.finished_at) }}</b>
                </div>
              </div>
              <div class="bank-progress" style="margin-top: 10px">
                <span
                  :style="{
                    width: `${drill.steps.length ? Math.round((drill.steps.filter((s) => s.status === 'done').length / drill.steps.length) * 100) : 0}%`,
                  }"
                ></span>
              </div>
              <div style="margin-top: 10px; display: grid; gap: 4px">
                <div
                  v-for="(step, idx) in drill.steps"
                  :key="idx"
                  style="display: flex; gap: 8px; align-items: baseline; font-size: 12px"
                >
                  <span class="bank-mono bank-muted">{{ String(idx + 1).padStart(2, '0') }}</span>
                  <span class="bank-badge" :class="step.status === 'done' ? 'is-ok' : 'is-neutral'">{{
                    step.status === 'done' ? '完成' : '待执行'
                  }}</span>
                  <span style="flex: 1">{{ step.name }}</span>
                  <span v-if="step.at_seconds !== null" class="bank-mono bank-muted">T+{{ step.at_seconds }}s</span>
                </div>
              </div>
              <p v-if="drill.note" class="bank-field-note" style="margin-top: 8px">备注：{{ drill.note }}</p>
            </article>
          </div>
        </section>
      </div>
    </template>

    <!-- ============ Middleware params ============ -->
    <template v-else-if="activeTab === 'middleware'">
      <section class="bank-card">
        <div class="bank-card-head">
          <h2>中间件参数清单</h2>
          <span class="bank-card-meta">匹配 {{ filteredParams.length }} 项 / 共 {{ params.length }} 项</span>
        </div>
        <div class="bank-toolbar">
          <select v-model="paramFilters.component" class="bank-select" aria-label="中间件组件筛选">
            <option value="">全部组件</option>
            <option v-for="comp in componentOptions" :key="comp" :value="comp">{{ comp }}</option>
          </select>
          <select v-model="paramFilters.env" class="bank-select" aria-label="参数环境筛选">
            <option value="">全部环境</option>
            <option value="生产">生产</option>
            <option value="预发">预发</option>
            <option value="灾备">灾备</option>
            <option value="开发">开发</option>
          </select>
          <span class="bank-field-note">修改参数值将记录变更前后值与操作人，写入 INFRA 审计模块。</span>
        </div>
        <div class="bank-table-wrap">
          <table class="bank-table">
            <thead>
              <tr>
                <th>中间件 / 实例</th>
                <th>环境</th>
                <th>参数键</th>
                <th>参数值</th>
                <th>风险等级</th>
                <th>说明</th>
                <th>最近更新</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="param in filteredParams" :key="param.id">
                <td>
                  <span class="bank-cell-main">{{ param.component }}</span><span class="bank-cell-sub"
                    >{{ param.instance || '默认实例' }} · {{ clusterNameById(param.cluster_id) }}</span
                  >
                </td>
                <td>{{ param.env }}</td>
                <td>
                  <span class="bank-mono">{{ param.param_key }}</span>
                </td>
                <td>
                  <span class="bank-strong bank-mono">{{ param.param_value }}</span><span
                    v-if="param.unit"
                    class="bank-cell-sub"
                    >{{ param.unit }}</span
                  >
                </td>
                <td>
                  <span class="bank-badge" :class="`is-${RISK_LABEL[param.risk_level]?.tone || 'neutral'}`">{{
                    RISK_LABEL[param.risk_level]?.label || param.risk_level
                  }}</span>
                </td>
                <td>{{ param.description || '—' }}</td>
                <td class="is-nowrap">
                  {{ param.updated_by || '—' }}<span class="bank-cell-sub">{{ fmtTime(param.updated_at) }}</span>
                </td>
                <td>
                  <div class="bank-actions-cell">
                    <button v-if="canWrite" type="button" class="bank-btn is-sm" @click="openParamModal(param)">
                      修改
                    </button>
                    <button v-if="isAdmin" type="button" class="bank-btn is-sm is-danger" @click="removeParam(param)">
                      删除
                    </button>
                    <span v-if="!canWrite" class="bank-muted">只读</span>
                  </div>
                </td>
              </tr>
              <tr v-if="!filteredParams.length">
                <td colspan="8">
                  <div class="bank-empty">{{ loading ? '加载中…' : '暂无中间件参数配置。' }}</div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>

    <!-- ============ Network & gateway policy ============ -->
    <template v-else-if="activeTab === 'policy'">
      <section class="bank-card">
        <div class="bank-card-head">
          <h2>网络与网关策略清单</h2>
          <span class="bank-card-meta">生效策略按优先级升序匹配 · 共 {{ filteredPolicies.length }} 条</span>
        </div>
        <div class="bank-toolbar">
          <select v-model="policyFilters.kind" class="bank-select" aria-label="策略类型筛选">
            <option value="">全部策略类型</option>
            <option value="network">网络访问控制（network）</option>
            <option value="gateway">网关路由策略（gateway）</option>
          </select>
          <span class="bank-field-note">停用策略立即从生效集合移除；删除操作仅 admin 可执行。</span>
        </div>
        <div class="bank-table-wrap">
          <table class="bank-table">
            <thead>
              <tr>
                <th>策略名称</th>
                <th>类型</th>
                <th>源地址</th>
                <th>目标 / 上游</th>
                <th>端口 / 协议</th>
                <th>动作</th>
                <th>优先级</th>
                <th>TLS / 证书</th>
                <th>状态</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="policy in filteredPolicies" :key="policy.id">
                <td>
                  <span class="bank-cell-main">{{ policy.name }}</span><span class="bank-cell-sub">{{
                    policy.description || '—'
                  }}</span>
                </td>
                <td>
                  <span class="bank-badge" :class="policy.kind === 'gateway' ? 'is-info' : 'is-neutral'">{{
                    policy.kind === 'gateway' ? '网关路由' : '网络策略'
                  }}</span>
                </td>
                <td class="bank-mono">{{ policy.source || '0.0.0.0/0' }}</td>
                <td class="bank-mono">{{ policy.destination }}</td>
                <td class="bank-mono">{{ policy.port ?? '*' }} / {{ policy.protocol }}</td>
                <td>
                  <span class="bank-badge" :class="policy.action === 'allow' ? 'is-ok' : 'is-bad'">{{
                    policy.action === 'allow' ? '允许' : '拒绝'
                  }}</span>
                </td>
                <td class="bank-mono">{{ policy.priority }}</td>
                <td>{{ policy.tls_mode || '—' }}</td>
                <td>
                  <button
                    v-if="canWrite"
                    type="button"
                    class="bank-badge"
                    :class="policy.enabled ? 'is-ok' : 'is-neutral'"
                    style="cursor: pointer"
                    @click="togglePolicy(policy)"
                  >
                    <i class="bank-dot"></i>{{ policy.enabled ? '已启用' : '已停用' }}</button
                  ><span v-else class="bank-badge" :class="policy.enabled ? 'is-ok' : 'is-neutral'">{{
                    policy.enabled ? '已启用' : '已停用'
                  }}</span>
                </td>
                <td>
                  <div class="bank-actions-cell">
                    <button v-if="canWrite" type="button" class="bank-btn is-sm" @click="openPolicyModal(policy)">
                      编辑
                    </button>
                    <button v-if="isAdmin" type="button" class="bank-btn is-sm is-danger" @click="removePolicy(policy)">
                      删除
                    </button>
                    <span v-if="!canWrite" class="bank-muted">只读</span>
                  </div>
                </td>
              </tr>
              <tr v-if="!filteredPolicies.length">
                <td colspan="10">
                  <div class="bank-empty">{{ loading ? '加载中…' : '暂无网络与网关策略。' }}</div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>

    <!-- ============ Host modal ============ -->
    <div
      v-if="hostModal"
      class="bank-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="主机连接参数"
      @click.self="hostModal = false"
    >
      <div class="bank-modal">
        <div class="bank-modal-head">
          <h3>{{ editingHostId !== null ? `编辑主机 · ${hostForm.hostname}` : '新增纳管主机' }}</h3>
          <button type="button" class="bank-modal-close" aria-label="关闭" @click="hostModal = false">×</button>
        </div>
        <div class="bank-modal-body">
          <div class="bank-form-grid">
            <label class="bank-field"
              ><span>所属集群 *</span
              ><select v-model.number="hostForm.cluster_id" class="bank-select">
                <option v-for="c in clusters" :key="c.id" :value="c.id">{{ c.name }}</option>
              </select></label
            >
            <label class="bank-field"
              ><span>主机名 *</span
              ><input
                v-model.trim="hostForm.hostname"
                class="bank-input"
                type="text"
                :disabled="editingHostId !== null"
                placeholder="core-app-01"
            /></label>
            <label class="bank-field"
              ><span>角色</span><input v-model="hostForm.role" class="bank-input" type="text" maxlength="64"
            /></label>
            <label class="bank-field"
              ><span>IP 地址 *</span
              ><input v-model.trim="hostForm.ip" class="bank-input" type="text" placeholder="10.20.32.21"
            /></label>
            <label class="bank-field"
              ><span>SSH 端口</span
              ><input v-model.number="hostForm.port" class="bank-input" type="number" min="1" max="65535"
            /></label>
            <label class="bank-field"
              ><span>SSH 用户</span
              ><input v-model.trim="hostForm.ssh_user" class="bank-input" type="text" maxlength="64"
            /></label>
            <label class="bank-field"
              ><span>环境</span
              ><select v-model="hostForm.env" class="bank-select">
                <option value="生产">生产</option>
                <option value="预发">预发</option>
                <option value="灾备">灾备</option>
                <option value="开发">开发</option>
              </select></label
            >
            <label class="bank-field"
              ><span>机房</span><input v-model="hostForm.idc" class="bank-input" type="text" maxlength="64"
            /></label>
            <label class="bank-field"
              ><span>状态</span
              ><select v-model="hostForm.status" class="bank-select">
                <option value="online">在线</option>
                <option value="degraded">降级</option>
                <option value="offline">离线</option>
              </select></label
            >
            <label class="bank-field"
              ><span>SSH 密钥状态</span
              ><select v-model="hostForm.key_state" class="bank-select">
                <option value="trusted">已信任</option>
                <option value="pending">待确认</option>
                <option value="expired">已过期</option>
              </select></label
            >
            <label class="bank-field"
              ><span>TOFU 策略</span
              ><select v-model="hostForm.tofu_policy" class="bank-select">
                <option value="record">记录并告警</option>
                <option value="auto">自动信任</option>
                <option value="reject">拒绝连接</option>
              </select></label
            >
            <label class="bank-field"
              ><span>连接超时（秒）</span
              ><input v-model.number="hostForm.conn_timeout" class="bank-input" type="number" min="1" max="120"
            /></label>
            <label class="bank-field"
              ><span>规格</span><input v-model="hostForm.spec" class="bank-input" type="text" placeholder="16C / 64G"
            /></label>
            <label class="bank-field span-2"
              ><span>操作系统</span
              ><input v-model="hostForm.os_info" class="bank-input" type="text" placeholder="Kylin V10"
            /></label>
            <label class="bank-field span-3"
              ><span>SSH 主机指纹（SHA256）</span
              ><input v-model="hostForm.fingerprint" class="bank-input bank-mono" type="text"
            /></label>
          </div>
          <p v-if="hostFormError" class="bank-error-box" role="alert">{{ hostFormError }}</p>
        </div>
        <div class="bank-modal-foot">
          <button type="button" class="bank-btn" @click="hostModal = false">取消</button
          ><button type="button" class="bank-btn is-primary" @click="saveHost">
            {{ editingHostId !== null ? '保存修改' : '确认纳管' }}
          </button>
        </div>
      </div>
    </div>

    <!-- ============ Middleware param modal ============ -->
    <div
      v-if="paramModal"
      class="bank-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="中间件参数配置"
      @click.self="paramModal = false"
    >
      <div class="bank-modal">
        <div class="bank-modal-head">
          <h3>{{ editingParamId !== null ? '修改中间件参数' : '新增中间件参数' }}</h3>
          <button type="button" class="bank-modal-close" aria-label="关闭" @click="paramModal = false">×</button>
        </div>
        <div class="bank-modal-body">
          <div class="bank-form-grid">
            <label class="bank-field"
              ><span>所属集群 *</span
              ><select v-model.number="paramForm.cluster_id" class="bank-select" :disabled="editingParamId !== null">
                <option v-for="c in clusters" :key="c.id" :value="c.id">{{ c.name }}</option>
              </select></label
            >
            <label class="bank-field"
              ><span>中间件组件 *</span
              ><input
                v-model.trim="paramForm.component"
                class="bank-input"
                type="text"
                :disabled="editingParamId !== null"
                list="mw-components"
                placeholder="Nginx / Tomcat / Redis / Kafka / DM8" /><datalist id="mw-components">
                <option value="Nginx" />
                <option value="Tomcat" />
                <option value="Redis" />
                <option value="Kafka" />
                <option value="DM8" />
                <option value="KingbaseES" />
                <option value="TongWeb" /></datalist
            ></label>
            <label class="bank-field"
              ><span>实例名称</span
              ><input v-model="paramForm.instance" class="bank-input" type="text" placeholder="core-gw-01"
            /></label>
            <label class="bank-field"
              ><span>环境</span
              ><select v-model="paramForm.env" class="bank-select">
                <option value="生产">生产</option>
                <option value="预发">预发</option>
                <option value="灾备">灾备</option>
                <option value="开发">开发</option>
              </select></label
            >
            <label class="bank-field"
              ><span>参数键 *</span
              ><input
                v-model.trim="paramForm.param_key"
                class="bank-input bank-mono"
                type="text"
                :disabled="editingParamId !== null"
                placeholder="worker_connections"
            /></label>
            <label class="bank-field"
              ><span>参数值 *</span
              ><input v-model="paramForm.param_value" class="bank-input bank-mono" type="text" placeholder="8192"
            /></label>
            <label class="bank-field"
              ><span>单位</span
              ><input v-model="paramForm.unit" class="bank-input" type="text" placeholder="连接 / 秒 / 个"
            /></label>
            <label class="bank-field"
              ><span>风险等级</span
              ><select v-model="paramForm.risk_level" class="bank-select">
                <option value="low">低风险</option>
                <option value="medium">中风险</option>
                <option value="high">高风险</option>
              </select></label
            >
            <label class="bank-field span-3"
              ><span>说明</span
              ><textarea v-model="paramForm.description" class="bank-textarea" rows="2" maxlength="512"></textarea>
            </label>
          </div>
          <p v-if="paramError" class="bank-error-box" role="alert">{{ paramError }}</p>
        </div>
        <div class="bank-modal-foot">
          <button type="button" class="bank-btn" @click="paramModal = false">取消</button
          ><button type="button" class="bank-btn is-primary" @click="saveParam">保存参数</button>
        </div>
      </div>
    </div>

    <!-- ============ Policy modal ============ -->
    <div
      v-if="policyModal"
      class="bank-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="网络与网关策略"
      @click.self="policyModal = false"
    >
      <div class="bank-modal">
        <div class="bank-modal-head">
          <h3>{{ editingPolicyId !== null ? '编辑网络与网关策略' : '新增网络与网关策略' }}</h3>
          <button type="button" class="bank-modal-close" aria-label="关闭" @click="policyModal = false">×</button>
        </div>
        <div class="bank-modal-body">
          <div class="bank-form-grid">
            <label class="bank-field"
              ><span>所属集群 *</span
              ><select v-model.number="policyForm.cluster_id" class="bank-select" :disabled="editingPolicyId !== null">
                <option v-for="c in clusters" :key="c.id" :value="c.id">{{ c.name }}</option>
              </select></label
            >
            <label class="bank-field span-2"
              ><span>策略名称 *</span
              ><input
                v-model="policyForm.name"
                class="bank-input"
                type="text"
                maxlength="128"
                placeholder="核心应用访问数据库白名单"
            /></label>
            <label class="bank-field"
              ><span>策略类型</span
              ><select v-model="policyForm.kind" class="bank-select">
                <option value="network">网络访问控制（network）</option>
                <option value="gateway">网关路由策略（gateway）</option>
              </select></label
            >
            <label class="bank-field"
              ><span>源地址 / CIDR {{ policyForm.kind === 'network' ? '*' : '（可选）' }}</span
              ><input v-model="policyForm.source" class="bank-input bank-mono" type="text" placeholder="10.20.32.0/24"
            /></label>
            <label class="bank-field"
              ><span>目标地址 / 上游服务 *</span
              ><input
                v-model="policyForm.destination"
                class="bank-input bank-mono"
                type="text"
                placeholder="10.20.33.5 或 batch-scheduler:8082"
            /></label>
            <label class="bank-field"
              ><span>端口</span
              ><input v-model.number="policyForm.port" class="bank-input" type="number" min="1" max="65535"
            /></label>
            <label class="bank-field"
              ><span>协议</span
              ><select v-model="policyForm.protocol" class="bank-select">
                <option v-for="p in ['TCP', 'UDP', 'ICMP', 'HTTP', 'HTTPS']" :key="p" :value="p">{{ p }}</option>
              </select></label
            >
            <label class="bank-field"
              ><span>动作</span
              ><select v-model="policyForm.action" class="bank-select">
                <option value="allow">允许（allow）</option>
                <option value="deny">拒绝（deny）</option>
              </select></label
            >
            <label class="bank-field"
              ><span>优先级（越小越先匹配）</span
              ><input v-model.number="policyForm.priority" class="bank-input" type="number" min="0" max="10000"
            /></label>
            <label class="bank-field span-2"
              ><span>TLS / 证书策略</span
              ><input v-model="policyForm.tls_mode" class="bank-input" type="text" placeholder="内部 CA · 自动续期"
            /></label>
            <label class="bank-field span-3"
              ><span>策略说明</span
              ><textarea v-model="policyForm.description" class="bank-textarea" rows="2" maxlength="512"></textarea>
            </label>
            <label class="bank-check span-3"><input v-model="policyForm.enabled" type="checkbox" /> 启用该策略</label>
          </div>
          <p v-if="policyError" class="bank-error-box" role="alert">{{ policyError }}</p>
        </div>
        <div class="bank-modal-foot">
          <button type="button" class="bank-btn" @click="policyModal = false">取消</button
          ><button type="button" class="bank-btn is-primary" @click="savePolicy">保存策略</button>
        </div>
      </div>
    </div>

    <template v-if="activeTab === 'legacy-cmdb'">
      <CmdbView />
    </template>
    <template v-else-if="activeTab === 'batch'">
      <BatchView />
    </template>
    <template v-else-if="activeTab === 'ssh'">
      <SshView />
    </template>
  </BankOpsShell>
</template>
