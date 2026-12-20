<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import {
  Archive,
  ClipboardCopy,
  Download,
  HardDrive,
  History,
  Package,
  Plus,
  RefreshCw,
  Search,
  ShieldCheck,
  Upload,
} from '@lucide/vue'
import PageHeader from '@/components/PageHeader.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import PackageAddModal from '@/components/packages/PackageAddModal.vue'
import PackageInfoModals, {
  type DownloadLogRow,
  type ExternalDownloadInfo,
} from '@/components/packages/PackageInfoModals.vue'
import {
  downloadUploadedPackage,
  getExternalPackageDownload,
  listPackageDownloads,
  listPackages,
  updatePackageStatus,
  type PackageCategory,
  type SoftwarePackageItem,
} from '@/api/bankPlatform'
import { useLatestRequest } from '@/composables/usePolling'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'

const PACKAGE_CATEGORIES: Array<{ value: PackageCategory; label: string }> = [
  { value: 'runtime', label: '研发运行时' },
  { value: 'dev_tool', label: '开发工具' },
  { value: 'database', label: '数据库' },
  { value: 'middleware_patch', label: '中间件升级包' },
  { value: 'os_patch', label: '系统补丁' },
]

const auth = useAuthStore()
const ui = useUiStore()

const packages = ref<SoftwarePackageItem[]>([])
const loading = ref(false)
const loadError = ref('')

const categoryFilter = ref<'all' | PackageCategory>('all')
const baselineOnly = ref(false)
const statusFilter = ref<'all' | 'active' | 'archived'>('all')
const searchQuery = ref('')

const pkgLatest = useLatestRequest()
const busyDownloadId = ref<number | null>(null)
const addModalOpen = ref(false)

const externalDownloadInfo = ref<ExternalDownloadInfo | null>(null)
const auditModalPkg = ref<SoftwarePackageItem | null>(null)
const auditLogs = ref<DownloadLogRow[]>([])
const loadingAudit = ref(false)

const baselineCount = computed(() => packages.value.filter((p) => p.is_baseline).length)
const totalDownloads = computed(() => packages.value.reduce((acc, p) => acc + (p.download_count || 0), 0))
const defaultAddCategory = computed<PackageCategory>(() =>
  categoryFilter.value === 'all' ? 'runtime' : categoryFilter.value,
)

function categoryLabel(cat: string): string {
  return PACKAGE_CATEGORIES.find((c) => c.value === cat)?.label ?? cat
}

