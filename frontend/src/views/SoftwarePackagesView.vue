<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import {
  Archive,
  CheckCircle2,
  ClipboardCopy,
  Download,
  ExternalLink,
  HardDrive,
  History,
  Package,
  Plus,
  RefreshCw,
  Search,
  ShieldCheck,
  Upload,
} from '@lucide/vue'
import BaseModal from '@/components/BaseModal.vue'
import PageHeader from '@/components/PageHeader.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import {
  downloadUploadedPackage,
  getExternalPackageDownload,
  listPackageDownloads,
  listPackages,
  registerExternalPackage,
  updatePackageStatus,
  uploadPackage,
  type PackageCategory,
  type SoftwarePackageItem,
} from '@/api/bankPlatform'
import { useLatestRequest } from '@/composables/usePolling'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import { fmtTime } from '@/utils/time'

type AddMode = 'upload' | 'external_url'

interface DownloadLogRow {
  id: number
  package_id: number
  user_id: number | null
  username: string
  client_ip: string
  downloaded_at: string | null
}

const PACKAGE_CATEGORIES: Array<{ value: PackageCategory; label: string }> = [
  { value: 'runtime', label: '研发运行时' },
  { value: 'dev_tool', label: '开发工具' },
  { value: 'database', label: '数据库' },
  { value: 'middleware_patch', label: '中间件升级包' },
  { value: 'os_patch', label: '系统补丁' },
]

const MAX_UPLOAD_BYTES = 500 * 1024 * 1024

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

// Add / Upload Package Modal (Admin)
const addModalOpen = ref(false)
const addMode = ref<AddMode>('external_url')
const submittingAdd = ref(false)
const addError = ref('')
const selectedFile = ref<File | null>(null)
const addForm = reactive({
  name: '',
  category: 'runtime' as PackageCategory,
  version: '',
  os_arch: 'linux-x86_64',
  external_url: '',
  file_size: '',
  sha256: '',
  is_baseline: false,
  release_notes: '',
})

// External URL download info modal
const externalDownloadInfo = ref<{
  id: number
  name: string
  version: string
  os_arch: string
  download_url: string
  sha256: string
  file_size: number
} | null>(null)

// Admin Download Audit Modal
const auditModalPkg = ref<SoftwarePackageItem | null>(null)
const auditLogs = ref<DownloadLogRow[]>([])
const loadingAudit = ref(false)

const baselineCount = computed(() => packages.value.filter((p) => p.is_baseline).length)
const totalDownloads = computed(() => packages.value.reduce((acc, p) => acc + (p.download_count || 0), 0))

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

function isHttpUrl(url: string): boolean {
  return /^https?:\/\//i.test((url || '').trim())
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
    if (pkgLatest.isCurrent(token)) {
      loadError.value = (err as Error).message || '加载软件制品列表失败'
    }
  } finally {
    if (pkgLatest.isCurrent(token)) {
      loading.value = false
    }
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
      const info = await getExternalPackageDownload(pkg.id)
      externalDownloadInfo.value = info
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

function openAddModal(): void {
  addError.value = ''
  addMode.value = 'external_url'
  selectedFile.value = null
  addForm.name = ''
  addForm.category = categoryFilter.value === 'all' ? 'runtime' : categoryFilter.value
  addForm.version = ''
  addForm.os_arch = 'linux-x86_64'
  addForm.external_url = ''
  addForm.file_size = ''
  addForm.sha256 = ''
  addForm.is_baseline = false
  addForm.release_notes = ''
  addModalOpen.value = true
}

function onFileChange(event: Event): void {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0] ?? null
  selectedFile.value = file
  if (file && file.size > MAX_UPLOAD_BYTES) {
    addError.value = '直传文件超过 500MB 上限，请切换为大文件内网/NAS 地址登记模式'
  } else {
    addError.value = ''
  }
}

