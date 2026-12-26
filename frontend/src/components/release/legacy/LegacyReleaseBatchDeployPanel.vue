<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { api } from '@/api/client'
import StatusBadge from '@/components/StatusBadge.vue'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import { fmtTime } from '@/utils/time'
import type { Asset, Paged } from '@/api/types'
import type { ReleaseApproval, ReleaseBatchRun, ReleaseEnvironment } from '@/api/releaseTypes'

const auth = useAuthStore()
const appContext = useAppContextStore()
const ui = useUiStore()

const environment = ref<ReleaseEnvironment>('mock_test')
const application = ref(appContext.selectedApp?.code || '')
const releaseDate = ref('')
const version = ref('')
const imageDigest = ref('')
const releaseDates = ref<string[]>([])
const assets = ref<Asset[]>([])
const selectedIds = ref<number[]>([])
const manualHosts = ref('')
const note = ref('')
const approvals = ref<ReleaseApproval[]>([])
const batches = ref<ReleaseBatchRun[]>([])
const currentBatch = ref<ReleaseBatchRun | null>(null)
const loading = ref(false)
const deploying = ref(false)
let pollTimer: number | undefined

const approvedForSelection = computed(() =>
  approvals.value.some(
    (item) =>
      item.application === application.value.trim() &&
      item.release_date === releaseDate.value &&
      item.status === 'approved',
  ),
)

const manualHostCount = computed(
  () =>
    manualHosts.value
      .split(/[\n,，]+/)
      .map((item) => item.trim())
      .filter(Boolean).length,
)

const targetCount = computed(() => selectedIds.value.length + manualHostCount.value)
const evidenceComplete = computed(
  () => environment.value !== 'production' || (version.value.trim().length > 0 && imageDigest.value.trim().length > 0),
)

const canDeploy = computed(
  () =>
    auth.isOperator &&
    application.value.trim().length > 0 &&
    releaseDate.value.length > 0 &&
    targetCount.value > 0 &&
    evidenceComplete.value &&
    (environment.value !== 'production' || approvedForSelection.value),
)

function statusTone(status: string): 'success' | 'warning' | 'danger' | 'info' {
  if (status === 'success') return 'success'
  if (status === 'failed' || status === 'partial_failed') return 'danger'
  if (status === 'running') return 'info'
  return 'warning'
}

function hostStatusLabel(status: string): string {
  if (status === 'success') return '成功'
  if (status === 'failed') return '失败'
  if (status === 'running') return '部署中'
  return '排队中'
}

async function loadAssets(): Promise<void> {
  try {
    const response = await api.get<Paged<Asset> | Asset[]>('/cmdb/assets?page_size=200')
    assets.value = Array.isArray(response) ? response : response.items
  } catch {
    assets.value = []
  }
}

async function loadApprovals(): Promise<void> {
  const data = await api.get<{ items: ReleaseApproval[] }>('/release-audit/approvals')
  approvals.value = data.items
}

async function loadBatches(): Promise<void> {
  const data = await api.get<{ items: ReleaseBatchRun[] }>('/release-audit/batch-deployments?limit=40')
  batches.value = data.items
}

async function loadReleaseDates(): Promise<void> {
  const value = application.value.trim()
  if (!value) return
  try {
    const data = await api.get<{ items: string[] }>(
      `/release-audit/release-dates?service_name=${encodeURIComponent(value)}`,
    )
    releaseDates.value = data.items
    if (!releaseDate.value || !data.items.includes(releaseDate.value)) {
      releaseDate.value = data.items[0] || releaseDate.value
    }
  } catch {
    // Keep manual date input usable when no hint endpoint is available.
  }
}

async function loadAll(): Promise<void> {
  loading.value = true
  try {
    await Promise.all([loadAssets(), loadApprovals(), loadBatches()])
    await loadReleaseDates()
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  } finally {
    loading.value = false
  }
}

function stopPolling(): void {
  if (pollTimer !== undefined) {
    window.clearInterval(pollTimer)
    pollTimer = undefined
  }
}

