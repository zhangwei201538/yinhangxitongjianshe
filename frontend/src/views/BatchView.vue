<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref } from 'vue'
import DualControlModal, { type DualControlConfirmPayload } from '@/components/DualControlModal.vue'
import { api, ApiError } from '@/api/client'
import { useLatestRequest, usePolling } from '@/composables/usePolling'
import { useAuthStore } from '@/stores/auth'
import { useCmdbStore } from '@/stores/cmdb'
import { useUiStore } from '@/stores/ui'
import { backoffDelay, DETAIL_POLL_TIMEOUT_MS, isDeadlineExceeded, isTerminalStatus } from '@/utils/batchPolling'
import { canExecOn, statusBadgeClass, statusLabel } from '@/utils/display'
import { fmtTime } from '@/utils/time'
import type { BatchJob, BatchJobDetail } from '@/api/types'

const auth = useAuthStore()
const cmdb = useCmdbStore()
const ui = useUiStore()

const batchForm = reactive({
  name: '',
  execution_type: 'command',
  command: '',
  target_asset_ids: [] as number[],
  change_ticket: '',
})
const formError = ref('')
const submitting = ref(false)
const dualControlOpen = ref(false)

const dualControlResourceId = computed(() =>
  batchForm.target_asset_ids
    .map((id) => cmdb.allAssets.find((asset) => asset.id === id)?.hostname || String(id))
    .join(','),
)

const jobs = ref<BatchJob[]>([])
const jobsLoading = ref(false)
const selectedDetail = ref<BatchJobDetail | null>(null)
const jobsError = ref('')
const jobsLatest = useLatestRequest()

// 主机选择区过滤：关键词 + 分组
const targetSearch = ref('')
const targetGroupFilter = ref('ALL')
const targetGroups = computed(() => cmdb.meta.groups)
const visibleTargets = computed(() => {
  const keyword = targetSearch.value.trim().toLowerCase()
  return cmdb.allAssets.filter((asset) => {
    if (targetGroupFilter.value !== 'ALL' && asset.group_name !== targetGroupFilter.value) return false
    if (!keyword) return true
    return (
      asset.hostname.toLowerCase().includes(keyword) ||
      asset.ip.toLowerCase().includes(keyword) ||
      asset.group_name.toLowerCase().includes(keyword)
    )
  })
})

// 仅看失败主机
const failedOnly = ref(false)
const visibleResults = computed(() => {
  const results = selectedDetail.value?.results ?? []
  if (!failedOnly.value) return results
  return results.filter((result) => result.status !== 'success' || result.exit_code !== 0)
})

const presets = [
  { label: '系统负载 (uptime)', cmd: 'uptime' },
  { label: '磁盘空间 (df -h)', cmd: 'df -h' },
  { label: '内存水位 (free -m)', cmd: 'free -m' },
  { label: '内核版本 (uname -a)', cmd: 'uname -a' },
  { label: '核心服务状态', cmd: 'systemctl status' },
]

let detailTimer: number | null = null
let detailJobId: number | null = null
let detailDeadline = 0
let detailAttempt = 0
let disposed = false

async function loadJobs(): Promise<void> {
  const token = jobsLatest.begin()
  jobsLoading.value = true
  try {
    const rows = await api.get<BatchJob[]>('/batch/jobs')
    if (!jobsLatest.isCurrent(token)) return
    jobs.value = rows
    jobsError.value = ''
    if (!selectedDetail.value && rows.length > 0) void selectJob(rows[0].id)
  } catch (error) {
    if (jobsLatest.isCurrent(token)) jobsError.value = (error as Error).message
  } finally {
    if (jobsLatest.isCurrent(token)) jobsLoading.value = false
  }
}

usePolling(() => loadJobs(), 10000)

function stopDetailPolling(): void {
  if (detailTimer !== null) {
    window.clearTimeout(detailTimer)
    detailTimer = null
  }
  detailJobId = null
}

