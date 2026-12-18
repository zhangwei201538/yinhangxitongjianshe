<script setup lang="ts">
import { reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import PaginationBar from '@/components/PaginationBar.vue'
import ErrorBanner from '@/components/shared/ErrorBanner.vue'
import { api } from '@/api/client'
import { useListQuery } from '@/composables/useListQuery'
import { useLatestRequest } from '@/composables/usePolling'
import { useAppContextStore } from '@/stores/appContext'
import { useUiStore } from '@/stores/ui'
import { statusLabel } from '@/utils/display'
import { fmtTime, localTimeColumnLabel } from '@/utils/time'
import type { AuditLog, AuditStats, Paged } from '@/api/types'

const route = useRoute()
const appContext = useAppContextStore()
const ui = useUiStore()

const filters = reactive({
  username: 'ALL',
  module: 'ALL',
  status: 'ALL',
  appId: typeof route.query.app_id === 'string' && route.query.app_id.trim() ? route.query.app_id.trim() : 'ALL',
  keyword: '',
})
// start_time / end_time 为 datetime-local 输入的本地值；后端接受 ISO 字符串。
const timeRange = reactive({ start: '', end: '' })
const logs = ref<AuditLog[]>([])
const total = ref(0)
const loading = ref(false)
const error = ref('')
const stats = ref<AuditStats>({ total: 0, failed: 0, by_module: {}, by_user: {} })
const exporting = ref(false)
const latest = useLatestRequest()

const timeLabel = localTimeColumnLabel()

const {
  page,
  pageSize,
  keywordDebounced,
  syncKeywordNow,
  flushKeywordAndLoad,
  toggleSort,
  sortIndicator,
  buildBaseParams,
} = useListQuery({
  initialSortBy: 'created_at',
  initialSortOrder: 'desc',
  defaultNewSortOrder: 'desc',
  keyword: () => filters.keyword,
  onLoad: loadLogs,
  watchSources: () => [filters.username, filters.module, filters.status, filters.appId, timeRange.start, timeRange.end],
})

/** datetime-local 值转 ISO 8601（本地时区）；空值返回 null。 */
function toIso(value: string): string | null {
  if (!value) return null
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? null : date.toISOString()
}

function buildFilterParams(includePaging: boolean): URLSearchParams {
  const params = buildBaseParams(includePaging)
  if (filters.username !== 'ALL') params.set('username', filters.username)
  if (filters.module !== 'ALL') params.set('module', filters.module)
  if (filters.status !== 'ALL') params.set('status', filters.status)
  if (filters.appId !== 'ALL') params.set('app_id', filters.appId)
  if (keywordDebounced.value.trim()) params.set('keyword', keywordDebounced.value.trim())
  const startIso = toIso(timeRange.start)
  if (startIso) params.set('start_time', startIso)
  const endIso = toIso(timeRange.end)
  if (endIso) params.set('end_time', endIso)
  return params
}

async function loadStats(): Promise<void> {
  try {
    stats.value = await api.get<AuditStats>('/audit/stats')
  } catch {
    // Stats failure must not block the log table.
  }
}

async function loadLogs(): Promise<void> {
  const token = latest.begin()
  loading.value = true
  error.value = ''
  try {
    const response = await api.get<Paged<AuditLog> | AuditLog[]>(`/audit/logs?${buildFilterParams(true).toString()}`)
    if (!latest.isCurrent(token)) return
    const data: Paged<AuditLog> = Array.isArray(response)
      ? { items: response, page: 1, page_size: response.length || pageSize.value, total: response.length }
      : response
    logs.value = data.items
    total.value = data.total
  } catch (err) {
    if (latest.isCurrent(token)) error.value = (err as Error).message
  } finally {
    if (latest.isCurrent(token)) loading.value = false
  }
}

async function loadAll(): Promise<void> {
  await Promise.all([loadLogs(), loadStats()])
}

watch(
  () => route.query.app_id,
  (nextAppId) => {
    const normalized = typeof nextAppId === 'string' && nextAppId.trim() ? nextAppId.trim() : 'ALL'
    if (filters.appId !== normalized) {
      filters.appId = normalized
    }
  },
)

async function exportCsv(): Promise<void> {
  if (exporting.value) return
  exporting.value = true
  try {
    // Export the latest typed keyword even when its debounce has not fired yet.
    syncKeywordNow()
    const query = buildFilterParams(false).toString()
    await api.download(query ? `/audit/export?${query}` : '/audit/export', 'aether_ops_audit_logs.csv')
    ui.notify('审计日志 CSV 已开始下载（文件时间列为 UTC）', 'success')
  } catch (err) {
    ui.notify((err as Error).message, 'error')
  } finally {
    exporting.value = false
  }
}

void loadAll()
</script>

<template>
  <section class="space-y-5 p-4 sm:p-6">
    <div class="grid grid-cols-2 gap-4 md:grid-cols-4">
      <div class="surface-card rounded-card p-4">
        <div class="text-xs text-ink-muted">安全审计总记录</div>
        <div class="tabular-mono mt-1 text-2xl font-bold text-ink-brand">{{ stats.total }}</div>
      </div>
      <div class="surface-card rounded-card p-4">
        <div class="text-xs text-ink-muted">异常 / 失败行为</div>
        <div class="tabular-mono mt-1 text-2xl font-bold text-status-danger">{{ stats.failed }}</div>
      </div>
      <div class="surface-card rounded-card p-4">
        <div class="text-xs text-ink-muted">SSH 终端指令审计</div>
        <div class="tabular-mono mt-1 text-2xl font-bold text-status-success">{{ stats.by_module?.SSH || 0 }}</div>
      </div>
      <div class="surface-card rounded-card p-4">
        <div class="text-xs text-ink-muted">批量运维审计</div>
        <div class="tabular-mono mt-1 text-2xl font-bold text-ink-brand">{{ stats.by_module?.BATCH || 0 }}</div>
      </div>
    </div>

    <div class="surface-card flex flex-wrap items-center justify-between gap-3 rounded-card p-4">
      <div class="flex flex-wrap items-center gap-2.5">
        <select
          v-model="filters.username"
          class="cyber-input rounded-control px-3 py-1.5 text-xs"
          aria-label="按操作人筛选"
        >
          <option value="ALL">全部操作人</option>
          <option v-for="(_count, username) in stats.by_user" :key="username" :value="username">{{ username }}</option>
        </select>
        <select
          v-model="filters.module"
          class="cyber-input rounded-control px-3 py-1.5 text-xs"
          aria-label="按模块筛选"
        >
          <option value="ALL">全部模块</option>
          <option value="AUTH">AUTH 登录认证</option>
          <option value="CMDB">CMDB 资产变更</option>
          <option value="ALERT">ALERT 告警处置</option>
          <option value="BATCH">BATCH 批量运维</option>
          <option value="SSH">SSH 终端指令</option>
          <option value="RELEASE">RELEASE 发布审核</option>
          <option value="APP">APP 应用档案</option>
          <option value="PERMISSION">PERMISSION 应用授权</option>
          <option value="VARIABLE">VARIABLE 变量管控</option>
          <option value="REGISTRY">REGISTRY 镜像与发布包</option>
          <option value="PIPELINE">PIPELINE 编排流水线</option>
          <option value="COLLABORATION">COLLABORATION 协同事件</option>
          <option value="WIKI">WIKI 知识库</option>
          <option value="PACKAGES">PACKAGES 软件制品库</option>
          <option value="RELEASE_BUNDLE">RELEASE_BUNDLE 冻结发布包</option>
          <option value="SYSTEM">SYSTEM 系统</option>
        </select>
        <select
          v-model="filters.status"
          class="cyber-input rounded-control px-3 py-1.5 text-xs"
          aria-label="按结果筛选"
        >
          <option value="ALL">全部结果</option>
          <option value="success">成功</option>
          <option value="failed">失败</option>
        </select>
        <select
          v-model="filters.appId"
          data-testid="audit-app-filter"
          class="cyber-input rounded-control px-3 py-1.5 text-xs"
          aria-label="按应用筛选"
        >
          <option value="ALL">全部应用</option>
          <option v-for="app in appContext.authorizedApps" :key="app.id" :value="String(app.id)">
            {{ app.name }} ({{ app.code }})
          </option>
        </select>
        <input
          v-model="timeRange.start"
          type="datetime-local"
          class="cyber-input rounded-control px-2.5 py-1.5 text-xs"
          aria-label="开始时间"
          title="起始时间（含）"
        />
        <span class="text-xs text-ink-muted">至</span>
        <input
          v-model="timeRange.end"
          type="datetime-local"
          class="cyber-input rounded-control px-2.5 py-1.5 text-xs"
          aria-label="结束时间"
          title="结束时间（含）"
        />
        <input
          v-model="filters.keyword"
          class="cyber-input w-full rounded-control sm:w-60 px-3 py-1.5 text-xs"
          placeholder="按操作人 / 目标 / 指令关键字检索..."
          aria-label="审计关键字"
          @keyup.enter="flushKeywordAndLoad"
        />
        <button type="button" class="btn btn-primary btn-sm" @click="flushKeywordAndLoad">检索</button>
      </div>
      <button
        type="button"
        class="btn btn-secondary btn-sm disabled:opacity-50"
        :disabled="exporting"
        @click="exportCsv"
      >
        {{ exporting ? '导出中...' : '导出当前筛选 CSV（不受分页限制）' }}
      </button>
    </div>

    <ErrorBanner :message="error" />

    <div class="table-shell">
      <div class="overflow-x-auto">
        <table class="w-full text-left text-xs">
          <thead class="border-b border-line bg-surface-raised text-ink-muted">
            <tr>
              <th scope="col" class="px-4 py-3">
                <button type="button" class="hover:text-ink-brand" @click="toggleSort('created_at')">
                  {{ timeLabel }} {{ sortIndicator('created_at') }}
                </button>
              </th>
              <th scope="col" class="px-4 py-3">
                <button type="button" class="hover:text-ink-brand" @click="toggleSort('username')">
                  操作人 / 来源 IP {{ sortIndicator('username') }}
                </button>
              </th>
              <th scope="col" class="px-4 py-3">
                <button type="button" class="hover:text-ink-brand" @click="toggleSort('module')">
                  模块 / 动作 {{ sortIndicator('module') }}
                </button>
              </th>
              <th scope="col" class="px-4 py-3">目标对象</th>
              <th scope="col" class="px-4 py-3">审计详情</th>
              <th scope="col" class="px-4 py-3">
                <button type="button" class="hover:text-ink-brand" @click="toggleSort('status')">
                  状态 {{ sortIndicator('status') }}
                </button>
              </th>
            </tr>
          </thead>
          <tbody class="divide-y divide-line-subtle">
            <template v-if="loading && logs.length === 0">
              <tr v-for="index in 5" :key="`skeleton-${index}`" class="animate-pulse">
                <td colspan="6" class="px-4 py-6"><div class="h-4 w-full rounded bg-surface-sunken"></div></td>
              </tr>
            </template>
            <tr v-else-if="logs.length === 0">
              <td colspan="6" class="px-4 py-10 text-center text-ink-muted">暂无符合条件的审计日志</td>
            </tr>
            <tr v-for="log in logs" :key="log.id" class="hover:bg-surface-hover">
              <td class="whitespace-nowrap px-4 py-2.5 font-mono text-ink-subtle">{{ fmtTime(log.created_at) }}</td>
              <td class="px-4 py-2.5">
                <span class="font-medium text-ink-strong">{{ log.username }}</span>
                <div class="font-mono text-[10px] text-ink-muted">{{ log.client_ip }}</div>
              </td>
              <td class="whitespace-nowrap px-4 py-2.5">
                <span class="status-badge status-badge-info mr-1">{{ log.module }}</span>
                <span class="font-mono text-ink">{{ log.action }}</span>
              </td>
              <td class="px-4 py-2.5 text-ink">{{ log.target }}</td>
              <td class="max-w-md break-all px-4 py-2.5 text-ink-muted">{{ log.detail }}</td>
              <td class="whitespace-nowrap px-4 py-2.5">
                <span
                  class="status-badge"
                  :class="log.status === 'success' ? 'status-badge-success' : 'status-badge-danger'"
                >
                  {{ statusLabel(log.status) }}
                </span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <PaginationBar v-model:page="page" v-model:page-size="pageSize" :total="total" />
    </div>
  </section>
</template>
