<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { navigateToSubsystem } from '@/config/subsystems'
import type { EChartsType } from 'echarts/core'
import { CalendarClock, CheckSquare, MessageSquareWarning, Pin } from '@lucide/vue'
import ChartPanel from '@/components/ChartPanel.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { flowLineOption, heatmapOption, topologyOption } from '@/charts/options'
import {
  listAppAnnouncements,
  listCollaborations,
  listPendingPermissionRequests,
  listPipelineRuns,
  type AlertCollaborationItem,
  type AppAnnouncementItem,
  type PermissionRequestItem,
  type PipelineRunItem,
} from '@/api/bankPlatform'
import { useLatestRequest } from '@/composables/usePolling'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import { useSystemStore } from '@/stores/system'
import { barColor } from '@/utils/display'
import { fmtTime, timeZoneLabel } from '@/utils/time'

interface CalendarAnnouncementItem extends AppAnnouncementItem {
  app_name: string
  app_code: string
}

const router = useRouter()
const system = useSystemStore()
const auth = useAuthStore()
const appContext = useAppContextStore()

const pendingPermCount = ref(0)
const openCollabCount = ref(0)
const pendingPermItems = ref<PermissionRequestItem[]>([])
const waitingQaRuns = ref<PipelineRunItem[]>([])
const waitingApprovalRuns = ref<PipelineRunItem[]>([])
const openCollabItems = ref<AlertCollaborationItem[]>([])
const calendarItems = ref<CalendarAnnouncementItem[]>([])
const loadingBankSummary = ref(false)
const bankSummaryLatest = useLatestRequest()

const overview = computed(() => system.overview)
const loading = computed(() => system.loading && !system.overview)
const totalNodes = computed(
  () =>
    (overview.value?.kpis.online_nodes ?? 0) +
    (overview.value?.kpis.warning_nodes ?? 0) +
    (overview.value?.kpis.critical_nodes ?? 0) +
    (overview.value?.kpis.offline_nodes ?? 0) +
    (overview.value?.kpis.unknown_nodes ?? 0),
)

async function loadBankSummary(): Promise<void> {
  const token = bankSummaryLatest.begin()
  loadingBankSummary.value = true
  try {
    const appId = appContext.selectedAppId ?? undefined
    const collabPromise = listCollaborations({ app_id: appId }).catch(() => [])
    const qaRunsPromise = listPipelineRuns({ app_id: appId, status: 'waiting_qa', limit: 10 }).catch(() => [])
    const approvalRunsPromise = listPipelineRuns({ app_id: appId, status: 'waiting_approval', limit: 10 }).catch(
      () => [],
    )
    const permPromise =
      auth.isAdmin || auth.isOperator ? listPendingPermissionRequests().catch(() => []) : Promise.resolve([])

    const targetApps = appContext.selectedApp ? [appContext.selectedApp] : appContext.authorizedApps.slice(0, 6)

    const annPromises = targetApps.map((app) =>
      listAppAnnouncements(app.id)
        .then((rows) =>
          rows.map((row) => ({
            ...row,
            app_name: app.name,
            app_code: app.code,
          })),
        )
        .catch(() => [] as CalendarAnnouncementItem[]),
    )

    const [collabs, qaRuns, approvalRuns, perms, ...annGroups] = await Promise.all([
      collabPromise,
      qaRunsPromise,
      approvalRunsPromise,
      permPromise,
      ...annPromises,
    ])
    if (!bankSummaryLatest.isCurrent(token)) return

    const openCollabs = collabs.filter((c) => c.status !== 'resolved')
    openCollabCount.value = openCollabs.length
    openCollabItems.value = openCollabs.slice(0, 5)

    pendingPermCount.value = perms.length
    pendingPermItems.value = perms.slice(0, 4)

    waitingQaRuns.value = qaRuns.slice(0, 4)
    waitingApprovalRuns.value = approvalRuns.slice(0, 4)

    const mergedAnns = annGroups
      .flat()
      .filter((item) => item.planned_update_time || item.is_pinned)
      .sort((a, b) => {
        if (a.is_pinned !== b.is_pinned) return a.is_pinned ? -1 : 1
        const ta = a.planned_update_time || a.created_at || ''
        const tb = b.planned_update_time || b.created_at || ''
        return ta.localeCompare(tb)
      })
      .slice(0, 6)
    calendarItems.value = mergedAnns
  } finally {
    if (bankSummaryLatest.isCurrent(token)) {
      loadingBankSummary.value = false
    }
  }
}