function scheduleDetail(delay: number): void {
  if (disposed || detailJobId === null) return
  if (detailTimer !== null) window.clearTimeout(detailTimer)
  detailTimer = window.setTimeout(() => void pollDetail(), delay)
}

async function pollDetail(): Promise<void> {
  detailTimer = null
  if (disposed || detailJobId === null) return
  if (document.hidden) {
    scheduleDetail(1000)
    return
  }
  if (isDeadlineExceeded(detailDeadline)) {
    stopDetailPolling()
    ui.notify('批量任务状态轮询已超时（5 分钟），请稍后手动刷新', 'info')
    return
  }
  const jobId = detailJobId
  try {
    const detail = await api.get<BatchJobDetail>(`/batch/jobs/${jobId}`)
    if (detailJobId !== jobId) return
    selectedDetail.value = detail
    if (isTerminalStatus(detail.status)) {
      stopDetailPolling()
      await loadJobs()
      return
    }
  } catch {
    // Transient errors are retried with backoff until the deadline.
  }
  detailAttempt += 1
  scheduleDetail(backoffDelay(detailAttempt))
}

async function selectJob(jobId: number): Promise<void> {
  // 慢响应竞态防护：记录本次请求的选中 ID，回包时校验仍是当前选中任务才落盘。
  const requestedId = jobId
  stopDetailPolling()
  detailJobId = jobId
  detailDeadline = Date.now() + DETAIL_POLL_TIMEOUT_MS
  detailAttempt = 0
  try {
    const detail = await api.get<BatchJobDetail>(`/batch/jobs/${jobId}`)
    if (disposed || detailJobId !== requestedId) return
    selectedDetail.value = detail
    if (!isTerminalStatus(detail.status)) scheduleDetail(backoffDelay(0))
  } catch (error) {
    if (detailJobId === requestedId && !disposed) ui.notify((error as Error).message, 'error')
  }
}

function selectAllOnlineTargets(): void {
  // 只允许“全选当前筛选可见”的主机；筛选结果为空时绝不能回退到全量资产，
  // 否则一个无匹配的过滤条件会静默选中整个集群。
  if (visibleTargets.value.length === 0) {
    batchForm.target_asset_ids = []
    ui.notify('当前筛选条件下没有可执行主机', 'info')
    return
  }
  const executable = visibleTargets.value.filter(
    (asset) => asset.status !== 'offline' && canExecOn(asset, auth.isOperator, auth.isAdmin),
  )
  if (executable.length === 0) {
    batchForm.target_asset_ids = []
    ui.notify('当前筛选可见主机中没有可执行的在线主机（离线或无权限）', 'info')
    return
  }
  batchForm.target_asset_ids = executable.map((asset) => asset.id)
}

function toggleTarget(id: number): void {
  const index = batchForm.target_asset_ids.indexOf(id)
  if (index >= 0) batchForm.target_asset_ids.splice(index, 1)
  else batchForm.target_asset_ids.push(id)
}

/** 回填表单：重跑整批或仅失败主机。 */
function rerunJob(job: BatchJob, onlyFailedHosts = false): void {
  if (onlyFailedHosts) {
    void (async () => {
      try {
        const detail = await api.get<BatchJobDetail>(`/batch/jobs/${job.id}`)
        const failedIds = detail.results
          .filter((result) => result.status !== 'success' || result.exit_code !== 0)
          .map((result) => result.asset_id)
          .filter(
            (id): id is number =>
              id !== null &&
              canExecOn(
                cmdb.allAssets.find((asset) => asset.id === id) ?? { auth_type: 'password' },
                auth.isOperator,
                auth.isAdmin,
              ),
          )
        if (failedIds.length === 0) {
          ui.notify('该任务没有可重试的失败主机', 'info')
          return
        }
        batchForm.target_asset_ids = failedIds
      } catch (error) {
        ui.notify((error as Error).message, 'error')
        return
      }
      fillFormFromJob(job)
    })()
    return
  }
  batchForm.target_asset_ids = job.target_asset_ids.filter((id) =>
    canExecOn(
      cmdb.allAssets.find((asset) => asset.id === id) ?? { auth_type: 'password' },
      auth.isOperator,
      auth.isAdmin,
    ),
  )
  fillFormFromJob(job)
}

