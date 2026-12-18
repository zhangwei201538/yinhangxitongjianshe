<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Play, Pause } from '@lucide/vue'
import ChartPanel from '@/components/ChartPanel.vue'
import MetricsViewerModal from '@/components/MetricsViewerModal.vue'
import { api } from '@/api/client'
import { nodeMetricsOption } from '@/charts/options'
import { useLatestRequest, usePolling } from '@/composables/usePolling'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import { useCmdbStore } from '@/stores/cmdb'
import { useUiStore } from '@/stores/ui'
import { statusBadgeClass, statusLabel, telemetrySourceBadgeClass, telemetrySourceLabel } from '@/utils/display'
import { fmtTime, timeZoneLabel } from '@/utils/time'
import {
  parseWsSessionRevoked,
  shouldReconnectWs,
  WS_SESSION_REVOKED_CODE,
  WS_SESSION_REVOKED_MESSAGE,
  wsCloseMessage,
} from '@/utils/wsSession'
import type { MetricPoint, SystemLog } from '@/api/types'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const appContext = useAppContextStore()
const cmdb = useCmdbStore()
const ui = useUiStore()

const selectedAssetId = ref<number | null>(null)
const selectedAsset = computed(() => cmdb.allAssets.find((asset) => asset.id === selectedAssetId.value) ?? null)
const metricRows = ref<MetricPoint[]>([])
const metricLoading = ref(false)
const metricError = ref('')
const metricsModalOpen = ref(false)
const metricsLatest = useLatestRequest()
const metricLimit = ref(30)

const chartOption = computed(() => nodeMetricsOption(metricRows.value, appContext.theme))

function assetIdFromRoute(): number | null {
  const raw = Array.isArray(route.query.asset_id) ? route.query.asset_id[0] : route.query.asset_id
  const parsed = Number(raw)
  return Number.isFinite(parsed) && parsed > 0 ? parsed : null
}

/** 支持以 hostname 下钻（如仪表盘热力图点击）：解析为主机名匹配的资产 id。 */
function assetIdFromRouteHostname(): number | null {
  const raw = Array.isArray(route.query.hostname) ? route.query.hostname[0] : route.query.hostname
  const hostname = typeof raw === 'string' ? raw.trim() : ''
  if (!hostname) return null
  return cmdb.allAssets.find((asset) => asset.hostname === hostname)?.id ?? null
}

function applyRouteSelection(): void {
  const wanted = assetIdFromRoute() ?? assetIdFromRouteHostname()
  if (wanted && cmdb.allAssets.some((asset) => asset.id === wanted)) {
    selectedAssetId.value = wanted
    return
  }
  if (selectedAssetId.value && cmdb.allAssets.some((asset) => asset.id === selectedAssetId.value)) return
  const first = cmdb.allAssets[0]
  selectedAssetId.value = first ? first.id : null
}

watch(
  () => route.query.asset_id,
  () => applyRouteSelection(),
)
watch(
  () => route.query.hostname,
  () => applyRouteSelection(),
)
watch(
  () => cmdb.allAssets.length,
  () => applyRouteSelection(),
)
watch(selectedAssetId, () => {
  metricRows.value = []
  void loadNodeMetrics()
})
watch(metricLimit, () => {
  void loadNodeMetrics()
})

function onAssetSelect(): void {
  if (!selectedAssetId.value) return
  void router.replace({ path: '/observability', query: { ...route.query, asset_id: String(selectedAssetId.value) } })
}

async function loadNodeMetrics(): Promise<void> {
  const assetId = selectedAssetId.value
  if (!assetId) return
  const token = metricsLatest.begin()
  metricLoading.value = true
  metricError.value = ''
  try {
    const rows = await api.get<MetricPoint[]>(
      `/observability/metrics/history?asset_id=${assetId}&limit=${metricLimit.value}`,
    )
    if (!metricsLatest.isCurrent(token) || selectedAssetId.value !== assetId) return
    metricRows.value = rows
  } catch (error) {
    if (metricsLatest.isCurrent(token) && selectedAssetId.value === assetId)
      metricError.value = (error as Error).message
  } finally {
    if (metricsLatest.isCurrent(token)) metricLoading.value = false
  }
}

usePolling(() => loadNodeMetrics(), 5000, { enabled: () => selectedAssetId.value !== null })

