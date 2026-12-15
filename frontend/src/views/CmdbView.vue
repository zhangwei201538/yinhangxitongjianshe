<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import AssetModal from '@/components/modals/AssetModal.vue'
import BaseModal from '@/components/BaseModal.vue'
import PaginationBar from '@/components/PaginationBar.vue'
import { createApp, listAppServers, type BankEnv } from '@/api/bankPlatform'
import { api } from '@/api/client'
import { useLatestRequest } from '@/composables/usePolling'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import { useCmdbStore } from '@/stores/cmdb'
import { useUiStore } from '@/stores/ui'
import { barColor, canExecOn, statusBadgeClass, statusLabel } from '@/utils/display'
import type { Asset, Paged, ProbeResult } from '@/api/types'

const router = useRouter()
const auth = useAuthStore()
const cmdb = useCmdbStore()
const ui = useUiStore()
const appContext = useAppContextStore()

const filters = reactive({ group: 'ALL', tag: 'ALL', status: 'ALL', keyword: '' })
const keywordDebounced = ref('')
const assets = ref<Asset[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(20)
const sortBy = ref('id')
const sortOrder = ref<'asc' | 'desc'>('asc')
const loading = ref(false)
const loadError = ref('')
const probingAll = ref(false)
const busyIds = ref(new Set<number>())
const deletingIds = ref(new Set<number>())

const modalOpen = ref(false)
const editingAsset = ref<Asset | null>(null)

// Bound servers of currently selected app & App onboarding wizard
const onlyBoundServers = ref(false)
const boundServerIds = ref<Set<number>>(new Set())
const createAppModalOpen = ref(false)
const creatingApp = ref(false)
const createAppError = ref('')
const appForm = reactive({
  code: '',
  name: '',
  department: '',
  tier: 'tier1',
  description: '',
  dev_registry: '',
  preprod_registry: '',
  prod_registry: '',
})
const selectedServerBindings = reactive<Record<number, { selected: boolean; env: BankEnv; role_label: string }>>({})

const candidateServers = computed<Asset[]>(() =>
  cmdb.allAssets.length > 0 ? cmdb.allAssets : assets.value,
)

const displayedAssets = computed<Asset[]>(() => {
  if (!onlyBoundServers.value || appContext.selectedAppId === null) return assets.value
  return assets.value.filter((a) => boundServerIds.value.has(a.id))
})

async function loadSelectedAppBindings(): Promise<void> {
  if (appContext.selectedAppId === null) {
    boundServerIds.value = new Set()
    onlyBoundServers.value = false
    return
  }
  try {
    const list = await listAppServers(appContext.selectedAppId)
    boundServerIds.value = new Set(list.map((item) => item.server_id))
  } catch {
    boundServerIds.value = new Set()
  }
}

watch(
  () => appContext.selectedAppId,
  () => {
    void loadSelectedAppBindings()
  },
  { immediate: true },
)

function openCreateAppModal(): void {
  createAppError.value = ''
  appForm.code = ''
  appForm.name = ''
  appForm.department = ''
  appForm.tier = 'tier1'
  appForm.description = ''
  appForm.dev_registry = ''
  appForm.preprod_registry = ''
  appForm.prod_registry = ''
  for (const key of Object.keys(selectedServerBindings)) {
    delete selectedServerBindings[Number(key)]
  }
  void cmdb.loadAllAssets()
  createAppModalOpen.value = true
}

function toggleServerBinding(serverId: number, checked: boolean): void {
  if (!selectedServerBindings[serverId]) {
    selectedServerBindings[serverId] = { selected: checked, env: 'prod', role_label: '' }
  } else {
    selectedServerBindings[serverId].selected = checked
  }
}

async function submitCreateApp(): Promise<void> {
  if (creatingApp.value) return
  createAppError.value = ''
  if (!appForm.code.trim() || appForm.code.trim().length < 2) {
    createAppError.value = '应用编码至少需要 2 个字符'
    return
  }
  if (!appForm.name.trim()) {
    createAppError.value = '请输入应用名称'
    return
  }

  const serversPayload = Object.entries(selectedServerBindings)
    .filter(([, cfg]) => cfg.selected)
    .map(([srvId, cfg]) => ({
      server_id: Number(srvId),
      env: cfg.env,
      role_label: cfg.role_label.trim(),
    }))

  creatingApp.value = true
  try {
    const created = await createApp({
      code: appForm.code.trim(),
      name: appForm.name.trim(),
      department: appForm.department.trim(),
      tier: appForm.tier,
      description: appForm.description.trim(),
      dev_registry: appForm.dev_registry.trim(),
      preprod_registry: appForm.preprod_registry.trim(),
      prod_registry: appForm.prod_registry.trim(),
      servers: serversPayload,
    })
    await appContext.refreshApps()
    if (appContext.authorizedApps.some((a) => a.id === created.id)) {
      appContext.selectApp(created.id)
    }
    await loadSelectedAppBindings()
    createAppModalOpen.value = false
    ui.notify(`应用「${created.name}」纳管成功，已同步左侧应用菜单`, 'success')
  } catch (err) {
    createAppError.value = (err as Error).message || '新增应用失败'
  } finally {
    creatingApp.value = false
  }
}

const latest = useLatestRequest()

/** 未填写（空字符串 / 0）的硬件信息显示为 “—”，避免出现 “0C/0G”。 */
function hardwareLabel(asset: Asset): string {
  const cores = asset.cpu_cores > 0 ? `${asset.cpu_cores}C` : '—'
  const memory = asset.memory_gb > 0 ? `${asset.memory_gb}G` : '—'
  return `${cores} / ${memory}`
}

function canEdit(asset: Asset): boolean {
  return canExecOn(asset, auth.isOperator, auth.isAdmin)
}

async function load(): Promise<void> {
  const token = latest.begin()
  loading.value = true
  loadError.value = ''
  try {
    const params = new URLSearchParams({
      page: String(page.value),
      page_size: String(pageSize.value),
      sort_by: sortBy.value,
      sort_order: sortOrder.value,
    })
    if (filters.group !== 'ALL') params.set('group', filters.group)
    if (filters.tag !== 'ALL') params.set('tag', filters.tag)
    if (filters.status !== 'ALL') params.set('status', filters.status)
    if (keywordDebounced.value.trim()) params.set('keyword', keywordDebounced.value.trim())
    const response = await api.get<Paged<Asset> | Asset[]>(`/cmdb/assets?${params.toString()}`)
    if (!latest.isCurrent(token)) return
    // The backend returns a paged envelope when page/page_size are supplied. Be tolerant of
    // the legacy list response so the SPA keeps working during rolling upgrades.
    const data: Paged<Asset> = Array.isArray(response)
      ? { items: response, page: 1, page_size: response.length || pageSize.value, total: response.length }
      : response
    assets.value = data.items
    total.value = data.total
  } catch (error) {
    if (latest.isCurrent(token)) loadError.value = (error as Error).message
  } finally {
    if (latest.isCurrent(token)) loading.value = false
  }
}

function resetAndLoad(): void {
  // The page watcher owns the reload when the page changes; avoids duplicate requests.
  if (page.value !== 1) {
    page.value = 1
    return
  }
  void load()
}

// Set when a manual keyword flush already updates keywordDebounced: the filter
// watcher must not issue a second request for the same action.
let keywordWatcherSuppressed = false

/** 回车/“检索”立即应用关键字：取消防抖、同步值、回第 1 页并立即查询。 */
function flushKeywordAndLoad(): void {
  if (keywordTimer) {
    clearTimeout(keywordTimer)
    keywordTimer = undefined
  }
  if (keywordDebounced.value !== filters.keyword) {
    keywordWatcherSuppressed = true
    keywordDebounced.value = filters.keyword
  }
  resetAndLoad()
}

watch(
  () => [filters.group, filters.tag, filters.status, keywordDebounced.value],
  () => {
    if (keywordWatcherSuppressed) {
      keywordWatcherSuppressed = false
      return
    }
    resetAndLoad()
  },
)
// pageSize 变化必须回到第 1 页；把两个 watcher 分开，避免旧的 [page,pageSize]
// 联合 watcher 先用旧页码发一次请求、再被重置到第 1 页触发第二次请求。
watch(pageSize, () => {
  if (page.value !== 1) page.value = 1
  else void load()
})
watch(page, () => void load())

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

// pageSize 变化必须回到第 1 页，避免停留在超出范围的页码。
// （该 watcher 已与 page watcher 合并到上方，避免重复请求。）

function toggleSort(field: string): void {
  if (sortBy.value === field) sortOrder.value = sortOrder.value === 'asc' ? 'desc' : 'asc'
  else {
    sortBy.value = field
    sortOrder.value = 'asc'
  }
  // Sorting must start from page 1 so the new order is visible from the top.
  if (page.value !== 1) {
    page.value = 1
    return
  }
  void load()
}

function sortIndicator(field: string): string {
  if (sortBy.value !== field) return ''
  return sortOrder.value === 'asc' ? '▲' : '▼'
}

async function refreshAll(): Promise<void> {
  await Promise.allSettled([load(), cmdb.loadMeta(true), cmdb.loadAllAssets(true)])
}

function openCreate(): void {
  editingAsset.value = null
  modalOpen.value = true
}

function openEdit(asset: Asset): void {
  editingAsset.value = asset
  modalOpen.value = true
}

async function onSaved(): Promise<void> {
  modalOpen.value = false
  ui.notify(editingAsset.value ? '服务器资产更新成功' : '新服务器节点纳管成功', 'success')
  await refreshAll()
}

async function probeAsset(asset: Asset): Promise<void> {
  if (busyIds.value.has(asset.id)) return
  busyIds.value.add(asset.id)
  try {
    // 后端 probe 响应的 error 字段为可选（兼容滚动升级中的旧后端）。
    const result = await api.post<ProbeResult>(`/cmdb/assets/${asset.id}/probe`, {})
    if (result.status === 'unknown' || result.status === 'offline') {
      const detail = result.error ? ` · ${result.error}` : ''
      ui.notify(`${asset.hostname} 探测异常: ${statusLabel(result.status)}${detail}`, result.status === 'offline' ? 'error' : 'warning')
    } else {
      ui.notify(`${asset.hostname} 探测完成: ${statusLabel(result.status)} (CPU ${result.cpu_usage}%)`, 'success')
    }
    await refreshAll()
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  } finally {
    busyIds.value.delete(asset.id)
  }
}

async function probeAll(): Promise<void> {
  if (probingAll.value) return
  probingAll.value = true
  try {
    const result = await api.post<{ probed: number }>('/cmdb/probe-all', {})
    ui.notify(`全集群 ${result.probed} 台节点健康状态探测完成`, 'success')
    await refreshAll()
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  } finally {
    probingAll.value = false
  }
}

async function confirmDelete(asset: Asset): Promise<void> {
  // 防止确认后响应未返回期间重复点击再次发起删除请求。
  if (deletingIds.value.has(asset.id)) return
  const ok = await ui.confirmDialog({
    title: '移除 CMDB 服务器资产',
    message: `确认从 CMDB 永久移除节点「${asset.hostname}」(${asset.ip})？关联的监控历史快照将同步清理。`,
    confirmText: '确认移除',
    danger: true,
  })
  if (!ok) return
  deletingIds.value.add(asset.id)
  try {
    await api.del(`/cmdb/assets/${asset.id}`)
    ui.notify(`已移除节点 ${asset.hostname}`, 'success')
    await refreshAll()
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  } finally {
    deletingIds.value.delete(asset.id)
  }
}

function jumpToSsh(asset: Asset): void {
  void router.push({ path: '/ssh', query: { asset_id: String(asset.id) } })
}

function jumpToObservability(asset: Asset): void {
  void router.push({ path: '/observability', query: { asset_id: String(asset.id) } })
}

void Promise.all([cmdb.loadMeta(), load()])
</script>

<template>
  <section class="space-y-5 p-4 sm:p-6">
    <div class="glass-card flex flex-wrap items-center justify-between gap-3 rounded-xl p-4">
      <div class="flex flex-wrap items-center gap-2.5">
        <select v-model="filters.group" class="cyber-input rounded-lg px-3 py-1.5 text-xs" aria-label="按分组筛选">
          <option value="ALL">全部分组</option>
          <option v-for="group in cmdb.meta.groups" :key="group" :value="group">{{ group }}</option>
        </select>
        <select v-model="filters.tag" class="cyber-input rounded-lg px-3 py-1.5 text-xs" aria-label="按标签筛选">
          <option value="ALL">全部标签</option>
          <option v-for="tag in cmdb.meta.tags" :key="tag" :value="tag">#{{ tag }}</option>
        </select>
        <select v-model="filters.status" class="cyber-input rounded-lg px-3 py-1.5 text-xs" aria-label="按状态筛选">
          <option value="ALL">全部状态</option>
          <option value="online">在线 (Online)</option>
          <option value="warning">预警 (Warning)</option>
          <option value="critical">严重 (Critical)</option>
          <option value="offline">离线 (Offline)</option>
          <option value="unknown">未知（采集失败）</option>
        </select>
        <input
          v-model="filters.keyword"
          class="cyber-input w-full rounded-lg sm:w-52 px-3 py-1.5 text-xs"
          placeholder="搜索主机名 / IP / 标签..."
          aria-label="关键字搜索"
          @keyup.enter="flushKeywordAndLoad"
        />
        <button type="button" class="cyber-btn rounded-lg px-3 py-1.5 text-xs" @click="flushKeywordAndLoad">检索</button>
      </div>
      <div v-if="auth.isOperator" class="flex flex-wrap items-center gap-2.5">
        <button
          type="button"
          class="rounded-lg border border-emerald-400/40 bg-emerald-500/15 px-3.5 py-1.5 text-xs text-emerald-200 hover:bg-emerald-500/25 disabled:opacity-50"
          :disabled="probingAll"
          @click="probeAll"
        >
          {{ probingAll ? '探测中...' : '全集群健康探测' }}
        </button>
        <button
          type="button"
          data-testid="cmdb-add-app-btn"
          class="btn btn-secondary btn-sm border-brand-600/40 text-brand-700 dark:text-brand-200"
          @click="openCreateAppModal"
        >
          + 新增应用
        </button>
        <button type="button" class="cyber-btn rounded-lg px-3.5 py-1.5 text-xs font-medium" @click="openCreate">
          + 纳管新服务器
        </button>
      </div>
    </div>

    <!-- 已纳管应用切换条 -->
    <div
      v-if="appContext.authorizedApps.length > 0"
      data-testid="cmdb-app-switcher"
      class="glass-card flex flex-wrap items-center justify-between gap-2 rounded-xl px-4 py-2.5 text-xs"
    >
      <div class="flex flex-wrap items-center gap-1.5">
        <span class="mr-1 font-medium text-ink-muted">已纳管应用切换:</span>
        <button
          type="button"
          class="rounded-control border px-2.5 py-1 text-[11px] font-medium transition-colors"
          :class="
            appContext.selectedAppId === null
              ? 'border-brand-600 bg-brand-600 text-white'
              : 'border-line bg-surface-raised text-ink-muted hover:bg-surface-hover'
          "
          @click="appContext.selectApp(null)"
        >
          全局主机视角
        </button>
        <button
          v-for="app in appContext.authorizedApps"
          :key="app.id"
          type="button"
          class="rounded-control border px-2.5 py-1 text-[11px] font-medium transition-colors"
          :class="
            appContext.selectedAppId === app.id
              ? 'border-brand-600 bg-brand-600 text-white'
              : 'border-line bg-surface-raised text-ink-muted hover:bg-surface-hover'
          "
          @click="appContext.selectApp(app.id)"
        >
          {{ app.name }} ({{ app.code }})
        </button>
      </div>
      <label
        v-if="appContext.selectedAppId !== null"
        class="flex cursor-pointer items-center gap-1.5 text-[11px] text-ink-muted"
      >
        <input v-model="onlyBoundServers" type="checkbox" class="accent-brand-600" />
        <span>仅显示当前应用绑定主机 ({{ boundServerIds.size }})</span>
      </label>
    </div>

    <div v-if="loadError" role="alert" class="rounded border border-rose-500/40 bg-rose-500/10 px-4 py-2 text-xs text-rose-200">
      {{ loadError }}
    </div>

    <div class="glass-card overflow-x-auto rounded-xl">
      <table class="w-full text-left text-xs">
        <thead class="border-b border-brand-500/20 bg-slate-900/50 text-slate-400 uppercase">
          <tr>
            <th scope="col" class="px-4 py-3">
              <button type="button" class="hover:text-brand-300" @click="toggleSort('hostname')">
                主机名 / IP:端口 {{ sortIndicator('hostname') }}
              </button>
            </th>
            <th scope="col" class="px-4 py-3">
              <button type="button" class="hover:text-brand-300" @click="toggleSort('group_name')">
                分组 / 区域 {{ sortIndicator('group_name') }}
              </button>
            </th>
            <th scope="col" class="px-4 py-3">
              <button type="button" class="hover:text-brand-300" @click="toggleSort('status')">
                状态 {{ sortIndicator('status') }}
              </button>
            </th>
            <th scope="col" class="w-52 px-4 py-3">
              <button type="button" class="hover:text-brand-300" @click="toggleSort('cpu_usage')">
                CPU / 内存 / 磁盘 {{ sortIndicator('cpu_usage') }}
              </button>
            </th>
            <th scope="col" class="px-4 py-3">标签与核心服务</th>
            <th scope="col" class="px-4 py-3 text-right">操作</th>
          </tr>
        </thead>
        <tbody class="divide-y divide-slate-800/70">
          <template v-if="loading && assets.length === 0">
            <tr v-for="index in 5" :key="`skeleton-${index}`" class="animate-pulse">
              <td colspan="6" class="px-4 py-6">
                <div class="h-4 w-full rounded bg-slate-800"></div>
              </td>
            </tr>
          </template>
          <tr v-else-if="displayedAssets.length === 0">
            <td colspan="6" class="px-4 py-10 text-center text-slate-400">没有符合筛选条件的服务器资产</td>
          </tr>
          <tr v-for="asset in displayedAssets" :key="asset.id" class="hover:bg-brand-500/5">
            <td class="px-4 py-3">
              <div class="font-semibold text-brand-200">{{ asset.hostname }}</div>
              <div class="font-mono text-[11px] text-slate-400">{{ asset.ip }}:{{ asset.port }} · {{ asset.auth_type }}</div>
            </td>
            <td class="px-4 py-3">
              <div class="text-slate-200">{{ asset.group_name }}</div>
              <div class="text-[11px] text-slate-400">{{ asset.region || '—' }} ({{ hardwareLabel(asset) }})</div>
            </td>
            <td class="px-4 py-3">
              <span class="rounded-full px-2 py-0.5 text-[11px] uppercase" :class="statusBadgeClass(asset.status)">
                {{ statusLabel(asset.status) }}
              </span>
            </td>
            <td class="w-52 space-y-1 px-4 py-3">
              <div class="flex items-center gap-2">
                <span class="w-8 text-slate-400">CPU</span>
                <div class="h-1.5 flex-1 rounded bg-slate-800">
                  <div class="h-full rounded" :class="barColor(asset.cpu_usage)" :style="{ width: `${Math.min(100, asset.cpu_usage)}%` }"></div>
                </div>
                <span class="w-10 text-right font-mono">{{ asset.cpu_usage }}%</span>
              </div>
              <div class="flex items-center gap-2">
                <span class="w-8 text-slate-400">MEM</span>
                <div class="h-1.5 flex-1 rounded bg-slate-800">
                  <div class="h-full rounded" :class="barColor(asset.mem_usage)" :style="{ width: `${Math.min(100, asset.mem_usage)}%` }"></div>
                </div>
                <span class="w-10 text-right font-mono">{{ asset.mem_usage }}%</span>
              </div>
              <div class="flex items-center gap-2">
                <span class="w-8 text-slate-400">DSK</span>
                <div class="h-1.5 flex-1 rounded bg-slate-800">
                  <div class="h-full rounded" :class="barColor(asset.disk_usage)" :style="{ width: `${Math.min(100, asset.disk_usage)}%` }"></div>
                </div>
                <span class="w-10 text-right font-mono">{{ asset.disk_usage }}%</span>
              </div>
            </td>
            <td class="px-4 py-3">
              <div class="mb-1 flex flex-wrap gap-1">
                <span v-for="tag in asset.tags" :key="tag" class="rounded bg-brand-500/15 px-1.5 py-0.5 text-[10px] text-brand-300">
                  #{{ tag }}
                </span>
              </div>
              <div class="flex flex-wrap gap-1">
                <span
                  v-for="(state, service) in asset.services"
                  :key="service"
                  class="rounded px-1.5 py-0.5 text-[10px]"
                  :class="state === 'up' ? 'bg-emerald-500/15 text-emerald-300' : 'bg-rose-500/20 text-rose-300'"
                >
                  {{ service }}:{{ statusLabel(state) }}
                </span>
              </div>
            </td>
            <td class="space-x-1.5 whitespace-nowrap px-4 py-3 text-right">
              <button
                type="button"
                class="rounded bg-brand-500/15 px-2 py-1 text-brand-300 hover:bg-brand-500/30"
                @click="jumpToObservability(asset)"
              >
                监控
              </button>
              <button
                v-if="canExecOn(asset, auth.isOperator, auth.isAdmin)"
                type="button"
                class="rounded bg-emerald-500/15 px-2 py-1 text-emerald-300 hover:bg-emerald-500/30"
                @click="jumpToSsh(asset)"
              >
                SSH
              </button>
              <button
                v-if="auth.isOperator"
                type="button"
                class="rounded bg-brand-500/15 px-2 py-1 text-brand-300 hover:bg-brand-500/30 disabled:opacity-50"
                :disabled="busyIds.has(asset.id)"
                @click="probeAsset(asset)"
              >
                探测
              </button>
              <button
                v-if="canEdit(asset)"
                type="button"
                class="rounded bg-slate-700/60 px-2 py-1 text-slate-200 hover:bg-slate-600"
                @click="openEdit(asset)"
              >
                编辑
              </button>
              <button
                v-if="auth.isAdmin"
                type="button"
                class="rounded bg-rose-500/15 px-2 py-1 text-rose-300 hover:bg-rose-500/30 disabled:opacity-50"
                :disabled="deletingIds.has(asset.id)"
                @click="confirmDelete(asset)"
              >
                删除
              </button>
              <span v-if="!auth.isOperator" class="text-slate-400">只读</span>
            </td>
          </tr>
        </tbody>
      </table>
      <PaginationBar
        v-model:page="page"
        v-model:page-size="pageSize"
        :total="total"
      />
    </div>

    <AssetModal
      v-if="modalOpen"
      :asset="editingAsset"
      :can-local="auth.isAdmin"
      @close="modalOpen = false"
      @saved="onSaved"
    />

    <!-- 新增应用纳管向导弹窗 -->
    <BaseModal
      v-if="createAppModalOpen"
      title="新增业务应用纳管向导"
      width-class="max-w-2xl"
      :close-on-overlay="false"
      @close="createAppModalOpen = false"
    >
      <form
        id="cmdb-create-app-form"
        data-testid="create-app-modal"
        class="space-y-3 text-ink"
        @submit.prevent="submitCreateApp"
      >
        <div
          v-if="createAppError"
          role="alert"
          class="rounded-control border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-status-danger"
        >
          {{ createAppError }}
        </div>

        <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div>
            <label class="mb-1 block text-xs font-medium text-ink-muted">应用编码 *</label>
            <input
              v-model="appForm.code"
              type="text"
              data-testid="app-code-input"
              placeholder="如 core-ledger"
              class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono"
            />
          </div>
          <div>
            <label class="mb-1 block text-xs font-medium text-ink-muted">应用名称 *</label>
            <input
              v-model="appForm.name"
              type="text"
              data-testid="app-name-input"
              placeholder="如 核心账务系统"
              class="cyber-input w-full px-3 py-1.5 text-xs"
            />
          </div>
          <div>
            <label class="mb-1 block text-xs font-medium text-ink-muted">所属条线 / 部门</label>
            <input
              v-model="appForm.department"
              type="text"
              data-testid="app-dept-input"
              placeholder="如 核心银行科技部"
              class="cyber-input w-full px-3 py-1.5 text-xs"
            />
          </div>
          <div>
            <label class="mb-1 block text-xs font-medium text-ink-muted">应用等级</label>
            <select v-model="appForm.tier" data-testid="app-tier-select" class="cyber-input w-full px-3 py-1.5 text-xs">
              <option value="tier1">核心系统 (Tier-1)</option>
              <option value="tier2">重要系统 (Tier-2)</option>
              <option value="tier3">一般系统 (Tier-3)</option>
            </select>
          </div>
        </div>

        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">系统描述</label>
          <input
            v-model="appForm.description"
            type="text"
            class="cyber-input w-full px-3 py-1.5 text-xs"
            placeholder="简述核心业务职责与上下游调用链路"
          />
        </div>

        <div class="grid grid-cols-1 gap-2.5 rounded-card border border-line bg-surface-raised p-3 sm:grid-cols-3">
          <div>
            <label class="mb-1 block text-[11px] font-semibold text-ink-muted">DEV 开发镜像库</label>
            <input
              v-model="appForm.dev_registry"
              type="text"
              data-testid="app-dev-registry-input"
              placeholder="harbor-dev.bank.internal/app"
              class="cyber-input w-full px-2.5 py-1.5 text-[11px] tabular-mono"
            />
          </div>
          <div>
            <label class="mb-1 block text-[11px] font-semibold text-ink-muted">PREPROD 模拟生产库</label>
            <input
              v-model="appForm.preprod_registry"
              type="text"
              data-testid="app-preprod-registry-input"
              placeholder="harbor-pre.bank.internal/app"
              class="cyber-input w-full px-2.5 py-1.5 text-[11px] tabular-mono"
            />
          </div>
          <div>
            <label class="mb-1 block text-[11px] font-semibold text-ink-muted">PROD 生产镜像库</label>
            <input
              v-model="appForm.prod_registry"
              type="text"
              data-testid="app-prod-registry-input"
              placeholder="harbor-prod.bank.internal/app"
              class="cyber-input w-full px-2.5 py-1.5 text-[11px] tabular-mono"
            />
          </div>
        </div>

        <div>
          <div class="mb-1.5 flex items-center justify-between text-xs font-medium text-ink-muted">
            <span>勾选绑定 CMDB 服务器节点</span>
            <span class="text-[11px] text-ink-subtle">可选，创建后亦可在应用档案调整</span>
          </div>
          <div class="max-h-48 overflow-y-auto rounded-card border border-line divide-y divide-line">
            <div v-if="candidateServers.length === 0" class="px-3 py-5 text-center text-xs text-ink-subtle">
              暂无可绑定的 CMDB 主机资产
            </div>
            <div
              v-for="srv in candidateServers"
              :key="srv.id"
              class="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-xs hover:bg-surface-hover/50"
            >
              <label class="flex cursor-pointer items-center gap-2">
                <input
                  type="checkbox"
                  :data-testid="`app-server-checkbox-${srv.id}`"
                  :checked="Boolean(selectedServerBindings[srv.id]?.selected)"
                  class="accent-brand-600"
                  @change="toggleServerBinding(srv.id, ($event.target as HTMLInputElement).checked)"
                />
                <span class="font-medium text-ink-strong">{{ srv.hostname }}</span>
                <span class="tabular-mono text-[11px] text-ink-subtle">{{ srv.ip }}</span>
                <span class="text-[11px] text-ink-muted">{{ srv.group_name }}</span>
              </label>
              <div v-if="selectedServerBindings[srv.id]?.selected" class="flex items-center gap-1.5">
                <select v-model="selectedServerBindings[srv.id].env" class="cyber-input px-2 py-1 text-[11px]">
                  <option value="dev">DEV</option>
                  <option value="preprod">PREPROD</option>
                  <option value="prod">PROD</option>
                </select>
                <input
                  v-model="selectedServerBindings[srv.id].role_label"
                  type="text"
                  placeholder="角色标签(如 app-node)"
                  class="cyber-input w-28 px-2 py-1 text-[11px]"
                />
              </div>
            </div>
          </div>
        </div>
      </form>
      <template #footer>
        <button type="button" class="btn btn-secondary btn-sm" @click="createAppModalOpen = false">取消</button>
        <button
          type="submit"
          form="cmdb-create-app-form"
          data-testid="app-create-submit-btn"
          class="btn btn-primary btn-sm"
          :disabled="creatingApp"
        >
          {{ creatingApp ? '提交中...' : '确认纳管并同步应用菜单' }}
        </button>
      </template>
    </BaseModal>
  </section>
</template>