function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return '—'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`
}

async function copyText(value: string, label: string): Promise<void> {
  if (!value) {
    ui.notify(`暂无可复制的${label}`, 'warning')
    return
  }
  try {
    await navigator.clipboard?.writeText(value)
    ui.notify(`${label}已复制到剪贴板`, 'success')
  } catch {
    ui.notify(`请手动复制${label}：${value}`, 'info')
  }
}

async function loadPackages(): Promise<void> {
  const token = pkgLatest.begin()
  loading.value = true
  loadError.value = ''
  try {
    const list = await listPackages({
      category: categoryFilter.value === 'all' ? undefined : categoryFilter.value,
      is_baseline: baselineOnly.value ? true : undefined,
      status: statusFilter.value === 'all' ? undefined : statusFilter.value,
      q: searchQuery.value.trim() || undefined,
    })
    if (!pkgLatest.isCurrent(token)) return
    packages.value = list
  } catch (err) {
    if (pkgLatest.isCurrent(token)) loadError.value = (err as Error).message || '加载软件制品列表失败'
  } finally {
    if (pkgLatest.isCurrent(token)) loading.value = false
  }
}

async function handleDownload(pkg: SoftwarePackageItem): Promise<void> {
  if (busyDownloadId.value !== null) return
  busyDownloadId.value = pkg.id
  try {
    if (pkg.storage_mode === 'upload') {
      const fallbackName = `${pkg.name}-${pkg.version}`.replace(/\s+/g, '_')
      const suggested = pkg.file_path ? pkg.file_path.replace(/^[0-9a-f]{32}_/i, '') : fallbackName
      await downloadUploadedPackage(pkg.id, suggested)
      ui.notify(`已开始下载 ${pkg.name} ${pkg.version}`, 'success')
    } else {
      externalDownloadInfo.value = await getExternalPackageDownload(pkg.id)
      ui.notify(`已记录审计并获取内网下载地址 (${pkg.name})`, 'success')
    }
    await loadPackages()
  } catch (err) {
    ui.notify((err as Error).message || '下载软件包失败', 'error')
  } finally {
    busyDownloadId.value = null
  }
}

async function openAuditModal(pkg: SoftwarePackageItem): Promise<void> {
  auditModalPkg.value = pkg
  auditLogs.value = []
  loadingAudit.value = true
  try {
    auditLogs.value = await listPackageDownloads(pkg.id, 100)
  } catch (err) {
    ui.notify((err as Error).message || '加载下载审计记录失败', 'error')
  } finally {
    loadingAudit.value = false
  }
}

async function toggleBaseline(pkg: SoftwarePackageItem): Promise<void> {
  try {
    await updatePackageStatus(pkg.id, {
      status: pkg.status === 'archived' ? 'archived' : 'active',
      is_baseline: !pkg.is_baseline,
    })
    ui.notify(pkg.is_baseline ? '已取消推荐基线标记' : '已设为行内推荐基线', 'success')
    await loadPackages()
  } catch (err) {
    ui.notify((err as Error).message || '更新基线状态失败', 'error')
  }
}

async function toggleArchive(pkg: SoftwarePackageItem): Promise<void> {
  const nextStatus = pkg.status === 'active' ? 'archived' : 'active'
  try {
    await updatePackageStatus(pkg.id, { status: nextStatus })
    ui.notify(nextStatus === 'archived' ? '软件包已归档' : '软件包已恢复启用', 'success')
    await loadPackages()
  } catch (err) {
    ui.notify((err as Error).message || '更新制品状态失败', 'error')
  }
}

async function handlePackageAdded(): Promise<void> {
  addModalOpen.value = false
  await loadPackages()
}

watch(
  [categoryFilter, baselineOnly, statusFilter],
  () => {
    void loadPackages()
  },
  { immediate: true },
)
</script>

<template>
  <section class="page-shell">
    <PageHeader
      title="软件与升级包制品库"
      description="统一管理行内常用研发运行时、开发客户端、国产化数据库（达梦 DM8/人大金仓/OceanBase）、中间件安全包与系统补丁；提供 SHA256 完整性核验与下载全审计。"
    >
      <template #actions>
        <button type="button" class="btn btn-secondary btn-sm" :disabled="loading" @click="loadPackages">
          <RefreshCw class="h-3.5 w-3.5" />
          <span>刷新目录</span>
        </button>
        <button
          v-if="auth.isAdmin"
          type="button"
          data-testid="pkg-open-add-modal-btn"
          class="btn btn-primary btn-sm"
          @click="addModalOpen = true"
        >
          <Plus class="h-3.5 w-3.5" />
          <span>登记/上传软件包</span>
        </button>
      </template>
    </PageHeader>

    <div class="bank-kpi-strip">
      <div class="bank-kpi-cell">
        <div class="text-[11px] text-ink-subtle">当前筛选制品数</div>
        <div class="tabular-mono mt-1 text-lg font-bold text-ink-strong">{{ packages.length }}</div>
      </div>
      <div class="bank-kpi-cell">
        <div class="text-[11px] text-ink-subtle">行内推荐基线数</div>
        <div class="tabular-mono mt-1 text-lg font-bold text-status-success">{{ baselineCount }}</div>
      </div>
      <div class="bank-kpi-cell">
        <div class="text-[11px] text-ink-subtle">累计下载审计次数</div>
        <div class="tabular-mono mt-1 text-lg font-bold text-ink-brand">{{ totalDownloads }}</div>
      </div>
      <div class="bank-kpi-cell">
        <div class="text-[11px] text-ink-subtle">直传包单文件上限</div>
        <div class="tabular-mono mt-1 text-sm font-semibold text-ink-strong">≤ 500 MB (大文件走 NAS URL)</div>
      </div>
    </div>

    <div class="surface-card flex flex-col gap-3 p-4">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="result-tabs flex-wrap" role="tablist" aria-label="软件包分类筛选">
          <button
            type="button"
            role="tab"
            data-testid="pkg-cat-all"
            class="result-tab"
            :class="{ 'result-tab-active': categoryFilter === 'all' }"
            @click="categoryFilter = 'all'"
          >
            全部制品
          </button>
          <button
            v-for="cat in PACKAGE_CATEGORIES"
            :key="cat.value"
            type="button"
            role="tab"
            :data-testid="`pkg-cat-${cat.value}`"
            class="result-tab"
            :class="{ 'result-tab-active': categoryFilter === cat.value }"
            @click="categoryFilter = cat.value"
          >
            {{ cat.label }}
          </button>
        </div>

        <form class="flex flex-wrap items-center gap-2" @submit.prevent="loadPackages">
          <label class="flex cursor-pointer items-center gap-1.5 text-xs text-ink-muted">
            <input
              v-model="baselineOnly"
              type="checkbox"
              data-testid="pkg-baseline-filter"
              class="rounded border-line"
            />
            <span>仅看推荐基线</span>
          </label>
          <select v-model="statusFilter" aria-label="按制品状态筛选" class="cyber-input px-2.5 py-1.5 text-xs">
            <option value="all">全部状态</option>
            <option value="active">启用中 (active)</option>
            <option value="archived">已归档 (archived)</option>
          </select>
          <div class="relative">
            <Search
              class="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-subtle"
            />
            <input
              v-model="searchQuery"
              type="search"
              data-testid="pkg-search-input"
              placeholder="搜索软件名 / 版本 / 架构..."
              class="cyber-input w-52 py-1.5 pl-8 pr-2.5 text-xs"
            />
          </div>
          <button type="submit" class="btn btn-secondary btn-sm">搜索</button>
        </form>
      </div>
    </div>

    <div
      v-if="loadError"
      role="alert"
      class="rounded-control border border-rose-500/30 bg-rose-500/10 px-4 py-2 text-xs text-status-danger"
    >
      {{ loadError }}
    </div>

    <div class="table-shell">
      <div class="overflow-x-auto">
        <table class="w-full text-left text-xs">
          <thead class="border-b border-line bg-surface-raised text-[11px] text-ink-muted">
            <tr>
              <th class="px-4 py-2.5">软件包名称与说明</th>
              <th class="px-4 py-2.5">分类 / 版本 / 架构</th>
              <th class="px-4 py-2.5">托管方式与大小</th>
              <th class="px-4 py-2.5">SHA256 校验值</th>
              <th class="px-4 py-2.5">下载次数与操作</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-line">
            <tr v-if="loading && packages.length === 0">
              <td colspan="5" class="px-4 py-10 text-center text-ink-subtle">加载软件包目录中...</td>
            </tr>
            <tr v-else-if="packages.length === 0">
              <td colspan="5" class="px-4 py-10 text-center text-ink-subtle">暂无符合条件的软件或升级包制品</td>
            </tr>
            <tr v-for="pkg in packages" :key="pkg.id" class="hover:bg-surface-hover/60">
              <td class="px-4 py-3">
                <div class="flex flex-wrap items-center gap-1.5">
                  <Package class="h-3.5 w-3.5 shrink-0 text-ink-brand" />
                  <span class="font-semibold text-ink-strong">{{ pkg.name }}</span>
                  <StatusBadge v-if="pkg.is_baseline" tone="success" label="推荐基线" />
                  <StatusBadge v-if="pkg.status !== 'active'" tone="neutral" label="已归档" />
                </div>
                <p v-if="pkg.release_notes" class="mt-1 max-w-md text-[11px] text-ink-muted">
                  {{ pkg.release_notes }}
                </p>
              </td>
              <td class="px-4 py-3">
                <div class="flex flex-wrap items-center gap-1.5">
                  <StatusBadge tone="info" :label="categoryLabel(pkg.category)" />
                  <span class="tabular-mono rounded bg-surface-raised px-1.5 py-0.5 font-semibold text-ink-strong">
                    {{ pkg.version }}
                  </span>
                </div>
                <div class="tabular-mono mt-1 text-[11px] text-ink-subtle">{{ pkg.os_arch || 'noarch' }}</div>
              </td>
              <td class="px-4 py-3">
                <div class="flex items-center gap-1 text-[11px] text-ink">
                  <Upload v-if="pkg.storage_mode === 'upload'" class="h-3 w-3 text-ink-brand" />
                  <HardDrive v-else class="h-3 w-3 text-status-info" />
                  <span>{{ pkg.storage_mode === 'upload' ? '直传托管包' : '内网/NAS 外链' }}</span>
                </div>
                <div class="tabular-mono mt-1 text-[11px] text-ink-subtle">{{ formatBytes(pkg.file_size) }}</div>
              </td>
              <td class="px-4 py-3">
                <div v-if="pkg.sha256" class="flex items-center gap-1.5">
                  <code class="code-inline tabular-mono max-w-[200px] truncate" :title="pkg.sha256">
                    {{ pkg.sha256 }}
                  </code>
                  <button
                    type="button"
                    :data-testid="`pkg-copy-sha-${pkg.id}`"
                    class="btn btn-ghost btn-sm"
                    title="复制完整 SHA256"
                    @click="copyText(pkg.sha256, 'SHA256')"
                  >
                    <ClipboardCopy class="h-3.5 w-3.5" />
                  </button>
                </div>
                <span v-else class="text-[11px] text-ink-subtle">未登记校验值</span>
              </td>
              <td class="px-4 py-3">
                <div class="flex flex-wrap items-center gap-1.5">
                  <span class="tabular-mono mr-1 text-[11px] text-ink-muted">{{ pkg.download_count }} 次</span>
                  <button
                    type="button"
                    :data-testid="`pkg-download-${pkg.id}`"
                    class="btn btn-primary btn-sm"
                    :disabled="pkg.status !== 'active' || busyDownloadId === pkg.id"
                    @click="handleDownload(pkg)"
                  >
                    <Download class="h-3.5 w-3.5" />
                    <span>{{ busyDownloadId === pkg.id ? '获取中...' : '下载' }}</span>
                  </button>
                  <button
                    v-if="auth.isAdmin"
                    type="button"
                    :data-testid="`pkg-audit-btn-${pkg.id}`"
                    class="btn btn-secondary btn-sm"
                    @click="openAuditModal(pkg)"
                  >
                    <History class="h-3.5 w-3.5" />
                    <span>审计</span>
                  </button>
                  <button v-if="auth.isAdmin" type="button" class="btn btn-ghost btn-sm" @click="toggleBaseline(pkg)">
                    <ShieldCheck class="h-3.5 w-3.5" />
                    <span>{{ pkg.is_baseline ? '取消基线' : '设为基线' }}</span>
                  </button>
                  <button v-if="auth.isAdmin" type="button" class="btn btn-ghost btn-sm" @click="toggleArchive(pkg)">
                    <Archive class="h-3.5 w-3.5" />
                    <span>{{ pkg.status === 'active' ? '归档' : '启用' }}</span>
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <PackageAddModal
      v-if="addModalOpen"
      :categories="PACKAGE_CATEGORIES"
      :default-category="defaultAddCategory"
      @close="addModalOpen = false"
      @submitted="handlePackageAdded"
    />

    <PackageInfoModals
      :external-download-info="externalDownloadInfo"
      :audit-modal-pkg="auditModalPkg"
      :audit-logs="auditLogs"
      :loading-audit="loadingAudit"
      @close-external="externalDownloadInfo = null"
      @close-audit="auditModalPkg = null"
      @copy="copyText"
    />
  </section>
</template>