// ---------- Live log stream ----------
const logs = ref<SystemLog[]>([])
const logLoading = ref(false)
const logError = ref('')
const logFilter = reactive({ hostname: 'ALL', level: 'ALL', service: '', keyword: '' })
// Syslog 可能来自未纳管主机：主机筛选选项在资产列表基础上并入已加载日志里的主机名。
const logHostOptions = computed(() => {
  const hostnames = new Set(cmdb.allAssets.map((asset) => asset.hostname))
  for (const item of logs.value) {
    if (item.hostname) hostnames.add(item.hostname)
  }
  return [...hostnames].sort((a, b) => a.localeCompare(b))
})
const logPaused = ref(false)
const PAUSED_BUFFER_LIMIT = 500
const pausedBuffer = ref<SystemLog[]>([])
const pendingPausedCount = computed(() => pausedBuffer.value.length)
const logWsConnected = ref(false)
const logWsRevoked = ref(false)
// 写入测试日志时的主机名默认值：无纳管资产时退化为通用占位，避免下拉框空白。
const newLog = reactive({ hostname: '', service: 'aether-api', level: 'WARN', message: '' })
const newLogHostname = computed(() => newLog.hostname || (cmdb.allAssets[0]?.hostname ?? 'control-plane-local'))
const ingestBusy = ref(false)
const logLatest = useLatestRequest()

let socket: WebSocket | null = null
let reconnectTimer: number | null = null
let reconnectAttempts = 0
let disposed = false

async function loadLogs(): Promise<void> {
  const token = logLatest.begin()
  logLoading.value = true
  logError.value = ''
  try {
    const params = new URLSearchParams({ limit: '100' })
    if (logFilter.hostname !== 'ALL') params.set('hostname', logFilter.hostname)
    if (logFilter.level !== 'ALL') params.set('level', logFilter.level)
    if (logFilter.service.trim()) params.set('service', logFilter.service.trim())
    if (logFilter.keyword.trim()) params.set('keyword', logFilter.keyword.trim())
    const rows = await api.get<SystemLog[]>(`/observability/logs?${params.toString()}`)
    if (logLatest.isCurrent(token)) logs.value = rows
  } catch (error) {
    if (logLatest.isCurrent(token)) logError.value = (error as Error).message
  } finally {
    if (logLatest.isCurrent(token)) logLoading.value = false
  }
}

function matchesFilter(item: SystemLog): boolean {
  if (logFilter.hostname !== 'ALL' && item.hostname !== logFilter.hostname) return false
  if (logFilter.level !== 'ALL' && item.level !== logFilter.level) return false
  if (logFilter.service.trim() && item.service !== logFilter.service.trim()) return false
  if (logFilter.keyword.trim() && !item.message.toLowerCase().includes(logFilter.keyword.trim().toLowerCase()))
    return false
  return true
}

/** 暂停滚动期间新日志进入有上限的缓冲区，恢复时一次性合并渲染，不静默丢弃。 */
function stashPausedLog(item: SystemLog): void {
  pausedBuffer.value.unshift(item)
  if (pausedBuffer.value.length > PAUSED_BUFFER_LIMIT) pausedBuffer.value.length = PAUSED_BUFFER_LIMIT
}

function toggleLogPause(): void {
  if (!logPaused.value) {
    logPaused.value = true
    return
  }
  logPaused.value = false
  if (pausedBuffer.value.length > 0) {
    const merged = [...pausedBuffer.value.reverse(), ...logs.value]
    logs.value = merged.slice(0, 200)
    pausedBuffer.value = []
  }
}

function scheduleReconnect(): void {
  if (disposed) return
  if (reconnectTimer !== null) window.clearTimeout(reconnectTimer)
  const delay = Math.min(15000, 1200 * Math.pow(1.6, reconnectAttempts))
  reconnectAttempts += 1
  reconnectTimer = window.setTimeout(() => {
    reconnectTimer = null
    void connectLogWs()
  }, delay)
}