function goPipelineRun(run: PipelineRunItem): void {
  appContext.selectApp(run.app_id)
  navigateToSubsystem('dev-release', `/dev-release?tab=pipeline&run=${encodeURIComponent(String(run.id))}`)
}

function goAnnouncementApp(item: CalendarAnnouncementItem): void {
  appContext.selectApp(item.app_id)
  navigateToSubsystem('dev-release', '/apps')
}

function goGovernanceOrApps(): void {
  if (auth.isAdmin || auth.isOperator) {
    navigateToSubsystem('aam', '/permissions')
    return
  }
  navigateToSubsystem('dev-release', '/apps')
}

onMounted(() => {
  void system.loadOverview()
})

watch(
  () => [appContext.selectedAppId, appContext.authorizedApps.map((a) => a.id).join(',')],
  () => {
    void loadBankSummary()
  },
  { immediate: true },
)

function retryOverview(): void {
  void system.loadOverview(true)
}

function goCmdb(): void {
  navigateToSubsystem('infra', '/cmdb')
}

const flowOption = computed(() =>
  flowLineOption(
    overview.value?.timeseries ?? { timestamps: [], avg_cpu: [], avg_mem: [], total_net_mbps: [] },
    appContext.theme,
  ),
)

const heatmap = computed(() => overview.value?.heatmap ?? { hosts: [], metrics: [], data: [] })
const heatmapChartOption = computed(() => heatmapOption(heatmap.value, appContext.theme))

const topology = ref(overview.value?.topology ?? { nodes: [], links: [] })
const topologyFingerprint = ref('')
const topologyChartOption = computed(() => topologyOption(topology.value, appContext.theme))

function updateTopology(): void {
  const next = system.overview?.topology
  if (!next) return
  const fingerprint = JSON.stringify({
    nodes: next.nodes.map((node) => `${node.id}|${node.status}|${node.value}`),
    links: next.links.map((link) => `${link.source}>${link.target}`),
  })
  if (fingerprint === topologyFingerprint.value) return
  topologyFingerprint.value = fingerprint
  topology.value = next
}

// Re-evaluate whenever the polled overview changes.
watch(
  () => system.overview?.topology,
  () => updateTopology(),
  { immediate: true },
)

function bindTopologyClicks(chart: EChartsType): void {
  chart.off('click')
  chart.on('click', (params: unknown) => {
    const data = params as { dataType?: string; data?: { id?: string; category?: number } }
    if (data.dataType !== 'node' || data.data?.category !== 2) return
    const rawId = String(data.data.id ?? '')
    if (!rawId.startsWith('NODE_')) return
    const assetId = Number(rawId.replace('NODE_', ''))
    if (Number.isFinite(assetId)) {
      void router.push({ path: '/monitor-collab', query: { tab: 'observability', asset_id: String(assetId) } })
    }
  })
}

/**
 * 热力图下钻：xAxis 为指标（cpu/mem/disk/load），yAxis 为主机名。
 * 点击单元格跳转到对应主机的可观测性页。
 */
function bindHeatmapClicks(chart: EChartsType): void {
  chart.off('click')
  chart.on('click', (params: unknown) => {
    const data = params as { componentType?: string; value?: [number, number, number] }
    if (data.componentType !== 'series') return
    const cell = data.value
    if (!cell || cell.length < 3) return
    const hostIndex = cell[1]
    const hostname = heatmap.value.hosts[hostIndex]
    if (!hostname) return
    void router.push({ path: '/monitor-collab', query: { tab: 'observability', hostname } })
  })
}

function goAlerts(): void {
  void router.push({ path: '/monitor-collab', query: { tab: 'alerts' } })
}
</script>

