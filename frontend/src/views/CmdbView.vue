<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { navigateToSubsystem } from '@/config/subsystems'
import AssetModal from '@/components/modals/AssetModal.vue'
import PaginationBar from '@/components/PaginationBar.vue'
import AppOnboardWizardModal from '@/components/cmdb/AppOnboardWizardModal.vue'
import LegacyEnvAssetsPanel from '@/components/cmdb/LegacyEnvAssetsPanel.vue'
import ErrorBanner from '@/components/shared/ErrorBanner.vue'
import SubTabs from '@/components/shared/SubTabs.vue'
import { listAppServers } from '@/api/bankPlatform'
import { api } from '@/api/client'
import { useListQuery } from '@/composables/useListQuery'
import { useLatestRequest } from '@/composables/usePolling'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import { useCmdbStore } from '@/stores/cmdb'
import { useUiStore } from '@/stores/ui'
import {
  barColor,
  canExecOn,
  statusBadgeClass,
  statusLabel,
  telemetrySourceBadgeClass,
  telemetrySourceLabel,
} from '@/utils/display'
import type { Asset, Paged, ProbeResult } from '@/api/types'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const cmdb = useCmdbStore()
const ui = useUiStore()
const appContext = useAppContextStore()

const cmdbTab = ref<'hosts' | 'env-assets'>(route.query.tab === 'env-assets' ? 'env-assets' : 'hosts')
watch(
  () => route.query.tab,
  (val) => {
    if (val === 'env-assets') cmdbTab.value = 'env-assets'
    else if (val === 'hosts') cmdbTab.value = 'hosts'
  },
)

const filters = reactive({ group: 'ALL', tag: 'ALL', status: 'ALL', keyword: '' })
const assets = ref<Asset[]>([])
const total = ref(0)
const loading = ref(false)
const loadError = ref('')
const probingAll = ref(false)

const { page, pageSize, keywordDebounced, flushKeywordAndLoad, toggleSort, sortIndicator, buildBaseParams } =
  useListQuery({
    initialSortBy: 'id',
    initialSortOrder: 'asc',
    defaultNewSortOrder: 'asc',
    keyword: () => filters.keyword,
    onLoad: load,
    watchSources: () => [filters.group, filters.tag, filters.status],
  })
const busyIds = ref(new Set<number>())
const deletingIds = ref(new Set<number>())

const modalOpen = ref(false)
const editingAsset = ref<Asset | null>(null)

const cmdbTabs = [
  { key: 'hosts', label: '主机与 PaaS 节点', testid: 'cmdb-tab-hosts' },
  { key: 'env-assets', label: '环境配置资产 (CMC/中间件)', testid: 'cmdb-tab-env-assets' },
]

// Bound servers of currently selected app & App onboarding wizard
const onlyBoundServers = ref(false)
const boundServerIds = ref<Set<number>>(new Set())
const createAppModalOpen = ref(false)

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
  createAppModalOpen.value = true
}

function handleAppCreated(): void {
  createAppModalOpen.value = false
  void loadSelectedAppBindings()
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
    const params = buildBaseParams(true)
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
      ui.notify(
        `${asset.hostname} 探测异常: ${statusLabel(result.status)}${detail}`,
        result.status === 'offline' ? 'error' : 'warning',
      )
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
  navigateToSubsystem('obs', `/monitor-collab?tab=observability&asset_id=${encodeURIComponent(String(asset.id))}`)
}

void Promise.all([cmdb.loadMeta(), load()])
</script>