async function connectLogWs(): Promise<void> {
  if (disposed || document.hidden) return
  if (socket && (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING)) return
  closeSocket(false)
  let next: WebSocket
  try {
    next = await api.openWs('/api/v1/observability/ws/logs')
  } catch (error) {
    if ((error as { status?: number }).status === 401) {
      // Auth failure (e.g. revoked session): never loop on ticket/refresh requests.
      logWsRevoked.value = true
      ui.notify(wsCloseMessage(WS_SESSION_REVOKED_CODE) ?? '会话已失效', 'error')
      return
    }
    scheduleReconnect()
    return
  }
  // The ticket request awaited above: the component may have unmounted meanwhile.
  if (disposed) {
    next.onclose = null
    next.onmessage = null
    next.close()
    return
  }
  socket = next
  next.onopen = () => {
    logWsConnected.value = true
    logWsRevoked.value = false
    reconnectAttempts = 0
  }
  next.onclose = (event) => {
    logWsConnected.value = false
    if (logWsRevoked.value) return
    if (event.code === 4410) {
      logWsRevoked.value = true
      const message = wsCloseMessage(event.code) ?? '会话已失效'
      ui.notify(message, 'error')
      return
    }
    if (!shouldReconnectWs(event.code)) {
      ui.notify(wsCloseMessage(event.code) ?? '实时日志流连接被拒绝', 'error')
      return
    }
    if (!disposed) scheduleReconnect()
  }
  next.onerror = () => {
    logWsConnected.value = false
  }
  next.onmessage = (event) => {
    const revoked = parseWsSessionRevoked(event.data)
    if (revoked) {
      logWsRevoked.value = true
      logWsConnected.value = false
      ui.notify(revoked, 'error')
      return
    }
    if (!matchesFilterInput(String(event.data))) return
    try {
      const item = JSON.parse(String(event.data)) as SystemLog
      if (!matchesFilter(item)) return
      if (logPaused.value) {
        stashPausedLog(item)
        return
      }
      logs.value.unshift(item)
      if (logs.value.length > 200) logs.value.pop()
    } catch {
      // Ignore malformed stream frames.
    }
  }
}

/** Cheap pre-filter on the raw frame before JSON parsing large payloads. */
function matchesFilterInput(raw: string): boolean {
  if (logFilter.keyword.trim()) {
    try {
      return raw.toLowerCase().includes(logFilter.keyword.trim().toLowerCase())
    } catch {
      return true
    }
  }
  return true
}

function closeSocket(clearReconnect = true): void {
  if (clearReconnect && reconnectTimer !== null) {
    window.clearTimeout(reconnectTimer)
    reconnectTimer = null
  }
  if (socket) {
    socket.onclose = null
    socket.onmessage = null
    socket.close()
    socket = null
  }
  logWsConnected.value = false
}

function onVisibility(): void {
  if (disposed) return
  if (document.hidden) {
    closeSocket()
  } else {
    void connectLogWs()
  }
}

async function ingestLog(): Promise<void> {
  if (!newLog.message.trim() || ingestBusy.value) {
    if (!newLog.message.trim()) ui.notify('请输入测试日志内容', 'error')
    return
  }
  ingestBusy.value = true
  try {
    await api.post('/observability/logs', {
      hostname: newLogHostname.value,
      service: newLog.service,
      level: newLog.level,
      message: newLog.message.trim(),
    })
    newLog.message = ''
    ui.notify('实时日志已写入并广播至流式控制台', 'success')
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  } finally {
    ingestBusy.value = false
  }
}

watch(
  () => [logFilter.hostname, logFilter.level],
  () => void loadLogs(),
)

// Free-text filters debounce 300 ms so typing does not issue one request per key.
let logFilterTimer: ReturnType<typeof setTimeout> | undefined
watch(
  () => [logFilter.service, logFilter.keyword],
  () => {
    if (logFilterTimer) clearTimeout(logFilterTimer)
    logFilterTimer = setTimeout(() => {
      logFilterTimer = undefined
      void loadLogs()
    }, 300)
  },
)

/** 回车/“查询”立即生效：取消待触发的防抖定时器，只发一次请求。 */
function flushLogFilters(): void {
  if (logFilterTimer) {
    clearTimeout(logFilterTimer)
    logFilterTimer = undefined
  }
  void loadLogs()
}

// 资产加载完成后，测试日志主机默认指向第一台资产，避免下拉框首屏空白。
watch(
  () => cmdb.allAssets.length,
  () => {
    if (cmdb.allAssets.length > 0 && !newLog.hostname) {
      newLog.hostname = cmdb.allAssets[0].hostname
    }
  },
  { immediate: true },
)

