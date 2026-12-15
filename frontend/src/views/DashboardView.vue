<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import type { EChartsType } from 'echarts/core'
import { CalendarClock, Pin } from '@lucide/vue'
import ChartPanel from '@/components/ChartPanel.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { flowLineOption, heatmapOption, topologyOption } from '@/charts/options'
import {
  listAppAnnouncements,
  listCollaborations,
  listPendingPermissionRequests,
  type AppAnnouncementItem,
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
    const permPromise =
      auth.isAdmin || auth.isOperator
        ? listPendingPermissionRequests().catch(() => [])
        : Promise.resolve([])

    const targetApps = appContext.selectedApp
      ? [appContext.selectedApp]
      : appContext.authorizedApps.slice(0, 6)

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

    const [collabs, perms, ...annGroups] = await Promise.all([collabPromise, permPromise, ...annPromises])
    if (!bankSummaryLatest.isCurrent(token)) return

    openCollabCount.value = collabs.filter((c) => c.status !== 'resolved').length
    pendingPermCount.value = perms.length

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

function goAnnouncementApp(item: CalendarAnnouncementItem): void {
  appContext.selectApp(item.app_id)
  void router.push('/apps')
}

function goGovernanceOrApps(): void {
  void router.push(auth.isAdmin || auth.isOperator ? '/governance' : '/apps')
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
  void router.push('/cmdb')
}

const flowOption = computed(() =>
  flowLineOption(
    overview.value?.timeseries ?? { timestamps: [], avg_cpu: [], avg_mem: [], total_net_mbps: [] },
  ),
)

const heatmap = computed(() => overview.value?.heatmap ?? { hosts: [], metrics: [], data: [] })
const heatmapChartOption = computed(() => heatmapOption(heatmap.value))

const topology = ref(overview.value?.topology ?? { nodes: [], links: [] })
const topologyFingerprint = ref('')
const topologyChartOption = computed(() => topologyOption(topology.value))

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
watch(() => system.overview?.topology, () => updateTopology(), { immediate: true })

function bindTopologyClicks(chart: EChartsType): void {
  chart.off('click')
  chart.on('click', (params: unknown) => {
    const data = (params as { dataType?: string; data?: { id?: string; category?: number } })
    if (data.dataType !== 'node' || data.data?.category !== 2) return
    const rawId = String(data.data.id ?? '')
    if (!rawId.startsWith('NODE_')) return
    const assetId = Number(rawId.replace('NODE_', ''))
    if (Number.isFinite(assetId)) {
      void router.push({ path: '/observability', query: { asset_id: String(assetId) } })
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
    void router.push({ path: '/observability', query: { hostname } })
  })
}

function goAlerts(): void {
  void router.push('/alerts')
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
          @click="router.push('/apps')"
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

      <div data-testid="dashboard-maintenance-calendar" class="surface-card p-4">
        <div class="mb-2.5 flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-center gap-2">
            <CalendarClock class="h-4 w-4 text-ink-brand" />
            <h3 class="text-xs font-semibold text-ink-strong">近期业务系统维护窗口与预计更新时间公告</h3>
          </div>
          <button type="button" class="text-[11px] text-ink-brand underline" @click="router.push('/apps')">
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
                <span class="env-pill" :class="ann.env === 'all' ? 'border-line bg-surface text-ink-muted' : `env-pill-${ann.env}`">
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
      <div v-for="index in 5" :key="index" class="glass-card animate-pulse rounded-xl p-4">
        <div class="h-3 w-20 rounded bg-slate-700"></div>
        <div class="mt-3 h-7 w-24 rounded bg-slate-700"></div>
        <div class="mt-2 h-2 w-32 rounded bg-slate-800"></div>
      </div>
    </div>

    <!-- 拉取失败时明确报错并提供重试，绝不静默显示全 0 数据。 -->
    <div
      v-else-if="system.lastError && !overview"
      class="glass-card rounded-xl border border-rose-500/40 p-8 text-center"
      role="alert"
    >
      <div class="text-sm font-semibold text-rose-300">仪表盘数据加载失败</div>
      <div class="mx-auto mt-2 max-w-lg break-all text-xs text-slate-400">{{ system.lastError }}</div>
      <button type="button" class="cyber-btn mt-4 rounded-lg px-4 py-2 text-xs font-medium" :disabled="system.loading" @click="retryOverview">
        {{ system.loading ? '重试中...' : '重试加载' }}
      </button>
    </div>

    <!-- 首次使用：集群内没有任何服务器资产时给出引导入口。 -->
    <div v-else-if="overview && totalNodes === 0" class="glass-card rounded-xl p-10 text-center">
      <div class="text-sm font-semibold text-brand-200">集群中还没有纳管任何服务器资产</div>
      <p class="mx-auto mt-2 max-w-md text-xs text-slate-400">
        前往 CMDB 纳管服务器节点后，这里将展示实时 KPI、健康拓扑、资源热力图与聚合遥测曲线。
      </p>
      <button
        v-if="auth.isOperator"
        type="button"
        class="cyber-btn mt-4 rounded-lg px-4 py-2 text-xs font-medium"
        @click="goCmdb"
      >
        前往 CMDB 添加主机
      </button>
      <p v-else class="mt-3 text-[11px] text-slate-400">当前角色为只读，请联系管理员在 CMDB 纳管服务器节点。</p>
    </div>

    <template v-else>
      <div class="grid grid-cols-2 gap-4 lg:grid-cols-5">
        <button type="button" class="glass-card glass-card-interactive rounded-xl p-4 text-left hover:bg-brand-500/10" @click="goCmdb">
          <div class="text-xs text-slate-400">集群健康指数</div>
          <div class="mt-1 text-2xl font-bold text-brand-300">{{ overview?.kpis.health_score ?? 0 }}%</div>
          <div class="mt-1 text-[11px] text-slate-400">
            正常 {{ overview?.kpis.online_nodes ?? 0 }} · 预警 {{ overview?.kpis.warning_nodes ?? 0 }} · 异常
            {{ (overview?.kpis.critical_nodes ?? 0) + (overview?.kpis.offline_nodes ?? 0) }}
            <span v-if="(overview?.kpis.unknown_nodes ?? 0) > 0">
              · 未知 {{ overview?.kpis.unknown_nodes ?? 0 }}
            </span>
          </div>
        </button>
        <div class="glass-card rounded-xl p-4">
          <div class="text-xs text-slate-400">集群平均 CPU</div>
          <div class="mt-1 text-2xl font-bold text-brand-300">{{ overview?.kpis.avg_cpu ?? 0 }}%</div>
          <div class="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-slate-800">
            <div
              class="h-full rounded-full transition-all"
              :class="barColor(overview?.kpis.avg_cpu ?? 0)"
              :style="{ width: `${Math.min(100, overview?.kpis.avg_cpu ?? 0)}%` }"
            ></div>
          </div>
        </div>
        <div class="glass-card rounded-xl p-4">
          <div class="text-xs text-slate-400">集群平均内存</div>
          <div class="mt-1 text-2xl font-bold text-emerald-300">{{ overview?.kpis.avg_mem ?? 0 }}%</div>
          <div class="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-slate-800">
            <div
              class="h-full rounded-full transition-all"
              :class="barColor(overview?.kpis.avg_mem ?? 0)"
              :style="{ width: `${Math.min(100, overview?.kpis.avg_mem ?? 0)}%` }"
            ></div>
          </div>
        </div>
        <div class="glass-card rounded-xl p-4">
          <div class="text-xs text-slate-400">实时聚合吞吐 (入/出)</div>
          <div class="mt-1 text-xl font-bold text-brand-300">
            {{ overview?.kpis.total_net_in_mbps ?? 0 }} / {{ overview?.kpis.total_net_out_mbps ?? 0 }}
            <span class="text-xs font-normal">MB/s</span>
          </div>
          <div class="mt-1 text-[11px] text-slate-400">平均磁盘占用 {{ overview?.kpis.avg_disk ?? 0 }}%</div>
        </div>
        <button
          type="button"
          class="glass-card glass-card-interactive col-span-2 rounded-xl p-4 text-left hover:bg-rose-500/10 lg:col-span-1"
          :class="(overview?.kpis.firing_alerts_count ?? 0) > 0 ? 'alert-critical-glow' : ''"
          @click="goAlerts"
        >
          <div class="text-xs text-slate-400">活跃告警 / 审计记录</div>
          <div
            class="mt-1 text-2xl font-bold"
            :class="(overview?.kpis.firing_alerts_count ?? 0) > 0 ? 'text-rose-400' : 'text-emerald-300'"
          >
            {{ overview?.kpis.firing_alerts_count ?? 0 }}
            <span class="text-sm font-normal text-slate-400">/ {{ overview?.kpis.total_audit_logs ?? 0 }}</span>
          </div>
          <div class="mt-1 text-[11px] text-slate-400">批量运维任务总计 {{ overview?.kpis.total_batch_jobs ?? 0 }} 次</div>
        </button>
      </div>

      <div class="glass-card rounded-xl p-5">
        <div class="mb-2 flex flex-wrap items-center justify-between gap-1.5">
          <h3 class="text-sm font-semibold text-brand-200">集群资源趋势（CPU / 内存 / 网络）</h3>
          <span class="text-[11px] text-slate-400">
            每 5 秒自动同步 Psutil &amp; 集群心跳 · 时间轴: {{ timeZoneLabel() }}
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
        <div class="glass-card rounded-xl p-5">
          <div class="mb-2 flex flex-wrap items-center justify-between gap-1.5">
            <h3 class="text-sm font-semibold text-brand-200">集群拓扑</h3>
            <span class="text-[11px] text-slate-400">支持拖拽缩放 · 点击节点下钻监控</span>
          </div>
          <ChartPanel
            :option="topologyChartOption"
            height-class="h-80"
            :empty="topology.nodes.length === 0"
            empty-text="暂无拓扑节点"
            @ready="bindTopologyClicks"
          />
        </div>
        <div class="glass-card rounded-xl p-5">
          <div class="mb-2 flex flex-wrap items-center justify-between gap-1.5">
            <h3 class="text-sm font-semibold text-brand-200">节点资源利用率</h3>
            <span class="text-[11px] text-slate-400">CPU / 内存 / 磁盘 / 负载矩阵</span>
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
