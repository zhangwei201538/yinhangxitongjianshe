<script setup lang="ts">
import { onBeforeUnmount, reactive, ref, watch } from 'vue'
import PaginationBar from '@/components/PaginationBar.vue'
import { api } from '@/api/client'
import { useLatestRequest } from '@/composables/usePolling'
import { useUiStore } from '@/stores/ui'
import { statusLabel } from '@/utils/display'
import { fmtTime, localTimeColumnLabel } from '@/utils/time'
import type { AuditLog, AuditStats, Paged } from '@/api/types'

const ui = useUiStore()

const filters = reactive({ username: 'ALL', module: 'ALL', status: 'ALL', keyword: '' })
// start_time / end_time 为 datetime-local 输入的本地值；后端接受 ISO 字符串。
const timeRange = reactive({ start: '', end: '' })
const keywordDebounced = ref('')
const logs = ref<AuditLog[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(20)
const sortBy = ref('created_at')
const sortOrder = ref<'asc' | 'desc'>('desc')
const loading = ref(false)
const error = ref('')
const stats = ref<AuditStats>({ total: 0, failed: 0, by_module: {}, by_user: {} })
const exporting = ref(false)
const latest = useLatestRequest()

const timeLabel = localTimeColumnLabel()

/** datetime-local 值转 ISO 8601（本地时区）；空值返回 null。 */
function toIso(value: string): string | null {
  if (!value) return null
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? null : date.toISOString()
}

function buildFilterParams(includePaging: boolean): URLSearchParams {
  const params = new URLSearchParams()
  if (includePaging) {
    params.set('page', String(page.value))
    params.set('page_size', String(pageSize.value))
    params.set('sort_by', sortBy.value)
    params.set('sort_order', sortOrder.value)
  }
  if (filters.username !== 'ALL') params.set('username', filters.username)
  if (filters.module !== 'ALL') params.set('module', filters.module)
  if (filters.status !== 'ALL') params.set('status', filters.status)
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
    const response = await api.get<Paged<AuditLog> | AuditLog[]>(
      `/audit/logs?${buildFilterParams(true).toString()}`,
    )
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

function resetAndLoad(): void {
  // The page watcher owns the reload when the page changes; avoids duplicate requests.
  if (page.value !== 1) {
    page.value = 1
    return
  }
  void loadLogs()
}

// Set when a manual keyword flush already updates keywordDebounced: the filter
// watcher must not issue a second request for the same action.
let keywordWatcherSuppressed = false

/** 取消防抖并把输入框里的最新关键字同步到生效值（不再额外触发查询）。 */
function syncKeywordNow(): void {
  if (keywordTimer) {
    clearTimeout(keywordTimer)
    keywordTimer = undefined
  }
  if (keywordDebounced.value !== filters.keyword) {
    keywordWatcherSuppressed = true
    keywordDebounced.value = filters.keyword
  }
}

/** 回车/“检索”立即应用关键字：同步值、回第 1 页并立即查询。 */
function flushKeywordAndLoad(): void {
  syncKeywordNow()
  resetAndLoad()
}

watch(
  () => [filters.username, filters.module, filters.status, keywordDebounced.value, timeRange.start, timeRange.end],
  () => {
    if (keywordWatcherSuppressed) {
      keywordWatcherSuppressed = false
      return
    }
    resetAndLoad()
  },
)
// pageSize 变化必须回到第 1 页；分开 watcher 防止旧页码请求 + 重置后请求的重复。
watch(pageSize, () => {
  if (page.value !== 1) page.value = 1
  else void loadLogs()
})
watch(page, () => void loadLogs())

// 300ms 输入防抖：关键字逐字输入不会触发逐字请求。
let keywordTimer: ReturnType<typeof setTimeout> | undefined
watch(
  () => filters.keyword,
  () => {
    if (keywordTimer) clearTimeout(keywordTimer)
    keywordTimer = setTimeout(() => {
      keywordTimer = undefined
      keywordDebounced.value = filters.keyword
    }, 300)
  },
)
onBeforeUnmount(() => {
  if (keywordTimer) clearTimeout(keywordTimer)
})

function toggleSort(field: string): void {
  if (sortBy.value === field) sortOrder.value = sortOrder.value === 'asc' ? 'desc' : 'asc'
  else {
    sortBy.value = field
    sortOrder.value = 'desc'
  }
  // Sorting must start from page 1 so the new order is visible from the top.
  if (page.value !== 1) {
    page.value = 1
    return
  }
  void loadLogs()
}

function sortIndicator(field: string): string {
  if (sortBy.value !== field) return ''
  return sortOrder.value === 'asc' ? '▲' : '▼'
}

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
      <div class="glass-card rounded-xl p-4">
        <div class="text-xs text-slate-400">安全审计总记录</div>
        <div class="mt-1 text-2xl font-bold text-brand-300">{{ stats.total }}</div>
      </div>
      <div class="glass-card rounded-xl p-4">
        <div class="text-xs text-slate-400">异常 / 失败行为</div>
        <div class="mt-1 text-2xl font-bold text-rose-400">{{ stats.failed }}</div>
      </div>
      <div class="glass-card rounded-xl p-4">
        <div class="text-xs text-slate-400">SSH 终端指令审计</div>
        <div class="mt-1 text-2xl font-bold text-emerald-300">{{ stats.by_module?.SSH || 0 }}</div>
      </div>
      <div class="glass-card rounded-xl p-4">
        <div class="text-xs text-slate-400">批量运维审计</div>
        <div class="mt-1 text-2xl font-bold text-brand-300">{{ stats.by_module?.BATCH || 0 }}</div>
      </div>
    </div>

    <div class="glass-card flex flex-wrap items-center justify-between gap-3 rounded-xl p-4">
      <div class="flex flex-wrap items-center gap-2.5">
        <select v-model="filters.username" class="cyber-input rounded-lg px-3 py-1.5 text-xs" aria-label="按操作人筛选">
          <option value="ALL">全部操作人</option>
          <option v-for="(count, username) in stats.by_user" :key="username" :value="username">{{ username }}</option>
        </select>
        <select v-model="filters.module" class="cyber-input rounded-lg px-3 py-1.5 text-xs" aria-label="按模块筛选">
          <option value="ALL">全部模块</option>
          <option value="AUTH">AUTH 登录认证</option>
          <option value="CMDB">CMDB 资产变更</option>
          <option value="ALERT">ALERT 告警处置</option>
          <option value="BATCH">BATCH 批量运维</option>
          <option value="SSH">SSH 终端指令</option>
          <option value="RELEASE">RELEASE 发布审核</option>
          <option value="SYSTEM">SYSTEM 系统</option>
        </select>
        <select v-model="filters.status" class="cyber-input rounded-lg px-3 py-1.5 text-xs" aria-label="按结果筛选">
          <option value="ALL">全部结果</option>
          <option value="success">成功</option>
          <option value="failed">失败</option>
        </select>
        <input
          v-model="timeRange.start"
          type="datetime-local"
          class="cyber-input rounded-lg px-2.5 py-1.5 text-xs"
          aria-label="开始时间"
          title="起始时间（含）"
        />
        <span class="text-xs text-slate-400">至</span>
        <input
          v-model="timeRange.end"
          type="datetime-local"
          class="cyber-input rounded-lg px-2.5 py-1.5 text-xs"
          aria-label="结束时间"
          title="结束时间（含）"
        />
        <input
          v-model="filters.keyword"
          class="cyber-input w-full rounded-lg sm:w-60 px-3 py-1.5 text-xs"
          placeholder="按操作人 / 目标 / 指令关键字检索..."
          aria-label="审计关键字"
          @keyup.enter="flushKeywordAndLoad"
        />
        <button type="button" class="cyber-btn rounded-lg px-3 py-1.5 text-xs" @click="flushKeywordAndLoad">检索</button>
      </div>
      <button
        type="button"
        class="rounded-lg border border-brand-400/40 bg-brand-500/20 px-3.5 py-1.5 text-xs text-brand-200 hover:bg-brand-500/30 disabled:opacity-50"
        :disabled="exporting"
        @click="exportCsv"
      >
        {{ exporting ? '导出中...' : '导出当前筛选 CSV（不受分页限制）' }}
      </button>
    </div>

    <div v-if="error" role="alert" class="rounded border border-rose-500/40 bg-rose-500/10 px-4 py-2 text-xs text-rose-200">
      {{ error }}
    </div>

    <div class="glass-card overflow-x-auto rounded-xl">
      <table class="w-full text-left text-xs">
        <thead class="border-b border-brand-500/20 bg-slate-900/50 text-slate-400">
          <tr>
            <th scope="col" class="px-4 py-3">
              <button type="button" class="hover:text-brand-300" @click="toggleSort('created_at')">
                {{ timeLabel }} {{ sortIndicator('created_at') }}
              </button>
            </th>
            <th scope="col" class="px-4 py-3">
              <button type="button" class="hover:text-brand-300" @click="toggleSort('username')">
                操作人 / 来源 IP {{ sortIndicator('username') }}
              </button>
            </th>
            <th scope="col" class="px-4 py-3">
              <button type="button" class="hover:text-brand-300" @click="toggleSort('module')">
                模块 / 动作 {{ sortIndicator('module') }}
              </button>
            </th>
            <th scope="col" class="px-4 py-3">目标对象</th>
            <th scope="col" class="px-4 py-3">审计详情</th>
            <th scope="col" class="px-4 py-3">
              <button type="button" class="hover:text-brand-300" @click="toggleSort('status')">
                状态 {{ sortIndicator('status') }}
              </button>
            </th>
          </tr>
        </thead>
        <tbody class="divide-y divide-slate-800/70">
          <template v-if="loading && logs.length === 0">
            <tr v-for="index in 5" :key="`skeleton-${index}`" class="animate-pulse">
              <td colspan="6" class="px-4 py-6"><div class="h-4 w-full rounded bg-slate-800"></div></td>
            </tr>
          </template>
          <tr v-else-if="logs.length === 0">
            <td colspan="6" class="px-4 py-10 text-center text-slate-400">暂无符合条件的审计日志</td>
          </tr>
          <tr v-for="log in logs" :key="log.id" class="hover:bg-brand-500/5">
            <td class="whitespace-nowrap px-4 py-2.5 font-mono text-slate-400">{{ fmtTime(log.created_at) }}</td>
            <td class="px-4 py-2.5">
              <span class="font-medium text-brand-200">{{ log.username }}</span>
              <div class="font-mono text-[10px] text-slate-400">{{ log.client_ip }}</div>
            </td>
            <td class="whitespace-nowrap px-4 py-2.5">
              <span class="mr-1 rounded bg-brand-500/20 px-1.5 py-0.5 text-[10px] text-brand-300">{{ log.module }}</span>
              <span class="font-mono text-slate-200">{{ log.action }}</span>
            </td>
            <td class="px-4 py-2.5 text-slate-200">{{ log.target }}</td>
            <td class="max-w-md break-all px-4 py-2.5 text-slate-300">{{ log.detail }}</td>
            <td class="px-4 py-2.5">
              <span
                class="rounded-full px-2 py-0.5 text-[10px]"
                :class="
                  log.status === 'success'
                    ? 'border border-emerald-400/40 bg-emerald-500/15 text-emerald-300'
                    : 'border border-rose-400/50 bg-rose-500/20 text-rose-300'
                "
              >
                {{ statusLabel(log.status) }}
              </span>
            </td>
          </tr>
        </tbody>
      </table>
      <PaginationBar v-model:page="page" v-model:page-size="pageSize" :total="total" />
    </div>
  </section>
</template>