<template>
  <section class="space-y-5 p-4 sm:p-6">
    <!-- 银行融合待办与维护日历摘要区 -->
    <div class="space-y-3">
      <div data-testid="bank-summary-strip" class="bank-kpi-strip">
        <button
          type="button"
          class="bank-kpi-cell text-left transition-colors hover:bg-surface-hover"
          @click="navigateToSubsystem('dev-release', '/apps')"
        >
          <div class="text-[11px] text-ink-subtle">已纳管业务系统</div>
          <div class="tabular-mono mt-1 text-xl font-bold text-ink-brand">
            {{ appContext.authorizedApps.length }}
          </div>
          <div class="mt-0.5 text-[11px] text-ink-muted">点击进入应用中心档案</div>
        </button>

        <button
          type="button"
          class="bank-kpi-cell text-left transition-colors hover:bg-surface-hover"
          @click="router.push('/monitor-collab')"
        >
          <div class="text-[11px] text-ink-subtle">待处理告警协同</div>
          <div
            class="tabular-mono mt-1 text-xl font-bold"
            :class="openCollabCount > 0 ? 'text-status-warning' : 'text-status-success'"
          >
            {{ openCollabCount }}
          </div>
          <div class="mt-0.5 text-[11px] text-ink-muted">点击前往告警 @ 协同处理</div>
        </button>

        <button
          type="button"
          class="bank-kpi-cell text-left transition-colors hover:bg-surface-hover"
          @click="goGovernanceOrApps"
        >
          <div class="text-[11px] text-ink-subtle">待审批权限申请</div>
          <div
            class="tabular-mono mt-1 text-xl font-bold"
            :class="pendingPermCount > 0 ? 'text-status-danger' : 'text-ink-strong'"
          >
            {{ pendingPermCount }}
          </div>
          <div class="mt-0.5 text-[11px] text-ink-muted">
            {{ auth.isAdmin || auth.isOperator ? '点击进入安全与治理审批' : '查看已授权应用' }}
          </div>
        </button>

        <button
          type="button"
          class="bank-kpi-cell text-left transition-colors hover:bg-surface-hover"
          @click="router.push('/monitor-collab')"
        >
          <div class="text-[11px] text-ink-subtle">未读 @ 协同提醒</div>
          <div class="tabular-mono mt-1 text-xl font-bold text-ink-strong">
            {{ appContext.unreadCount }}
          </div>
          <div class="mt-0.5 text-[11px] text-ink-muted">支持站内 @ 提及实时通知</div>
        </button>
      </div>

      <div data-testid="dashboard-role-todos" class="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <!-- Category 1: Approval & Signoff Todos -->
        <div class="surface-card space-y-2.5 p-4">
          <div class="flex items-center justify-between gap-2 border-b border-line pb-2">
            <div class="flex items-center gap-2">
              <CheckSquare class="h-4 w-4 text-ink-brand" />
              <h3 class="text-xs font-semibold text-ink-strong">第一类待办：审批与发布签核</h3>
            </div>
            <span class="status-badge status-badge-info">
              {{ pendingPermItems.length + waitingQaRuns.length + waitingApprovalRuns.length }} 项
            </span>
          </div>
          <div
            v-if="pendingPermItems.length === 0 && waitingQaRuns.length === 0 && waitingApprovalRuns.length === 0"
            class="rounded-control border border-dashed border-line py-4 text-center text-xs text-ink-subtle"
          >
            暂无待签核发布或待审批权限工单
          </div>
          <div v-else class="space-y-1.5">
            <button
              v-for="req in pendingPermItems"
              :key="`perm-${req.id}`"
              type="button"
              class="flex w-full items-center justify-between gap-2 rounded-control border border-line bg-surface-raised px-3 py-2 text-left text-xs hover:bg-surface-hover"
              @click="navigateToSubsystem('aam', '/permissions')"
            >
              <span class="truncate font-medium text-ink-strong">
                [权限审批] {{ req.applicant_username }} 申请 {{ req.app_name || req.app_code }} ({{ req.role }})
              </span>
              <StatusBadge tone="warning" label="待审批" />
            </button>

            <div v-if="waitingQaRuns.length > 0" data-testid="todo-waiting-qa" class="space-y-1 pt-1">
              <div class="text-[11px] font-semibold text-ink-muted">待测试二次比对</div>
              <button
                v-for="run in waitingQaRuns"
                :key="`qa-${run.id}`"
                type="button"
                class="flex w-full items-center justify-between gap-2 rounded-control border border-line bg-surface-raised px-3 py-2 text-left text-xs hover:bg-surface-hover"
                @click="goPipelineRun(run)"
              >
                <span class="truncate font-medium text-ink-strong">
                  #{{ run.id }} {{ run.version_ref }} ({{
                    appContext.authorizedApps.find((a) => a.id === run.app_id)?.name || `App#${run.app_id}`
                  }})
                </span>
                <StatusBadge tone="warning" label="待测试二次比对" />
              </button>
            </div>

            <div v-if="waitingApprovalRuns.length > 0" data-testid="todo-waiting-approval" class="space-y-1 pt-1">
              <div class="text-[11px] font-semibold text-ink-muted">待审批发布</div>
              <button
                v-for="run in waitingApprovalRuns"
                :key="`ops-${run.id}`"
                type="button"
                class="flex w-full items-center justify-between gap-2 rounded-control border border-line bg-surface-raised px-3 py-2 text-left text-xs hover:bg-surface-hover"
                @click="goPipelineRun(run)"
              >
                <span class="truncate font-medium text-ink-strong">
                  #{{ run.id }} {{ run.version_ref }} ({{
                    appContext.authorizedApps.find((a) => a.id === run.app_id)?.name || `App#${run.app_id}`
                  }})
                </span>
                <StatusBadge tone="warning" label="待审批发布" />
              </button>
            </div>
          </div>
        </div>

        <!-- Category 2: Alert Collaboration & @Mention Todos -->
        <div class="surface-card space-y-2.5 p-4">
          <div class="flex items-center justify-between gap-2 border-b border-line pb-2">
            <div class="flex items-center gap-2">
              <MessageSquareWarning class="h-4 w-4 text-status-warning" />
              <h3 class="text-xs font-semibold text-ink-strong">第二类待办：告警排查与 @ 协同提醒</h3>
            </div>
            <span class="status-badge status-badge-warning">
              {{ openCollabItems.length }} 协同 · {{ appContext.unreadCount }} 未读
            </span>
          </div>
          <div
            v-if="openCollabItems.length === 0 && appContext.notifications.filter((n) => !n.is_read).length === 0"
            class="rounded-control border border-dashed border-line py-4 text-center text-xs text-ink-subtle"
          >
            暂无待排查告警协同或未读 @ 提醒
          </div>
          <div v-else class="space-y-1.5">
            <button
              v-for="col in openCollabItems"
              :key="`col-${col.id}`"
              type="button"
              class="flex w-full items-center justify-between gap-2 rounded-control border border-line bg-surface-raised px-3 py-2 text-left text-xs hover:bg-surface-hover"
              @click="router.push({ path: '/monitor-collab', query: { tab: 'collab', collab_id: String(col.id) } })"
            >
              <span class="truncate font-medium text-ink-strong">[{{ col.app_name }}] {{ col.title }}</span>
              <StatusBadge
                :tone="col.status === 'open' ? 'danger' : 'warning'"
                :label="col.status === 'open' ? '待排查' : '排查中'"
              />
            </button>
            <button
              v-for="notif in appContext.notifications.filter((n) => !n.is_read).slice(0, 3)"
              :key="`notif-${notif.id}`"
              type="button"
              class="flex w-full items-center justify-between gap-2 rounded-control border border-line bg-surface-raised px-3 py-2 text-left text-xs hover:bg-surface-hover"
              @click="router.push('/monitor-collab')"
            >
              <span class="truncate text-ink">{{ notif.title }}</span>
              <StatusBadge tone="info" label="未读提醒" />
            </button>
          </div>
        </div>
      </div>

      <div data-testid="dashboard-maintenance-calendar" class="surface-card p-4">
        <div class="mb-2.5 flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-center gap-2">
            <CalendarClock class="h-4 w-4 text-ink-brand" />
            <h3 class="text-xs font-semibold text-ink-strong">近期业务系统维护窗口与预计更新时间公告</h3>
          </div>
          <button
            type="button"
            class="text-[11px] text-ink-brand underline"
            @click="navigateToSubsystem('dev-release', '/apps')"
          >
            查看全部应用公告
          </button>
        </div>

        <div
          v-if="calendarItems.length === 0"
          class="rounded-control border border-dashed border-line py-3 text-center text-xs text-ink-subtle"
        >
          {{ loadingBankSummary ? '正在聚合各业务系统维护日历...' : '近期暂无计划更新窗口公告' }}
        </div>
        <div v-else class="grid grid-cols-1 gap-2 md:grid-cols-2 xl:grid-cols-3">
          <button
            v-for="ann in calendarItems"
            :key="`${ann.app_id}-${ann.id}`"
            type="button"
            class="flex flex-col gap-1 rounded-control border border-line bg-surface-raised p-2.5 text-left transition-colors hover:border-brand-600/50 hover:bg-surface-hover"
            @click="goAnnouncementApp(ann)"
          >
            <div class="flex items-center justify-between gap-2">
              <div class="flex items-center gap-1.5">
                <Pin v-if="ann.is_pinned" class="h-3 w-3 text-ink-brand" />
                <span class="text-[11px] font-semibold text-ink-brand">{{ ann.app_name }}</span>
                <span
                  class="env-pill"
                  :class="ann.env === 'all' ? 'border-line bg-surface text-ink-muted' : `env-pill-${ann.env}`"
                >
                  {{ ann.env.toUpperCase() }}
                </span>
              </div>
              <StatusBadge
                :tone="ann.severity === 'critical' ? 'danger' : ann.severity === 'warning' ? 'warning' : 'info'"
                :label="ann.severity === 'critical' ? '高危窗口' : ann.severity === 'warning' ? '变更窗口' : '例行维护'"
              />
            </div>
            <div class="truncate text-xs font-semibold text-ink-strong">{{ ann.title }}</div>
            <div class="tabular-mono text-[11px] text-ink-muted">
              预计更新：{{ ann.planned_update_time ? fmtTime(ann.planned_update_time) : fmtTime(ann.created_at) }}
            </div>
          </button>
        </div>
      </div>
    </div>

    <div v-if="loading && !overview" class="grid grid-cols-2 gap-4 lg:grid-cols-5">
      <div v-for="index in 5" :key="index" class="surface-card animate-pulse rounded-card p-4">
        <div class="h-3 w-20 rounded bg-surface-sunken"></div>
        <div class="mt-3 h-7 w-24 rounded bg-surface-sunken"></div>
        <div class="mt-2 h-2 w-32 rounded bg-surface-raised"></div>
      </div>
    </div>

    <!-- 拉取失败时明确报错并提供重试，绝不静默显示全 0 数据。 -->
    <div
      v-else-if="system.lastError && !overview"
      class="surface-card rounded-card border border-status-danger/40 p-8 text-center"
      role="alert"
    >
      <div class="text-sm font-semibold text-status-danger">仪表盘数据加载失败</div>
      <div class="mx-auto mt-2 max-w-lg break-all text-xs text-ink-muted">{{ system.lastError }}</div>
      <button type="button" class="btn btn-primary mt-4" :disabled="system.loading" @click="retryOverview">
        {{ system.loading ? '重试中...' : '重试加载' }}
      </button>
    </div>

    <!-- 首次使用：集群内没有任何服务器资产时给出引导入口。 -->
    <div v-else-if="overview && totalNodes === 0" class="surface-card rounded-card p-10 text-center">
      <div class="text-sm font-semibold text-ink-strong">集群中还没有纳管任何服务器资产</div>
      <p class="mx-auto mt-2 max-w-md text-xs text-ink-muted">
        前往 CMDB 纳管服务器节点后，这里将展示实时 KPI、健康拓扑、资源热力图与聚合遥测曲线。
      </p>
      <button v-if="auth.isOperator" type="button" class="btn btn-primary mt-4" @click="goCmdb">
        前往 CMDB 添加主机
      </button>
      <p v-else class="mt-3 text-[11px] text-ink-subtle">当前角色为只读，请联系管理员在 CMDB 纳管服务器节点。</p>
    </div>

    <template v-else>
      <div class="grid grid-cols-2 gap-4 lg:grid-cols-5">
        <button type="button" class="surface-card glass-card-interactive rounded-card p-4 text-left" @click="goCmdb">
          <div class="text-xs text-ink-muted">集群健康指数</div>
          <div class="tabular-mono mt-1 text-2xl font-bold text-ink-brand">{{ overview?.kpis.health_score ?? 0 }}%</div>
          <div class="mt-1 text-[11px] text-ink-subtle">
            正常 {{ overview?.kpis.online_nodes ?? 0 }} · 预警 {{ overview?.kpis.warning_nodes ?? 0 }} · 异常
            {{ (overview?.kpis.critical_nodes ?? 0) + (overview?.kpis.offline_nodes ?? 0) }}
            <span v-if="(overview?.kpis.unknown_nodes ?? 0) > 0"> · 未知 {{ overview?.kpis.unknown_nodes ?? 0 }} </span>
          </div>
        </button>
        <div class="surface-card rounded-card p-4">
          <div class="text-xs text-ink-muted">集群平均 CPU</div>
          <div class="tabular-mono mt-1 text-2xl font-bold text-ink-brand">{{ overview?.kpis.avg_cpu ?? 0 }}%</div>
          <div class="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-surface-sunken">
            <div
              class="h-full rounded-full transition-all"
              :class="barColor(overview?.kpis.avg_cpu ?? 0)"
              :style="{ width: `${Math.min(100, overview?.kpis.avg_cpu ?? 0)}%` }"
            ></div>
          </div>
        </div>
        <div class="surface-card rounded-card p-4">
          <div class="text-xs text-ink-muted">集群平均内存</div>
          <div class="tabular-mono mt-1 text-2xl font-bold text-status-success">{{ overview?.kpis.avg_mem ?? 0 }}%</div>
          <div class="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-surface-sunken">
            <div
              class="h-full rounded-full transition-all"
              :class="barColor(overview?.kpis.avg_mem ?? 0)"
              :style="{ width: `${Math.min(100, overview?.kpis.avg_mem ?? 0)}%` }"
            ></div>
          </div>
        </div>
        <div class="surface-card rounded-card p-4">
          <div class="text-xs text-ink-muted">实时聚合吞吐 (入/出)</div>
          <div class="tabular-mono mt-1 text-xl font-bold text-ink-brand">
            {{ overview?.kpis.total_net_in_mbps ?? 0 }} / {{ overview?.kpis.total_net_out_mbps ?? 0 }}
            <span class="text-xs font-normal text-ink-muted">MB/s</span>
          </div>
          <div class="mt-1 text-[11px] text-ink-subtle">平均磁盘占用 {{ overview?.kpis.avg_disk ?? 0 }}%</div>
        </div>
        <button
          type="button"
          class="surface-card glass-card-interactive col-span-2 rounded-card p-4 text-left lg:col-span-1"
          :class="(overview?.kpis.firing_alerts_count ?? 0) > 0 ? 'alert-critical-glow' : ''"
          @click="goAlerts"
        >
          <div class="text-xs text-ink-muted">活跃告警 / 审计记录</div>
          <div
            class="tabular-mono mt-1 text-2xl font-bold"
            :class="(overview?.kpis.firing_alerts_count ?? 0) > 0 ? 'text-status-danger' : 'text-status-success'"
          >
            {{ overview?.kpis.firing_alerts_count ?? 0 }}
            <span class="text-sm font-normal text-ink-muted">/ {{ overview?.kpis.total_audit_logs ?? 0 }}</span>
          </div>
          <div class="mt-1 text-[11px] text-ink-subtle">
            批量运维任务总计 {{ overview?.kpis.total_batch_jobs ?? 0 }} 次
          </div>
        </button>
      </div>

      <div class="surface-card rounded-card p-5">
        <div class="mb-2 flex flex-wrap items-center justify-between gap-1.5">
          <h3 class="text-sm font-semibold text-ink-strong">集群资源趋势（CPU / 内存 / 网络）</h3>
          <span class="text-[11px] text-ink-subtle">
            local 为本机真实采集 · password/key 为远程 SSH/TCP 探测 · simulated 为仿真节点（非真实集群）· 时间轴:
            {{ timeZoneLabel() }}
          </span>
        </div>
        <ChartPanel
          :option="flowOption"
          height-class="h-72"
          :loading="system.loading && !overview"
          :empty="(overview?.timeseries.timestamps.length ?? 0) === 0"
          empty-text="暂无遥测时序数据"
        />
      </div>

      <div class="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <div class="surface-card rounded-card p-5">
          <div class="mb-2 flex flex-wrap items-center justify-between gap-1.5">
            <h3 class="text-sm font-semibold text-ink-strong">集群拓扑</h3>
            <span class="text-[11px] text-ink-subtle">支持拖拽缩放 · 点击节点下钻监控</span>
          </div>
          <ChartPanel
            :option="topologyChartOption"
            height-class="h-80"
            :empty="topology.nodes.length === 0"
            empty-text="暂无拓扑节点"
            @ready="bindTopologyClicks"
          />
        </div>
        <div class="surface-card rounded-card p-5">
          <div class="mb-2 flex flex-wrap items-center justify-between gap-1.5">
            <h3 class="text-sm font-semibold text-ink-strong">节点资源利用率</h3>
            <span class="text-[11px] text-ink-subtle">CPU / 内存 / 磁盘 / 负载矩阵</span>
          </div>
          <ChartPanel
            :option="heatmapChartOption"
            height-class="h-80"
            :empty="heatmap.data.length === 0"
            empty-text="暂无资源利用率数据（点击单元格可下钻主机监控）"
            @ready="bindHeatmapClicks"
          />
        </div>
      </div>
    </template>
  </section>
</template>