<template>
  <section class="space-y-4 p-4 sm:p-6">
    <div class="flex flex-wrap items-center justify-between gap-3">
      <SubTabs v-model="cmdbTab" :tabs="cmdbTabs" aria-label="CMDB 资产视图切换" />
      <div v-if="auth.isOperator" class="flex flex-wrap items-center gap-2">
        <button
          type="button"
          data-testid="cmdb-add-app-btn"
          class="btn btn-secondary btn-sm"
          @click="openCreateAppModal"
        >
          + 新增应用
        </button>
      </div>
    </div>

    <LegacyEnvAssetsPanel v-if="cmdbTab === 'env-assets'" />

    <template v-else>
      <div class="surface-card flex flex-wrap items-center justify-between gap-3 rounded-card p-4">
        <div class="flex flex-wrap items-center gap-2.5">
          <select
            v-model="filters.group"
            class="cyber-input rounded-control px-3 py-1.5 text-xs"
            aria-label="按分组筛选"
          >
            <option value="ALL">全部分组</option>
            <option v-for="group in cmdb.meta.groups" :key="group" :value="group">{{ group }}</option>
          </select>
          <select v-model="filters.tag" class="cyber-input rounded-control px-3 py-1.5 text-xs" aria-label="按标签筛选">
            <option value="ALL">全部标签</option>
            <option v-for="tag in cmdb.meta.tags" :key="tag" :value="tag">#{{ tag }}</option>
          </select>
          <select
            v-model="filters.status"
            class="cyber-input rounded-control px-3 py-1.5 text-xs"
            aria-label="按状态筛选"
          >
            <option value="ALL">全部状态</option>
            <option value="online">在线 (Online)</option>
            <option value="warning">预警 (Warning)</option>
            <option value="critical">严重 (Critical)</option>
            <option value="offline">离线 (Offline)</option>
            <option value="unknown">未知（采集失败）</option>
          </select>
          <input
            v-model="filters.keyword"
            class="cyber-input w-full rounded-control sm:w-52 px-3 py-1.5 text-xs"
            placeholder="搜索主机名 / IP / 标签..."
            aria-label="关键字搜索"
            @keyup.enter="flushKeywordAndLoad"
          />
          <button type="button" class="btn btn-primary btn-sm" @click="flushKeywordAndLoad">检索</button>
          <label
            v-if="appContext.selectedAppId !== null"
            class="ml-1 flex cursor-pointer items-center gap-1.5 text-xs text-ink-muted"
          >
            <input v-model="onlyBoundServers" type="checkbox" class="accent-brand-600" />
            <span>仅显示当前应用绑定主机 ({{ boundServerIds.size }})</span>
          </label>
        </div>
        <div v-if="auth.isOperator" class="flex flex-wrap items-center gap-2.5">
          <button type="button" class="btn btn-secondary btn-sm" :disabled="probingAll" @click="probeAll">
            {{ probingAll ? '探测中...' : '全集群健康探测' }}
          </button>
          <button type="button" class="btn btn-primary btn-sm" @click="openCreate">+ 纳管新服务器</button>
        </div>
      </div>

      <ErrorBanner :message="loadError" />

      <div class="table-shell">
        <div class="overflow-x-auto">
          <table class="w-full text-left text-xs">
            <thead class="border-b border-line bg-surface-raised text-ink-muted uppercase">
              <tr>
                <th scope="col" class="px-4 py-3">
                  <button type="button" class="hover:text-ink-brand" @click="toggleSort('hostname')">
                    主机名 / IP:端口 {{ sortIndicator('hostname') }}
                  </button>
                </th>
                <th scope="col" class="px-4 py-3">
                  <button type="button" class="hover:text-ink-brand" @click="toggleSort('group_name')">
                    分组 / 区域 {{ sortIndicator('group_name') }}
                  </button>
                </th>
                <th scope="col" class="px-4 py-3">
                  <button type="button" class="hover:text-ink-brand" @click="toggleSort('status')">
                    状态 {{ sortIndicator('status') }}
                  </button>
                </th>
                <th scope="col" class="w-52 px-4 py-3">
                  <button type="button" class="hover:text-ink-brand" @click="toggleSort('cpu_usage')">
                    CPU / 内存 / 磁盘 {{ sortIndicator('cpu_usage') }}
                  </button>
                </th>
                <th scope="col" class="px-4 py-3">标签与核心服务</th>
                <th scope="col" class="px-4 py-3 text-right">操作</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-line-subtle">
              <template v-if="loading && assets.length === 0">
                <tr v-for="index in 5" :key="`skeleton-${index}`" class="animate-pulse">
                  <td colspan="6" class="px-4 py-6">
                    <div class="h-4 w-full rounded bg-surface-sunken"></div>
                  </td>
                </tr>
              </template>
              <tr v-else-if="displayedAssets.length === 0">
                <td colspan="6" class="px-4 py-10 text-center text-ink-muted">没有符合筛选条件的服务器资产</td>
              </tr>
              <tr v-for="asset in displayedAssets" :key="asset.id" class="hover:bg-surface-hover">
                <td class="min-w-[140px] whitespace-nowrap px-4 py-3">
                  <div class="flex items-center gap-1.5">
                    <span class="font-semibold text-ink-strong">{{ asset.hostname }}</span>
                    <span :class="telemetrySourceBadgeClass(asset.auth_type)">
                      {{ telemetrySourceLabel(asset.auth_type) }}
                    </span>
                  </div>
                  <div class="font-mono text-[11px] text-ink-muted">
                    {{ asset.ip }}:{{ asset.port }} · {{ asset.auth_type }}
                  </div>
                </td>
                <td class="min-w-[140px] whitespace-nowrap px-4 py-3">
                  <div class="text-ink">{{ asset.group_name }}</div>
                  <div class="text-[11px] text-ink-muted">{{ asset.region || '—' }} ({{ hardwareLabel(asset) }})</div>
                </td>
                <td class="whitespace-nowrap px-4 py-3">
                  <span :class="statusBadgeClass(asset.status)">
                    {{ statusLabel(asset.status) }}
                  </span>
                </td>
                <td class="w-52 space-y-1 px-4 py-3">
                  <div class="flex items-center gap-2">
                    <span class="w-8 text-ink-muted">CPU</span>
                    <div class="h-1.5 flex-1 rounded bg-surface-sunken">
                      <div
                        class="h-full rounded"
                        :class="barColor(asset.cpu_usage)"
                        :style="{ width: `${Math.min(100, asset.cpu_usage)}%` }"
                      ></div>
                    </div>
                    <span class="w-10 text-right font-mono text-ink-strong">{{ asset.cpu_usage }}%</span>
                  </div>
                  <div class="flex items-center gap-2">
                    <span class="w-8 text-ink-muted">MEM</span>
                    <div class="h-1.5 flex-1 rounded bg-surface-sunken">
                      <div
                        class="h-full rounded"
                        :class="barColor(asset.mem_usage)"
                        :style="{ width: `${Math.min(100, asset.mem_usage)}%` }"
                      ></div>
                    </div>
                    <span class="w-10 text-right font-mono text-ink-strong">{{ asset.mem_usage }}%</span>
                  </div>
                  <div class="flex items-center gap-2">
                    <span class="w-8 text-ink-muted">DSK</span>
                    <div class="h-1.5 flex-1 rounded bg-surface-sunken">
                      <div
                        class="h-full rounded"
                        :class="barColor(asset.disk_usage)"
                        :style="{ width: `${Math.min(100, asset.disk_usage)}%` }"
                      ></div>
                    </div>
                    <span class="w-10 text-right font-mono text-ink-strong">{{ asset.disk_usage }}%</span>
                  </div>
                </td>
                <td class="min-w-[160px] px-4 py-3">
                  <div class="mb-1 flex flex-wrap gap-1">
                    <span v-for="tag in asset.tags" :key="tag" class="status-badge status-badge-info">
                      #{{ tag }}
                    </span>
                  </div>
                  <div class="flex flex-wrap gap-1">
                    <span
                      v-for="(state, service) in asset.services"
                      :key="service"
                      class="status-badge"
                      :class="state === 'up' ? 'status-badge-success' : 'status-badge-danger'"
                    >
                      {{ service }}:{{ statusLabel(state) }}
                    </span>
                  </div>
                </td>
                <td class="space-x-1.5 whitespace-nowrap px-4 py-3 text-right">
                  <button type="button" class="btn btn-secondary btn-sm" @click="jumpToObservability(asset)">
                    监控
                  </button>
                  <button
                    v-if="canExecOn(asset, auth.isOperator, auth.isAdmin)"
                    type="button"
                    class="btn btn-secondary btn-sm"
                    @click="jumpToSsh(asset)"
                  >
                    SSH
                  </button>
                  <button
                    v-if="auth.isOperator"
                    type="button"
                    class="btn btn-secondary btn-sm disabled:opacity-50"
                    :disabled="busyIds.has(asset.id)"
                    @click="probeAsset(asset)"
                  >
                    探测
                  </button>
                  <button v-if="canEdit(asset)" type="button" class="btn btn-secondary btn-sm" @click="openEdit(asset)">
                    编辑
                  </button>
                  <button
                    v-if="auth.isAdmin"
                    type="button"
                    class="btn btn-danger btn-sm disabled:opacity-50"
                    :disabled="deletingIds.has(asset.id)"
                    @click="confirmDelete(asset)"
                  >
                    删除
                  </button>
                  <span v-if="!auth.isOperator" class="text-ink-subtle">只读</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <PaginationBar v-model:page="page" v-model:page-size="pageSize" :total="total" />
      </div>
    </template>

    <AssetModal
      v-if="modalOpen"
      :asset="editingAsset"
      :can-local="auth.isAdmin"
      @close="modalOpen = false"
      @saved="onSaved"
    />

    <AppOnboardWizardModal
      v-if="createAppModalOpen"
      :fallback-assets="assets"
      @close="createAppModalOpen = false"
      @created="handleAppCreated"
    />
  </section>
</template>