onMounted(async () => {
  await cmdb.loadAllAssets()
  // loadAllAssets awaited: bail out before touching global state when unmounted mid-flight.
  if (disposed) return
  applyRouteSelection()
  await loadLogs()
  if (disposed) return
  void connectLogWs()
  document.addEventListener('visibilitychange', onVisibility)
})

onBeforeUnmount(() => {
  disposed = true
  if (logFilterTimer) clearTimeout(logFilterTimer)
  document.removeEventListener('visibilitychange', onVisibility)
  closeSocket()
})
</script>

<template>
  <section class="space-y-5 p-4 sm:p-6">
    <div class="surface-card rounded-card p-5">
      <div class="mb-3 flex flex-wrap items-center justify-between gap-3">
        <div class="flex flex-wrap items-center gap-3">
          <h3 class="text-sm font-semibold text-ink-strong">主机指标时序监控 (Prometheus / Psutil)</h3>
          <select
            v-model.number="selectedAssetId"
            class="cyber-input rounded-control px-3 py-1 text-xs"
            aria-label="选择指标主机"
            @change="onAssetSelect"
          >
            <option v-if="cmdb.allAssets.length === 0" :value="null" disabled>暂无资产，请先在 CMDB 纳管主机</option>
            <option v-for="asset in cmdb.allAssets" :key="asset.id" :value="asset.id">
              {{ asset.hostname }} ({{ asset.ip }})
            </option>
          </select>
          <span v-if="selectedAsset" :class="telemetrySourceBadgeClass(selectedAsset.auth_type)">
            {{ telemetrySourceLabel(selectedAsset.auth_type) }}
          </span>
          <select
            v-model.number="metricLimit"
            class="cyber-input rounded-control px-2 py-1 text-xs"
            aria-label="查询点数"
          >
            <option :value="30">最近 30 点</option>
            <option :value="60">最近 60 点</option>
            <option :value="120">最近 120 点</option>
            <option :value="200">最近 200 点</option>
          </select>
        </div>
        <div class="flex items-center gap-3">
          <span class="text-[10px] text-ink-subtle">时序时间轴: {{ timeZoneLabel() }}</span>
          <button type="button" class="text-xs text-ink-brand hover:underline" @click="metricsModalOpen = true">
            查看 Prometheus 原始指标 /metrics →
          </button>
        </div>
      </div>
      <div
        v-if="metricError"
        role="alert"
        class="mb-2 rounded-control border border-status-danger/40 bg-rose-500/10 px-3 py-2 text-xs text-status-danger"
      >
        {{ metricError }}
      </div>
      <ChartPanel
        :option="chartOption"
        height-class="h-64"
        :loading="metricLoading && metricRows.length === 0"
        :empty="metricRows.length === 0"
        empty-text="当前主机暂无指标快照"
      />
    </div>

    <div class="surface-card space-y-3 rounded-card p-5">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div class="flex items-center gap-2.5">
          <h3 class="text-sm font-semibold text-ink-strong">实时日志流式控制台 (WebSocket Stream)</h3>
          <span
            class="status-badge"
            :class="
              logWsRevoked ? 'status-badge-danger' : logWsConnected ? 'status-badge-success' : 'status-badge-neutral'
            "
          >
            {{ logWsRevoked ? WS_SESSION_REVOKED_MESSAGE : logWsConnected ? '实时推流中' : '重连中 / 未连接' }}
          </span>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <select
            v-model="logFilter.hostname"
            class="cyber-input rounded-control px-2.5 py-1 text-xs"
            aria-label="按主机筛选日志"
          >
            <option value="ALL">全部主机</option>
            <option v-for="host in logHostOptions" :key="host" :value="host">{{ host }}</option>
          </select>
          <select
            v-model="logFilter.level"
            class="cyber-input rounded-control px-2.5 py-1 text-xs"
            aria-label="按级别筛选日志"
          >
            <option value="ALL">全部级别</option>
            <option value="INFO">INFO</option>
            <option value="WARN">WARN</option>
            <option value="ERROR">ERROR</option>
            <option value="CRITICAL">CRITICAL</option>
          </select>
          <input
            v-model="logFilter.service"
            class="cyber-input w-32 rounded-control px-2.5 py-1 text-xs"
            placeholder="服务筛选..."
            aria-label="按服务筛选日志"
            @keyup.enter="flushLogFilters"
          />
          <input
            v-model="logFilter.keyword"
            class="cyber-input w-44 rounded-control px-2.5 py-1 text-xs"
            placeholder="关键字检索..."
            aria-label="日志关键字"
            @keyup.enter="flushLogFilters"
          />
          <button type="button" class="btn btn-primary btn-sm" @click="flushLogFilters">查询</button>
          <button type="button" class="btn btn-secondary btn-sm inline-flex items-center gap-1" @click="toggleLogPause">
            <component :is="logPaused ? Play : Pause" class="h-3 w-3" aria-hidden="true" />
            {{ logPaused ? `恢复滚动${pendingPausedCount ? ` (${pendingPausedCount} 条待查看)` : ''}` : '暂停滚动' }}
          </button>
        </div>
      </div>

      <div v-if="auth.isOperator" class="flex flex-wrap gap-2 pt-1">
        <select v-model="newLog.hostname" class="cyber-input rounded-control px-2 py-1 text-xs" aria-label="日志主机">
          <option v-if="cmdb.allAssets.length === 0" value="">control-plane-local (本机)</option>
          <option v-for="asset in cmdb.allAssets" :key="asset.id" :value="asset.hostname">{{ asset.hostname }}</option>
        </select>
        <select v-model="newLog.level" class="cyber-input rounded-control px-2 py-1 text-xs" aria-label="日志级别">
          <option value="INFO">INFO</option>
          <option value="WARN">WARN</option>
          <option value="ERROR">ERROR</option>
          <option value="CRITICAL">CRITICAL</option>
        </select>
        <input
          v-model="newLog.message"
          class="cyber-input min-w-[200px] flex-1 rounded-control px-3 py-1 text-xs"
          placeholder="输入测试日志内容并实时广播至流控制台..."
          aria-label="测试日志内容"
          @keyup.enter="ingestLog"
        />
        <button type="button" class="btn btn-primary btn-sm" :disabled="ingestBusy" @click="ingestLog">
          {{ ingestBusy ? '写入中...' : '写入日志' }}
        </button>
      </div>

      <div
        v-if="logError"
        role="alert"
        class="rounded-control border border-status-danger/40 bg-rose-500/10 px-3 py-2 text-xs text-status-danger"
      >
        {{ logError }}
      </div>

      <div
        class="h-80 space-y-1.5 overflow-y-auto rounded-card border border-line bg-surface-raised p-3 font-mono text-xs"
      >
        <div
          v-if="logPaused && pausedBuffer.length > 0"
          class="sticky top-0 -mx-1 mb-1 rounded-control border border-status-warning/40 bg-surface px-3 py-1 text-center text-[11px] text-status-warning shadow-card"
        >
          滚动已暂停，新增 {{ pausedBuffer.length }} 条日志暂存中（上限 {{ PAUSED_BUFFER_LIMIT }} 条）
        </div>
        <div v-if="logLoading && logs.length === 0" class="animate-pulse py-10 text-center text-ink-muted">
          正在加载日志流...
        </div>
        <div v-else-if="logs.length === 0" class="py-10 text-center text-ink-muted">暂无符合条件的实时日志</div>
        <div
          v-for="item in logs"
          :key="`${item.id}-${item.created_at}`"
          class="flex items-start gap-2 border-b border-line-subtle pb-1 leading-relaxed"
        >
          <span class="shrink-0 text-ink-subtle">{{ fmtTime(item.created_at) }}</span>
          <span class="shrink-0" :class="statusBadgeClass(item.level)">{{ statusLabel(item.level) }}</span>
          <span class="shrink-0 font-semibold text-ink-brand">[{{ item.hostname }}/{{ item.service }}]</span>
          <span class="break-all text-ink">{{ item.message }}</span>
        </div>
      </div>
      <div class="text-right text-[10px] text-ink-subtle">日志时间显示为本地时区: {{ timeZoneLabel() }}</div>
    </div>

    <MetricsViewerModal v-if="metricsModalOpen" @close="metricsModalOpen = false" />
  </section>
</template>