function fillFormFromJob(job: BatchJob): void {
  const baseName = job.name.replace(/\s*\(重跑\)\s*$/, '')
  batchForm.name = `${baseName} (重跑)`
  batchForm.execution_type = job.execution_type
  batchForm.command = job.command
  formError.value = ''
  window.scrollTo({ top: 0, behavior: 'smooth' })
  ui.notify('已回填任务配置，确认后重新下发', 'info')
}

function extractErrorCode(error: unknown): string {
  if (!(error instanceof ApiError) || !error.detail || typeof error.detail !== 'object') return ''
  const code = (error.detail as Record<string, unknown>).code
  return typeof code === 'string' ? code.trim() : ''
}

function isProdGateBlockCode(code: string): boolean {
  return (
    code === 'CHANGE_TICKET_REQUIRED' ||
    code.startsWith('ITSM_CHANGE_') ||
    code === 'PAM_JIT_GRANT_REQUIRED' ||
    code === 'CHANGE_FREEZE_EXEMPTION_REQUIRED'
  )
}

function buildBatchPayload(confirm: boolean, dualControlToken?: string): Record<string, unknown> {
  const ticket = batchForm.change_ticket.trim()
  const payload: Record<string, unknown> = {
    name: batchForm.name.trim() || '批量命令下发',
    execution_type: batchForm.execution_type,
    command: batchForm.command.trim(),
    target_asset_ids: [...batchForm.target_asset_ids],
    confirm,
  }
  if (ticket) payload.change_ticket = ticket
  if (dualControlToken) payload.dual_control_token = dualControlToken
  return payload
}

async function finishJobSubmission(job: BatchJob): Promise<void> {
  dualControlOpen.value = false
  ui.notify(`批量任务 #${job.id} 已下发 (${job.runner ?? 'async_pool'})`, 'success')
  await loadJobs()
  await selectJob(job.id)
}

function handleBatchError(error: unknown): boolean {
  const code = extractErrorCode(error)
  if (isProdGateBlockCode(code)) {
    const message = (error as Error).message
    formError.value = message
    ui.notify(message, 'error')
    return true
  }
  if (code === 'DUAL_CONTROL_REQUIRED') {
    dualControlOpen.value = true
    return true
  }
  if (code === 'INVALID_DUAL_CONTROL_TOKEN') {
    const message = (error as Error).message
    formError.value = message
    ui.notify(message, 'error')
    dualControlOpen.value = true
    return true
  }
  if (code === 'DUAL_CONTROL_UNAVAILABLE') {
    const message = (error as Error).message || '双人复核服务暂不可用，请稍后重试'
    dualControlOpen.value = false
    formError.value = message
    ui.notify(message, 'error')
    return true
  }
  return false
}

async function onDualControlConfirmed(payload: DualControlConfirmPayload): Promise<void> {
  const token = payload.approvalToken?.trim()
  if (!token) {
    formError.value = '未获取到双人复核一次性令牌，请重试'
    ui.notify(formError.value, 'error')
    return
  }
  if (submitting.value) return
  submitting.value = true
  formError.value = ''
  try {
    const job = await api.post<BatchJob>('/batch/jobs', buildBatchPayload(true, token))
    await finishJobSubmission(job)
  } catch (error) {
    if (!handleBatchError(error)) {
      dualControlOpen.value = false
      const message = (error as Error).message
      formError.value = message
      ui.notify(message, 'error')
    }
  } finally {
    submitting.value = false
  }
}

function onDualControlCancelled(): void {
  dualControlOpen.value = false
}