async function submitAddPackage(): Promise<void> {
  if (submittingAdd.value) return
  addError.value = ''
  if (!addForm.name.trim() || !addForm.version.trim()) {
    addError.value = '请填写软件名称与版本号'
    return
  }

  submittingAdd.value = true
  try {
    if (addMode.value === 'upload') {
      if (!selectedFile.value) {
        addError.value = '请选择待上传的安装包文件'
        return
      }
      if (selectedFile.value.size > MAX_UPLOAD_BYTES) {
        addError.value = '直传文件超过 500MB 上限，请使用内网/NAS 地址登记模式'
        return
      }
      await uploadPackage(selectedFile.value, {
        name: addForm.name.trim(),
        category: addForm.category,
        version: addForm.version.trim(),
        os_arch: addForm.os_arch.trim() || 'linux-x86_64',
        is_baseline: addForm.is_baseline,
        release_notes: addForm.release_notes.trim(),
      })
      ui.notify('软件包流式上传成功并已自动计算 SHA256', 'success')
    } else {
      if (!addForm.external_url.trim()) {
        addError.value = '请填写内网制品库 / NAS 下载地址'
        return
      }
      const parsedSize = Number(addForm.file_size)
      await registerExternalPackage({
        name: addForm.name.trim(),
        category: addForm.category,
        version: addForm.version.trim(),
        os_arch: addForm.os_arch.trim() || 'linux-x86_64',
        external_url: addForm.external_url.trim(),
        file_size: Number.isFinite(parsedSize) && parsedSize >= 0 ? parsedSize : 0,
        sha256: addForm.sha256.trim(),
        is_baseline: addForm.is_baseline,
        release_notes: addForm.release_notes.trim(),
      })
      ui.notify('大文件内网地址登记成功', 'success')
    }
    addModalOpen.value = false
    await loadPackages()
  } catch (err) {
    addError.value = (err as Error).message || '入库失败'
  } finally {
    submittingAdd.value = false
  }
}