function startPolling(runId: number): void {
  stopPolling()
  pollTimer = window.setInterval(async () => {
    if (document.hidden) return
    try {
      const data = await api.get<{ run: ReleaseBatchRun }>(`/release-audit/batch-deployments/${runId}`)
      currentBatch.value = data.run
      const index = batches.value.findIndex((item) => item.id === runId)
      if (index >= 0) batches.value[index] = data.run
      if (data.run.status !== 'running') {
        stopPolling()
        await loadBatches()
      }
    } catch {
      stopPolling()
    }
  }, 1500)
}

function manualHostList(): string[] {
  return manualHosts.value
    .split(/[\n,，]+/)
    .map((item) => item.trim())
    .filter(Boolean)
}

async function startBatch(): Promise<void> {
  if (!canDeploy.value || deploying.value) {
    if (environment.value === 'production' && !approvedForSelection.value) {
      ui.notify('生产批量机部署需要先完成投产文档审批', 'warning')
    }
    return
  }
  deploying.value = true
  try {
    const data = await api.post<{ run: ReleaseBatchRun }>('/release-audit/batch-deployments', {
      application: application.value.trim(),
      release_date: releaseDate.value,
      version: version.value.trim(),
      image_digest: imageDigest.value.trim(),
      environment: environment.value,
      asset_ids: selectedIds.value,
      hostnames: manualHostList(),
      note: note.value.trim(),
    })
    currentBatch.value = data.run
    selectedIds.value = []
    manualHosts.value = ''
    ui.notify(`已提交 ${data.run.total_hosts} 台主机的批量部署`, 'success')
    if (data.run.status === 'running') startPolling(data.run.id)
    await loadBatches()
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  } finally {
    deploying.value = false
  }
}

async function viewBatch(run: ReleaseBatchRun): Promise<void> {
  try {
    const data = await api.get<{ run: ReleaseBatchRun }>(`/release-audit/batch-deployments/${run.id}`)
    currentBatch.value = data.run
    if (data.run.status === 'running') startPolling(data.run.id)
    document.getElementById('current-batch')?.scrollIntoView({ behavior: 'smooth', block: 'center' })
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  }
}

watch(
  () => appContext.selectedApp?.code,
  (code) => {
    if (code) application.value = code
  },
)

watch(application, () => {
  void loadReleaseDates()
})

onBeforeUnmount(stopPolling)
void loadAll()
</script>