async function submit(): Promise<void> {
  formError.value = ''
  if (batchForm.target_asset_ids.length === 0) {
    formError.value = '请至少选择一台可用目标服务器'
    return
  }
  if (!batchForm.command.trim()) {
    formError.value = '请输入要执行的命令或脚本'
    return
  }
  if (submitting.value || dualControlOpen.value) return
  submitting.value = true
  try {
    let job: BatchJob
    try {
      job = await api.post<BatchJob>('/batch/jobs', buildBatchPayload(false))
    } catch (error) {
      if (handleBatchError(error)) return
      if (error instanceof ApiError && error.status === 409) {
        const ok = await ui.confirmDialog({
          title: '高危命令二次确认',
          message: `${error.message}\n\n确认仍要在选中的 ${batchForm.target_asset_ids.length} 台服务器上执行以下指令吗？`,
          code: batchForm.command,
          confirmText: '我已知晓风险，确认执行',
          danger: true,
        })
        if (!ok) return
        try {
          job = await api.post<BatchJob>('/batch/jobs', buildBatchPayload(true))
        } catch (confirmError) {
          if (handleBatchError(confirmError)) return
          throw confirmError
        }
      } else {
        throw error
      }
    }
    await finishJobSubmission(job)
  } catch (error) {
    const message = (error as Error).message
    formError.value = message
    ui.notify(message, 'error')
  } finally {
    submitting.value = false
  }
}

void cmdb.loadAllAssets()
// Direct navigation to /batch bypasses the layout's store warm-up; without
// this the group filter would stay empty until another page fetched metadata.
void cmdb.loadMeta()

onBeforeUnmount(() => {
  disposed = true
  stopDetailPolling()
})
</script>