watch([categoryFilter, baselineOnly, statusFilter], () => {
  void loadPackages()
}, { immediate: true })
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
          @click="openAddModal"
        >
          <Plus class="h-3.5 w-3.5" />
          <span>+ 登记/上传软件包</span>
        </button>
      </template>
    </PageHeader>

    <!-- Summary Strip -->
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

    <!-- Category & Search Filter Bar -->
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
            <Search class="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-subtle" />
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

    <!-- Packages Directory Table -->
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
                  <span class="tabular-mono mr-1 text-[11px] text-ink-muted">
                    {{ pkg.download_count }} 次
                  </span>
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
                  <button
                    v-if="auth.isAdmin"
                    type="button"
                    class="btn btn-ghost btn-sm"
                    @click="toggleBaseline(pkg)"
                  >
                    <ShieldCheck class="h-3.5 w-3.5" />
                    <span>{{ pkg.is_baseline ? '取消基线' : '设为基线' }}</span>
                  </button>
                  <button
                    v-if="auth.isAdmin"
                    type="button"
                    class="btn btn-ghost btn-sm"
                    @click="toggleArchive(pkg)"
                  >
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

    <!-- Admin Dual-Mode Add / Upload Modal -->
    <BaseModal
      v-if="addModalOpen"
      title="登记或上传软件包至内网制品库"
      width-class="max-w-xl"
      :close-on-overlay="false"
      @close="addModalOpen = false"
    >
      <div data-testid="pkg-add-modal" class="space-y-3 text-ink">
        <!-- Dual Mode Selector -->
        <div class="result-tabs w-full" role="tablist" aria-label="制品入库模式切换">
          <button
            type="button"
            role="tab"
            data-testid="pkg-mode-upload"
            class="result-tab flex flex-1 items-center justify-center gap-1.5"
            :class="{ 'result-tab-active': addMode === 'upload' }"
            @click="addMode = 'upload'"
          >
            <Upload class="h-3.5 w-3.5" />
            <span>直传安装包 (≤ 500MB)</span>
          </button>
          <button
            type="button"
            role="tab"
            data-testid="pkg-mode-external"
            class="result-tab flex flex-1 items-center justify-center gap-1.5"
            :class="{ 'result-tab-active': addMode === 'external_url' }"
            @click="addMode = 'external_url'"
          >
            <HardDrive class="h-3.5 w-3.5" />
            <span>大文件内网地址登记 (NAS/Nexus)</span>
          </button>
        </div>

        <div
          v-if="addError"
          role="alert"
          class="rounded-control border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-status-danger"
        >
          {{ addError }}
        </div>

        <form id="pkg-add-form" class="space-y-3" @submit.prevent="submitAddPackage">
          <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label class="mb-1 block text-xs font-medium text-ink-muted">软件名称 *</label>
              <input
                v-model="addForm.name"
                type="text"
                data-testid="pkg-form-name"
                placeholder="如 达梦数据库 DM8 / JDK 17"
                class="cyber-input w-full px-3 py-1.5 text-xs"
              />
            </div>
            <div>
              <label class="mb-1 block text-xs font-medium text-ink-muted">所属分类 *</label>
              <select v-model="addForm.category" data-testid="pkg-form-category" class="cyber-input w-full px-3 py-1.5 text-xs">
                <option v-for="cat in PACKAGE_CATEGORIES" :key="cat.value" :value="cat.value">
                  {{ cat.label }}
                </option>
              </select>
            </div>
          </div>

          <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label class="mb-1 block text-xs font-medium text-ink-muted">版本号 *</label>
              <input
                v-model="addForm.version"
                type="text"
                data-testid="pkg-form-version"
                placeholder="如 8.1.3.140 / 17.0.12"
                class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono"
              />
            </div>
            <div>
              <label class="mb-1 block text-xs font-medium text-ink-muted">适用系统/架构</label>
              <input
                v-model="addForm.os_arch"
                type="text"
                data-testid="pkg-form-arch"
                placeholder="linux-x86_64 / linux-arm64 / windows-x86_64"
                class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono"
              />
            </div>
          </div>

          <!-- Upload Mode Specific -->
          <div v-if="addMode === 'upload'" class="rounded-control border border-line bg-surface-raised p-3">
            <label class="mb-1 block text-xs font-medium text-ink-muted">选择本地安装包（流式写入并自动计算 SHA256） *</label>
            <input
              type="file"
              data-testid="pkg-file-input"
              class="block w-full text-xs text-ink"
              @change="onFileChange"
            />
            <p v-if="selectedFile" class="tabular-mono mt-1 text-[11px] text-ink-subtle">
              已选: {{ selectedFile.name }} ({{ formatBytes(selectedFile.size) }})
            </p>
          </div>

          <!-- External NAS/Nexus URL Mode Specific -->
          <div v-else class="space-y-3 rounded-control border border-line bg-surface-raised p-3">
            <div>
              <label class="mb-1 block text-xs font-medium text-ink-muted">内网 / NAS / Nexus 下载地址 (http/https/smb/nas) *</label>
              <input
                v-model="addForm.external_url"
                type="text"
                data-testid="pkg-external-url-input"
                placeholder="https://repo.bank.internal/db/dm8_x86.iso"
                class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono"
              />
            </div>
            <div class="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <div class="sm:col-span-2">
                <label class="mb-1 block text-xs font-medium text-ink-muted">SHA256 校验值</label>
                <input
                  v-model="addForm.sha256"
                  type="text"
                  data-testid="pkg-sha256-input"
                  placeholder="64 位十六进制 SHA256"
                  class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono"
                />
              </div>
              <div>
                <label class="mb-1 block text-xs font-medium text-ink-muted">文件大小 (字节)</label>
                <input
                  v-model="addForm.file_size"
                  type="number"
                  min="0"
                  placeholder="可选"
                  class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono"
                />
              </div>
            </div>
          </div>

          <label class="flex cursor-pointer items-center gap-2 text-xs text-ink">
            <input v-model="addForm.is_baseline" type="checkbox" class="rounded border-line" />
            <span>标记为行内推荐基线版本</span>
          </label>

          <div>
            <label class="mb-1 block text-xs font-medium text-ink-muted">版本说明 / 升级注意事项</label>
            <textarea
              v-model="addForm.release_notes"
              rows="2"
              placeholder="简述安全补丁内容、基线要求或适用系统"
              class="cyber-input w-full px-3 py-1.5 text-xs"
            ></textarea>
          </div>
        </form>
      </div>
      <template #footer>
        <button type="button" class="btn btn-secondary btn-sm" @click="addModalOpen = false">取消</button>
        <button
          type="submit"
          form="pkg-add-form"
          data-testid="pkg-submit-btn"
          class="btn btn-primary btn-sm"
          :disabled="submittingAdd"
        >
          {{ submittingAdd ? '提交中...' : addMode === 'upload' ? '开始上传入库' : '登记内网地址' }}
        </button>
      </template>
    </BaseModal>

    <!-- External URL Verified Download Modal -->
    <BaseModal
      v-if="externalDownloadInfo"
      title="内网制品下载地址已核验（已记录下载审计）"
      width-class="max-w-lg"
      @close="externalDownloadInfo = null"
    >
      <div class="space-y-3 text-xs text-ink">
        <div class="info-callout flex items-center gap-2">
          <CheckCircle2 class="h-4 w-4 shrink-0 text-status-success" />
          <span>下载请求已写入安全审计台账，请核对下方 SHA256 后从内网镜像源下载。</span>
        </div>
        <div>
          <div class="text-ink-muted">软件包：</div>
          <div class="font-semibold text-ink-strong">
            {{ externalDownloadInfo.name }} · {{ externalDownloadInfo.version }} ({{ externalDownloadInfo.os_arch }})
          </div>
        </div>
        <div>
          <div class="text-ink-muted">内网下载路径：</div>
          <div class="code-block tabular-mono mt-1 flex items-center justify-between gap-2">
            <span class="break-all">{{ externalDownloadInfo.download_url }}</span>
            <button
              type="button"
              class="btn btn-secondary btn-sm shrink-0"
              @click="copyText(externalDownloadInfo.download_url, '下载地址')"
            >
              复制
            </button>
          </div>
        </div>
        <div v-if="externalDownloadInfo.sha256">
          <div class="text-ink-muted">SHA256 校验值：</div>
          <div class="code-block tabular-mono mt-1 break-all">{{ externalDownloadInfo.sha256 }}</div>
        </div>
      </div>
      <template #footer>
        <button type="button" class="btn btn-secondary btn-sm" @click="externalDownloadInfo = null">关闭</button>
        <a
          v-if="isHttpUrl(externalDownloadInfo.download_url)"
          :href="externalDownloadInfo.download_url"
          target="_blank"
          rel="noopener noreferrer"
          class="btn btn-primary btn-sm"
        >
          <span>打开内网下载链接</span>
          <ExternalLink class="h-3.5 w-3.5" />
        </a>
      </template>
    </BaseModal>

    <!-- Admin Download Audit Modal -->
    <BaseModal
      v-if="auditModalPkg"
      :title="`下载审计记录 · ${auditModalPkg.name} (${auditModalPkg.version})`"
      width-class="max-w-lg"
      @close="auditModalPkg = null"
    >
      <div class="max-h-80 overflow-y-auto">
        <div v-if="loadingAudit" class="py-8 text-center text-xs text-ink-subtle">加载下载审计中...</div>
        <div v-else-if="auditLogs.length === 0" class="py-8 text-center text-xs text-ink-subtle">暂无下载记录</div>
        <table v-else class="w-full text-left text-xs">
          <thead class="border-b border-line bg-surface-raised text-[11px] text-ink-muted">
            <tr>
              <th class="px-3 py-2">下载用户</th>
              <th class="px-3 py-2">来源 IP</th>
              <th class="px-3 py-2">下载时间</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-line">
            <tr v-for="row in auditLogs" :key="row.id">
              <td class="px-3 py-2 font-semibold text-ink-strong">{{ row.username || `User #${row.user_id}` }}</td>
              <td class="tabular-mono px-3 py-2 text-ink-muted">{{ row.client_ip || '—' }}</td>
              <td class="tabular-mono px-3 py-2 text-ink-subtle">{{ fmtTime(row.downloaded_at) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <template #footer>
        <button type="button" class="btn btn-secondary btn-sm" @click="auditModalPkg = null">关闭</button>
      </template>
    </BaseModal>
  </section>
</template>