<template>
  <div class="space-y-4">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <span class="text-xs text-ink-muted">按应用与投产日期编排多台主机批量部署（旧版入口）。</span>
      <button type="button" class="btn btn-secondary btn-sm" :disabled="loading" @click="loadAll">
        {{ loading ? '刷新中...' : '刷新' }}
      </button>
    </div>

    <div class="surface-card p-4">
      <div class="section-header">
        <div>
          <h3 class="section-title">创建批量部署任务</h3>
          <p class="section-caption">目标主机可从 CMDB 多选，也可以补充手动主机名。</p>
        </div>
      </div>

      <div v-if="!auth.isOperator" class="info-callout mb-4">
        当前为只读角色，可查看批量部署记录；创建批次需要 operator 及以上角色。
      </div>

      <form class="space-y-4" @submit.prevent="startBatch">
        <div class="grid gap-3 md:grid-cols-4">
          <label class="field-label">
            应用
            <input
              v-model="application"
              class="field-input w-full px-3 py-2 text-sm"
              placeholder="应用编码"
              maxlength="128"
            />
          </label>
          <label class="field-label">
            投产日期
            <input
              v-model="releaseDate"
              type="date"
              list="batch-release-dates"
              class="field-input w-full px-3 py-2 text-sm"
            />
            <datalist id="batch-release-dates">
              <option v-for="dateValue in releaseDates" :key="dateValue" :value="dateValue"></option>
            </datalist>
          </label>
          <label class="field-label">
            部署环境
            <select v-model="environment" class="field-input w-full px-3 py-2 text-sm">
              <option value="mock_test">模测环境</option>
              <option value="production">生产环境</option>
            </select>
          </label>
          <div class="field-label">
            审批状态
            <div class="flex h-[38px] flex-wrap items-center gap-2">
              <StatusBadge
                v-if="environment === 'production'"
                :tone="approvedForSelection ? 'success' : 'warning'"
                :label="approvedForSelection ? '已具备生产审批' : '缺少投产审批'"
              />
              <StatusBadge v-else tone="info" label="模测无需审批" />
            </div>
          </div>
        </div>

        <div class="grid gap-3 md:grid-cols-2">
          <label class="field-label">
            发布版本
            <input
              id="batch-version"
              v-model="version"
              class="field-input w-full px-3 py-2 text-sm"
              maxlength="128"
              placeholder="如 2026.12.25"
            />
          </label>
          <label class="field-label">
            镜像 Digest
            <input
              id="batch-image-digest"
              v-model="imageDigest"
              class="field-input w-full px-3 py-2 font-mono text-xs"
              maxlength="160"
              placeholder="sha256:完整不可变摘要"
            />
          </label>
        </div>
        <p class="text-xs text-ink-subtle">
          生产部署必须与 QA 门禁中的应用、版本和镜像 Digest 完全一致；模测环境可留空。
        </p>

        <div class="grid gap-4 xl:grid-cols-[minmax(0,1.2fr)_minmax(0,0.8fr)]">
          <div class="rounded-card border border-line bg-surface-raised p-3">
            <div class="mb-2 flex items-center justify-between text-xs text-ink-muted">
              <span>从 CMDB 选择目标主机</span>
              <span>{{ assets.length }} 台可纳管节点</span>
            </div>
            <div v-if="assets.length === 0" class="py-6 text-center text-xs text-ink-subtle">
              暂无 CMDB 资产，请在右侧手动填写主机名
            </div>
            <div v-else class="grid max-h-48 gap-1 overflow-y-auto sm:grid-cols-2">
              <label
                v-for="asset in assets"
                :key="asset.id"
                class="flex cursor-pointer items-center gap-2 rounded px-2 py-1.5 text-xs text-ink hover:bg-surface-hover"
              >
                <input v-model="selectedIds" type="checkbox" :value="asset.id" class="h-3.5 w-3.5" />
                <span class="min-w-0 flex-1 truncate">{{ asset.hostname }}</span>
                <span class="font-mono text-[11px] text-ink-subtle">{{ asset.ip }}</span>
              </label>
            </div>
          </div>
          <label class="field-label">
            手动主机名 / IP（每行或逗号分隔）
            <textarea
              v-model="manualHosts"
              rows="8"
              class="field-input w-full px-3 py-2 font-mono text-xs leading-5"
              placeholder="输入主机 IP 或主机名"
            ></textarea>
          </label>
        </div>

        <label class="field-label">
          批次备注
          <input
            v-model="note"
            class="field-input w-full px-3 py-2 text-sm"
            maxlength="2000"
            placeholder="如：变更单号、批次、回滚负责人"
          />
        </label>

        <div v-if="auth.isOperator" class="action-bar">
          <button type="submit" class="btn btn-primary btn-sm" :disabled="deploying || !canDeploy">
            {{ deploying ? '提交中...' : `开始批量部署（${targetCount} 台）` }}
          </button>
          <span class="text-xs text-ink-subtle"
            >生产批次需要先在「标准化流水线 → 投产文档审批」中审批通过当前应用和投产日期。</span
          >
        </div>
      </form>
    </div>

    <div v-if="currentBatch" id="current-batch" class="surface-card p-4">
      <div class="section-header">
        <div>
          <h3 class="section-title">批量部署进度 · #{{ currentBatch.id }}</h3>
          <p class="section-caption">
            {{ currentBatch.application }} · {{ currentBatch.release_date }} ·
            {{ currentBatch.environment === 'production' ? '生产环境' : '模测环境' }} · 发起人
            {{ currentBatch.requested_by }}
          </p>
        </div>
        <StatusBadge
          :tone="statusTone(currentBatch.status)"
          :label="`${currentBatch.status} · ${currentBatch.progress}%`"
        />
      </div>
      <div class="mb-4 h-1.5 overflow-hidden rounded-full bg-surface-sunken">
        <div
          class="h-full rounded-full bg-brand-600 transition-all"
          :style="{ width: `${currentBatch.progress}%` }"
        ></div>
      </div>
      <div class="mb-3 flex flex-wrap gap-4 text-xs text-ink-muted">
        <span>主机总数 {{ currentBatch.total_hosts }}</span>
        <span>成功 {{ currentBatch.success_count }}</span>
        <span>失败 {{ currentBatch.failed_count }}</span>
        <span v-if="currentBatch.current_host">当前：{{ currentBatch.current_host }}</span>
      </div>
      <div class="table-shell">
        <div class="overflow-x-auto">
          <table class="w-full text-left text-xs">
            <thead class="border-b border-line bg-surface-raised text-[11px] text-ink-muted">
              <tr>
                <th class="px-4 py-2.5 font-medium">主机</th>
                <th class="px-4 py-2.5 font-medium">地址</th>
                <th class="px-4 py-2.5 font-medium">来源</th>
                <th class="px-4 py-2.5 font-medium">状态</th>
                <th class="px-4 py-2.5 font-medium">完成时间</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-line">
              <tr v-for="host in currentBatch.results" :key="host.hostname">
                <td class="px-4 py-2.5 text-ink-strong">{{ host.hostname }}</td>
                <td class="px-4 py-2.5 font-mono text-ink-muted">{{ host.ip }}</td>
                <td class="px-4 py-2.5 text-ink-subtle">{{ host.source }}</td>
                <td class="px-4 py-2.5">
                  <StatusBadge :tone="statusTone(host.status)" :label="hostStatusLabel(host.status)" />
                </td>
                <td class="px-4 py-2.5 font-mono text-ink-subtle">{{ fmtTime(host.finished_at) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>

    <div class="table-shell">
      <div class="border-b border-line bg-surface-raised px-4 py-2.5">
        <h3 class="text-xs font-semibold text-ink-strong">最近批量部署记录</h3>
      </div>
      <div class="overflow-x-auto">
        <table class="w-full text-left text-xs">
          <thead class="border-b border-line bg-surface-raised text-[11px] text-ink-muted">
            <tr>
              <th class="px-4 py-2.5 font-medium">ID</th>
              <th class="px-4 py-2.5 font-medium">应用 / 投产日期</th>
              <th class="px-4 py-2.5 font-medium">环境</th>
              <th class="px-4 py-2.5 font-medium">主机数</th>
              <th class="px-4 py-2.5 font-medium">成功 / 失败</th>
              <th class="px-4 py-2.5 font-medium">状态</th>
              <th class="px-4 py-2.5 font-medium">操作</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-line">
            <tr v-if="batches.length === 0">
              <td colspan="7" class="px-4 py-8 text-center text-ink-subtle">暂无批量部署记录</td>
            </tr>
            <tr v-for="run in batches" :key="run.id" class="hover:bg-surface-hover/60">
              <td class="px-4 py-2.5 font-mono text-ink-subtle">#{{ run.id }}</td>
              <td class="px-4 py-2.5 text-ink-strong">
                {{ run.application }} · <span class="font-mono text-ink-muted">{{ run.release_date }}</span>
              </td>
              <td class="px-4 py-2.5 text-ink-muted">{{ run.environment === 'production' ? '生产' : '模测' }}</td>
              <td class="px-4 py-2.5 text-ink-muted">{{ run.total_hosts }}</td>
              <td class="px-4 py-2.5 text-ink-muted">{{ run.success_count }} / {{ run.failed_count }}</td>
              <td class="px-4 py-2.5">
                <StatusBadge :tone="statusTone(run.status)" :label="`${run.status} · ${run.progress}%`" />
              </td>
              <td class="px-4 py-2.5">
                <button type="button" class="btn btn-secondary btn-sm whitespace-nowrap" @click="viewBatch(run)">
                  查看进度
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  </div>
</template>