<template>
  <section class="grid grid-cols-1 gap-5 p-4 sm:p-6 lg:grid-cols-12">
    <div class="space-y-4 lg:col-span-5">
      <div v-if="auth.isOperator" class="surface-card space-y-3 rounded-card p-5">
        <h3 class="text-sm font-semibold text-ink-strong">批量命令 / 脚本异步下发</h3>
        <input
          v-model="batchForm.name"
          class="cyber-input w-full rounded-control px-3 py-2 text-xs"
          placeholder="任务名称"
          aria-label="批量任务名称"
        />
        <input
          v-model="batchForm.change_ticket"
          maxlength="64"
          class="cyber-input w-full rounded-control px-3 py-2 font-mono text-xs"
          placeholder="ITSM 变更单号（生产目标必填，可留空）"
          aria-label="ITSM 变更单号"
          data-testid="batch-change-ticket-input"
        />
        <div>
          <div class="mb-1.5 flex flex-wrap items-center justify-between gap-2 text-xs text-ink-muted">
            <span>选择目标集群节点 (已选 {{ batchForm.target_asset_ids.length }} 台)</span>
            <div class="space-x-2">
              <button type="button" class="text-ink-brand hover:underline" @click="selectAllOnlineTargets">
                全选当前可见
              </button>
              <button type="button" class="text-ink-subtle hover:underline" @click="batchForm.target_asset_ids = []">
                清空
              </button>
            </div>
          </div>
          <div class="mb-1.5 flex flex-wrap gap-2">
            <input
              v-model="targetSearch"
              class="cyber-input w-40 rounded-control px-2.5 py-1 text-xs"
              placeholder="搜索主机 / IP..."
              aria-label="搜索目标主机"
            />
            <select
              v-model="targetGroupFilter"
              class="cyber-input rounded-control px-2 py-1 text-xs"
              aria-label="按分组过滤主机"
            >
              <option value="ALL">全部分组</option>
              <option v-for="group in targetGroups" :key="group" :value="group">{{ group }}</option>
            </select>
          </div>
          <div class="max-h-44 space-y-1 overflow-y-auto rounded-control border border-line bg-surface-raised p-2">
            <div v-if="visibleTargets.length === 0" class="py-4 text-center text-xs text-ink-muted">没有匹配的主机</div>
            <label
              v-for="asset in visibleTargets"
              :key="asset.id"
              class="flex items-center justify-between rounded-control px-2 py-1 text-xs"
              :class="
                canExecOn(asset, auth.isOperator, auth.isAdmin)
                  ? 'cursor-pointer hover:bg-surface-hover'
                  : 'cursor-not-allowed opacity-45'
              "
            >
              <div class="flex min-w-0 items-center gap-2">
                <input
                  type="checkbox"
                  :disabled="!canExecOn(asset, auth.isOperator, auth.isAdmin)"
                  :checked="batchForm.target_asset_ids.includes(asset.id)"
                  @change="toggleTarget(asset.id)"
                />
                <span class="truncate text-ink-strong">{{ asset.hostname }}</span>
                <span class="shrink-0 font-mono text-ink-muted">{{ asset.ip }}</span>
                <span v-if="asset.auth_type === 'local'" class="status-badge status-badge-warning shrink-0">local</span>
              </div>
              <span class="shrink-0" :class="statusBadgeClass(asset.status)">{{ statusLabel(asset.status) }}</span>
            </label>
          </div>
        </div>
        <div class="flex flex-wrap gap-1.5">
          <button
            v-for="preset in presets"
            :key="preset.label"
            type="button"
            class="btn btn-secondary btn-sm"
            @click="batchForm.command = preset.cmd"
          >
            {{ preset.label }}
          </button>
        </div>
        <textarea
          v-model="batchForm.command"
          rows="4"
          class="cyber-input w-full rounded-control p-3 font-mono text-xs"
          placeholder="输入 Shell 命令或批量脚本 (已启用高危命令防火墙)..."
          aria-label="批量命令"
          :aria-invalid="Boolean(formError)"
          :aria-describedby="formError ? 'batch-form-error' : undefined"
        ></textarea>
        <p
          v-if="formError"
          id="batch-form-error"
          role="alert"
          class="rounded-control border border-status-danger/40 bg-rose-500/10 px-3 py-2 text-status-danger"
        >
          {{ formError }}
        </p>
        <button
          type="button"
          class="btn btn-primary w-full py-2.5 text-xs font-semibold"
          :disabled="submitting || dualControlOpen"
          @click="submit"
        >
          {{ submitting ? '正在下发并轮询状态...' : '立即下发批量运维任务' }}
        </button>
      </div>

      <div class="surface-card space-y-2 rounded-card p-4">
        <h3 class="text-xs font-semibold uppercase text-ink-muted">历史执行审计记录</h3>
        <div
          v-if="jobsError"
          role="alert"
          class="rounded-control border border-status-danger/40 bg-rose-500/10 px-3 py-2 text-xs text-status-danger"
        >
          {{ jobsError }}
        </div>
        <div class="max-h-60 space-y-1.5 overflow-y-auto">
          <div v-if="jobsLoading && jobs.length === 0" class="animate-pulse py-6 text-center text-xs text-ink-muted">
            正在加载任务记录...
          </div>
          <div v-else-if="jobs.length === 0" class="py-6 text-center text-xs text-ink-muted">暂无批量任务记录</div>
          <button
            v-for="job in jobs"
            :key="job.id"
            type="button"
            class="w-full rounded-card border p-2.5 text-left text-xs transition"
            :class="
              selectedDetail?.id === job.id ? 'border-brand-600 bg-brand-600/10' : 'border-line hover:bg-surface-hover'
            "
            @click="selectJob(job.id)"
          >
            <div class="flex items-center justify-between gap-2">
              <span class="font-medium text-ink-strong">#{{ job.id }} {{ job.name }}</span>
              <span :class="statusBadgeClass(job.status)">{{ statusLabel(job.status) }}</span>
            </div>
            <div class="mt-1 flex justify-between text-[11px] text-ink-muted">
              <span>成功 {{ job.success_count }}/{{ job.total_targets }} · {{ job.duration_ms }}ms</span>
              <span>{{ job.operator }}</span>
            </div>
            <div v-if="job.created_at" class="mt-0.5 text-[10px] text-ink-subtle">
              创建于 {{ fmtTime(job.created_at) }}
            </div>
          </button>
        </div>
      </div>
    </div>

    <div class="surface-card flex flex-col rounded-card p-5 lg:col-span-7">
      <div class="mb-3 flex flex-wrap items-center justify-between gap-2 border-b border-line pb-2">
        <div class="min-w-0">
          <h3 class="text-sm font-semibold text-ink-strong">
            {{ selectedDetail ? `任务 #${selectedDetail.id} · ${selectedDetail.name}` : '任务执行结果审计面板' }}
          </h3>
          <div v-if="selectedDetail" class="mt-0.5 font-mono text-xs text-ink-muted">
            $ {{ selectedDetail.command }}
          </div>
          <div v-if="selectedDetail?.created_at" class="mt-0.5 text-[11px] text-ink-subtle">
            创建于 {{ fmtTime(selectedDetail.created_at) }}
            <template v-if="selectedDetail.finished_at"> · 完成于 {{ fmtTime(selectedDetail.finished_at) }}</template>
          </div>
        </div>
        <div class="flex flex-wrap items-center gap-1.5">
          <button
            v-if="auth.isOperator && selectedDetail"
            type="button"
            class="btn btn-secondary btn-sm"
            @click="rerunJob(selectedDetail, false)"
          >
            重跑全部
          </button>
          <button
            v-if="auth.isOperator && selectedDetail"
            type="button"
            class="btn btn-secondary btn-sm"
            @click="rerunJob(selectedDetail, true)"
          >
            仅重试失败主机
          </button>
          <span v-if="selectedDetail" :class="statusBadgeClass(selectedDetail.status)">
            {{ statusLabel(selectedDetail.status) }} ({{ selectedDetail.duration_ms }}ms)
          </span>
        </div>
      </div>

      <div v-if="selectedDetail" class="max-h-[600px] space-y-3 overflow-y-auto">
        <label class="flex cursor-pointer items-center gap-2 text-xs text-ink-muted">
          <input v-model="failedOnly" type="checkbox" />
          仅看失败主机
          <span v-if="failedOnly">({{ visibleResults.length }} / {{ selectedDetail.results.length }})</span>
        </label>
        <div
          v-for="result in visibleResults"
          :key="result.id"
          class="rounded-card border border-line bg-surface-raised p-3"
        >
          <div class="mb-1.5 flex items-center justify-between text-xs">
            <span class="font-semibold text-ink-strong">
              {{ result.hostname }} <span class="font-mono text-ink-muted">({{ result.ip }})</span>
            </span>
            <div class="flex items-center gap-2">
              <span class="text-ink-subtle">{{ result.duration_ms }}ms</span>
              <span :class="statusBadgeClass(result.status)"> exit={{ result.exit_code }} </span>
            </div>
          </div>
          <pre v-if="result.stdout" class="code-block overflow-x-auto whitespace-pre-wrap break-all text-xs text-ink">{{
            result.stdout
          }}</pre>
          <pre
            v-if="result.stderr"
            class="code-block mt-1 overflow-x-auto whitespace-pre-wrap break-all text-xs text-status-danger"
            >{{ result.stderr }}</pre>
        </div>
        <div v-if="visibleResults.length === 0" class="py-10 text-center text-xs text-ink-muted">
          {{ failedOnly ? '该任务没有失败主机' : '任务已下发，正在等待节点执行回显...' }}
        </div>
      </div>
      <div v-else class="flex flex-1 items-center justify-center py-16 text-xs text-ink-muted">
        选择左侧批量任务或下发新命令查看节点级执行回显
      </div>
    </div>
    <DualControlModal
      :open="dualControlOpen"
      title="批量高危命令双人复核"
      :description="`目标主机 ${dualControlResourceId} 执行高危批量命令前需第二复核人核验并签发一次性令牌。`"
      :applicant="auth.user?.username || ''"
      action="batch.execute.high_risk"
      :resource-id="dualControlResourceId"
      :default-change-request-id="batchForm.change_ticket.trim()"
      :use-backend-token="true"
      @cancel="onDualControlCancelled"
      @confirm="onDualControlConfirmed"
    />
  </section>
</template>
