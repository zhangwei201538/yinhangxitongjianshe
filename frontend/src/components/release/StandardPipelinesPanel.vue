<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import PipelineFlow from '@/components/PipelineFlow.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { api } from '@/api/client'
import type {
  ReleaseApproval,
  ReleaseDeploymentRun,
  ReleaseEnvironment,
  ReleaseStandardPipeline,
} from '@/api/releaseTypes'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import { fmtTime } from '@/utils/time'

const props = defineProps<{
  focusApprovalId?: string | number | null
}>()

const appContext = useAppContextStore()
const auth = useAuthStore()
const ui = useUiStore()

const activeTab = ref<'pipelines' | 'approvals'>(props.focusApprovalId ? 'approvals' : 'pipelines')
const approvalsLoaded = ref(false)
const deepLinkError = ref('')
const focusedApprovalId = ref<number | null>(null)
const typeTab = ref<ReleaseEnvironment>('mock_test')
const pipelines = ref<ReleaseStandardPipeline[]>([])
const approvals = ref<ReleaseApproval[]>([])
const deployments = ref<ReleaseDeploymentRun[]>([])
const application = ref(appContext.selectedApp?.code || '')
const releaseDate = ref('')
const version = ref('')
const imageDigest = ref('')
const releaseDates = ref<string[]>([])
const loading = ref(false)
const deployingId = ref<number | null>(null)
const approvingId = ref<number | null>(null)
const currentDeployment = ref<ReleaseDeploymentRun | null>(null)
const approvalFormOpen = ref(false)
const approvalForm = reactive({ title: '', document_content: '' })
let pollTimer: number | undefined

const filteredPipelines = computed(() => pipelines.value.filter((pipeline) => pipeline.pipeline_type === typeTab.value))

const pendingApprovals = computed(() => approvals.value.filter((item) => item.status === 'pending'))

const approvedForSelection = computed(() =>
  approvals.value.some(
    (item) =>
      item.application === application.value.trim() &&
      item.release_date === releaseDate.value &&
      item.status === 'approved',
  ),
)

const latestApprovalForSelection = computed(
  () =>
    approvals.value.find(
      (item) => item.application === application.value.trim() && item.release_date === releaseDate.value,
    ) || null,
)

function templateStages(pipeline: ReleaseStandardPipeline) {
  return pipeline.stages.map((stage) => ({ ...stage, status: 'pending' }))
}

function deploymentTone(status: string): 'success' | 'warning' | 'danger' | 'info' {
  if (status === 'success') return 'success'
  if (status === 'failed' || status === 'partial_failed') return 'danger'
  if (status === 'running') return 'info'
  return 'warning'
}

function approvalTone(status: string): 'success' | 'warning' | 'danger' {
  if (status === 'approved') return 'success'
  if (status === 'rejected') return 'danger'
  return 'warning'
}

function approvalLabel(status: string): string {
  if (status === 'approved') return '已通过'
  if (status === 'rejected') return '已驳回'
  return '待审批'
}

async function loadPipelines(): Promise<void> {
  const data = await api.get<{ items: ReleaseStandardPipeline[] }>('/release-audit/standard-pipelines')
  pipelines.value = data.items
}

function syncFocusedApproval(): void {
  const raw = props.focusApprovalId
  if (raw === null || raw === undefined || String(raw).trim() === '') {
    focusedApprovalId.value = null
    deepLinkError.value = ''
    return
  }
  activeTab.value = 'approvals'
  const rawStr = String(raw).trim()
  const numId = Number(rawStr)
  if (!Number.isInteger(numId) || numId < 1) {
    focusedApprovalId.value = null
    deepLinkError.value = `投产审批单编号无效（approval=${rawStr}）。`
    return
  }
  if (!approvalsLoaded.value) return
  const matched = approvals.value.find((item) => item.id === numId)
  if (matched) {
    focusedApprovalId.value = matched.id
    deepLinkError.value = ''
  } else {
    focusedApprovalId.value = null
    deepLinkError.value = `未找到目标投产审批单（approval=${rawStr}），可能已被处理或编号无效。`
  }
}

async function loadApprovals(): Promise<void> {
  const data = await api.get<{ items: ReleaseApproval[] }>('/release-audit/approvals')
  approvals.value = data.items
  approvalsLoaded.value = true
  syncFocusedApproval()
}

async function loadDeployments(): Promise<void> {
  const data = await api.get<{ items: ReleaseDeploymentRun[] }>('/release-audit/deployment-runs?limit=40')
  deployments.value = data.items
}

async function loadReleaseDates(): Promise<void> {
  const service = application.value.trim()
  if (!service) {
    releaseDates.value = []
    return
  }
  try {
    const data = await api.get<{ items: string[] }>(
      `/release-audit/release-dates?service_name=${encodeURIComponent(service)}`,
    )
    releaseDates.value = data.items
    if (!releaseDate.value || !data.items.includes(releaseDate.value)) {
      releaseDate.value = data.items[0] || releaseDate.value
    }
  } catch {
    // Date hints are optional
  }
}

async function loadAll(): Promise<void> {
  loading.value = true
  try {
    await Promise.all([loadPipelines(), loadApprovals(), loadDeployments()])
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
    try {
      const data = await api.get<{ run: ReleaseDeploymentRun }>(`/release-audit/deployment-runs/${runId}`)
      currentDeployment.value = data.run
      const index = deployments.value.findIndex((item) => item.id === runId)
      if (index >= 0) deployments.value[index] = data.run
      if (data.run.status !== 'running') {
        stopPolling()
        await loadDeployments()
      }
    } catch {
      stopPolling()
    }
  }, 450)
}

async function deployPipeline(pipeline: ReleaseStandardPipeline): Promise<void> {
  if (deployingId.value !== null) return
  if (!application.value.trim() || !releaseDate.value) {
    ui.notify('请先填写应用和投产日期', 'warning')
    return
  }
  const requiresEvidence = pipeline.pipeline_type === 'production' || pipeline.requires_approval
  if (requiresEvidence && (!version.value.trim() || !imageDigest.value.trim())) {
    ui.notify('请先填写与 QA 门禁一致的发布版本和镜像 Digest', 'warning')
    return
  }
  if (pipeline.requires_approval && !approvedForSelection.value) {
    ui.notify('生产流水线需要先完成投产文档审批，请在「投产文档审批」标签提交并由管理员审批通过', 'warning')
    activeTab.value = 'approvals'
    return
  }
  deployingId.value = pipeline.id
  try {
    const data = await api.post<{ run: ReleaseDeploymentRun }>(
      `/release-audit/standard-pipelines/${pipeline.id}/deploy`,
      {
        application: application.value.trim(),
        release_date: releaseDate.value,
        version: version.value.trim(),
        image_digest: imageDigest.value.trim(),
        note: '',
      },
    )
    currentDeployment.value = data.run
    ui.notify(`已触发「${pipeline.name}」部署`, 'success')
    if (data.run.status === 'running') startPolling(data.run.id)
    await loadDeployments()
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  } finally {
    deployingId.value = null
  }
}

async function viewDeployment(run: ReleaseDeploymentRun): Promise<void> {
  try {
    const data = await api.get<{ run: ReleaseDeploymentRun }>(`/release-audit/deployment-runs/${run.id}`)
    currentDeployment.value = data.run
    if (data.run.status === 'running') startPolling(data.run.id)
    document.getElementById('current-deployment')?.scrollIntoView({ behavior: 'smooth', block: 'center' })
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  }
}

async function submitApproval(): Promise<void> {
  if (!application.value.trim() || !releaseDate.value) {
    ui.notify('请先填写应用和投产日期', 'warning')
    return
  }
  if (!approvalForm.title.trim() || !approvalForm.document_content.trim()) {
    ui.notify('请填写投产文档标题和文档内容', 'warning')
    return
  }
  try {
    await api.post('/release-audit/approvals', {
      application: application.value.trim(),
      release_date: releaseDate.value,
      title: approvalForm.title.trim(),
      document_content: approvalForm.document_content,
    })
    ui.notify('投产文档已提交，等待管理员审批', 'success')
    approvalForm.title = ''
    approvalForm.document_content = ''
    approvalFormOpen.value = false
    await loadApprovals()
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  }
}

async function reviewApproval(item: ReleaseApproval, decision: 'approved' | 'rejected'): Promise<void> {
  if (approvingId.value !== null) return
  const comment = window.prompt(decision === 'approved' ? '请输入通过意见（可留空）' : '请输入驳回原因', '')
  if (comment === null) return
  approvingId.value = item.id
  try {
    await api.post(`/release-audit/approvals/${item.id}/review`, { decision, comment })
    ui.notify(`投产文档已${decision === 'approved' ? '通过' : '驳回'}`, 'success')
    await loadApprovals()
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  } finally {
    approvingId.value = null
  }
}

watch(
  () => appContext.selectedApp?.code,
  (code) => {
    if (code) application.value = code
  },
)

watch(
  () => props.focusApprovalId,
  () => {
    syncFocusedApproval()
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
    <div class="surface-card flex flex-wrap items-end justify-between gap-4 p-4">
      <div class="flex flex-wrap items-end gap-4">
        <label class="field-label">
          应用编码
          <input
            v-model="application"
            class="cyber-input w-48 px-3 py-1.5 text-xs tabular-mono"
            placeholder="如 core-ledger"
            maxlength="128"
          />
        </label>
        <label class="field-label">
          投产日期
          <input
            v-model="releaseDate"
            type="date"
            list="standard-release-dates"
            class="cyber-input px-3 py-1.5 text-xs tabular-mono"
          />
          <datalist id="standard-release-dates">
            <option v-for="dateValue in releaseDates" :key="dateValue" :value="dateValue"></option>
          </datalist>
        </label>
        <label class="field-label">
          发布版本
          <input
            id="standard-version"
            v-model="version"
            class="cyber-input w-40 px-3 py-1.5 text-xs tabular-mono"
            maxlength="128"
            placeholder="如 2026.12.25"
          />
        </label>
        <label class="field-label">
          镜像 Digest
          <input
            id="standard-image-digest"
            v-model="imageDigest"
            class="cyber-input w-72 px-3 py-1.5 font-mono text-xs"
            maxlength="160"
            placeholder="sha256:完整不可变摘要"
          />
        </label>
        <div class="flex flex-wrap items-center gap-2 pb-1">
          <StatusBadge
            v-if="latestApprovalForSelection"
            :tone="approvalTone(latestApprovalForSelection.status)"
            :label="`最近审批：${approvalLabel(latestApprovalForSelection.status)}`"
          />
          <StatusBadge v-else tone="neutral" label="尚无投产文档审批" />
          <StatusBadge v-if="approvedForSelection" tone="success" label="具备生产部署审批" />
        </div>
      </div>

      <button type="button" class="btn btn-secondary btn-sm" :disabled="loading" @click="loadAll">
        {{ loading ? '刷新中...' : '刷新' }}
      </button>
    </div>

    <div class="flex flex-wrap items-center justify-between gap-3">
      <div class="result-tabs" role="tablist" aria-label="标准化流水线视图">
        <button
          type="button"
          role="tab"
          class="result-tab"
          :class="{ 'result-tab-active': activeTab === 'pipelines' }"
          :aria-selected="activeTab === 'pipelines'"
          @click="activeTab = 'pipelines'"
        >
          标准化流水线
        </button>
        <button
          type="button"
          role="tab"
          class="result-tab"
          :class="{ 'result-tab-active': activeTab === 'approvals' }"
          :aria-selected="activeTab === 'approvals'"
          @click="activeTab = 'approvals'"
        >
          投产文档审批
          <span
            v-if="pendingApprovals.length"
            class="ml-1 rounded-full bg-brand-600/15 px-1.5 py-0.5 text-[11px] font-semibold text-ink-brand"
          >
            {{ pendingApprovals.length }}
          </span>
        </button>
      </div>
      <span class="text-xs text-ink-subtle"
        >当前应用 / 日期：{{ application || '未填写' }} · {{ releaseDate || '未指定' }}</span
      >
    </div>

    <template v-if="activeTab === 'pipelines'">
      <div class="flex flex-wrap gap-2">
        <button
          type="button"
          class="btn btn-sm"
          :class="typeTab === 'mock_test' ? 'btn-primary' : 'btn-secondary'"
          @click="typeTab = 'mock_test'"
        >
          模测流水线
        </button>
        <button
          type="button"
          class="btn btn-sm"
          :class="typeTab === 'production' ? 'btn-primary' : 'btn-secondary'"
          @click="typeTab = 'production'"
        >
          生产流水线
        </button>
      </div>

      <div v-if="filteredPipelines.length" class="grid gap-4 xl:grid-cols-2">
        <article v-for="pipeline in filteredPipelines" :key="pipeline.id" class="surface-card p-4">
          <div class="flex flex-wrap items-start justify-between gap-3">
            <div class="min-w-0">
              <div class="flex flex-wrap items-center gap-2">
                <h3 class="text-sm font-semibold text-ink-strong">{{ pipeline.name }}</h3>
                <StatusBadge
                  :tone="pipeline.pipeline_type === 'production' ? 'warning' : 'info'"
                  :label="pipeline.pipeline_type === 'production' ? '生产' : '模测'"
                />
                <StatusBadge v-if="pipeline.requires_approval" tone="warning" label="需投产审批" />
              </div>
              <p class="mt-1.5 text-xs leading-6 text-ink-muted">{{ pipeline.description }}</p>
            </div>
            <button
              v-if="auth.isOperator"
              type="button"
              class="btn btn-primary btn-sm"
              :disabled="deployingId === pipeline.id || (pipeline.requires_approval && !approvedForSelection)"
              :title="pipeline.requires_approval && !approvedForSelection ? '需先通过投产文档审批' : ''"
              @click="deployPipeline(pipeline)"
            >
              {{ deployingId === pipeline.id ? '触发中...' : '立即部署' }}
            </button>
          </div>
          <div class="mt-3 border-t border-line pt-3">
            <PipelineFlow :stages="templateStages(pipeline)" compact />
          </div>
        </article>
      </div>
      <div v-else class="surface-card p-8 text-center text-xs text-ink-subtle">
        暂无{{ typeTab === 'production' ? '生产' : '模测' }}标准流水线
      </div>

      <div v-if="currentDeployment" id="current-deployment" class="surface-card p-4">
        <div class="section-header">
          <div>
            <h3 class="section-title">部署进度 · {{ currentDeployment.pipeline_name }} #{{ currentDeployment.id }}</h3>
            <p class="section-caption">
              {{ currentDeployment.application }} · {{ currentDeployment.release_date }} ·
              {{ currentDeployment.requested_by }} · {{ fmtTime(currentDeployment.started_at) }}
            </p>
          </div>
          <StatusBadge
            :tone="deploymentTone(currentDeployment.status)"
            :label="`${currentDeployment.status} · ${currentDeployment.progress}%`"
          />
        </div>
        <div class="mb-3 h-1.5 overflow-hidden rounded-full bg-surface-sunken">
          <div
            class="h-full rounded-full bg-brand-600 transition-all"
            :style="{ width: `${currentDeployment.progress}%` }"
          ></div>
        </div>
        <PipelineFlow :stages="currentDeployment.stages" />
        <details class="mt-3 rounded-control border border-line bg-surface-raised px-3 py-2">
          <summary class="cursor-pointer text-xs text-ink-muted">
            部署日志（{{ currentDeployment.logs.length }}）
          </summary>
          <div class="mt-2 space-y-1 font-mono text-[11px] text-ink-muted">
            <div v-for="(log, index) in currentDeployment.logs" :key="index">{{ log.time }} · {{ log.message }}</div>
          </div>
        </details>
      </div>

      <div class="table-shell">
        <div class="border-b border-line bg-surface-raised px-4 py-2.5">
          <h3 class="text-xs font-semibold text-ink-strong">最近部署记录</h3>
        </div>
        <div class="overflow-x-auto">
          <table class="w-full text-left text-xs">
            <thead class="border-b border-line bg-surface-raised text-[11px] text-ink-muted">
              <tr>
                <th class="px-4 py-2.5">ID</th>
                <th class="px-4 py-2.5">流水线</th>
                <th class="px-4 py-2.5">应用 / 投产日期</th>
                <th class="px-4 py-2.5">执行人</th>
                <th class="px-4 py-2.5">状态</th>
                <th class="px-4 py-2.5">操作</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-line">
              <tr v-if="deployments.length === 0">
                <td colspan="6" class="px-4 py-8 text-center text-ink-subtle">暂无标准化流水线部署记录</td>
              </tr>
              <tr v-for="run in deployments" :key="run.id" class="hover:bg-surface-hover/60">
                <td class="tabular-mono px-4 py-2.5 text-ink-subtle">#{{ run.id }}</td>
                <td class="px-4 py-2.5 text-ink-strong">{{ run.pipeline_name }}</td>
                <td class="px-4 py-2.5 text-ink">
                  {{ run.application }} · <span class="tabular-mono text-ink-subtle">{{ run.release_date }}</span>
                </td>
                <td class="px-4 py-2.5 text-ink-muted">{{ run.requested_by }}</td>
                <td class="px-4 py-2.5">
                  <StatusBadge :tone="deploymentTone(run.status)" :label="`${run.status} · ${run.progress}%`" />
                </td>
                <td class="px-4 py-2.5">
                  <button type="button" class="btn btn-secondary btn-sm" @click="viewDeployment(run)">查看进度</button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </template>

    <template v-else>
      <div class="grid gap-4 xl:grid-cols-[360px_minmax(0,1fr)]">
        <div class="surface-card p-4">
          <div class="section-header">
            <div>
              <h3 class="section-title">提交投产文档审批</h3>
              <p class="section-caption">生产标准化流水线必须先有已通过的审批</p>
            </div>
          </div>
          <div v-if="auth.isOperator" class="space-y-3">
            <button type="button" class="btn btn-primary btn-sm w-full" @click="approvalFormOpen = !approvalFormOpen">
              {{ approvalFormOpen ? '收起提交表单' : '新建投产文档审批' }}
            </button>
            <form v-if="approvalFormOpen" class="space-y-3" @submit.prevent="submitApproval">
              <label class="field-label">
                文档标题
                <input
                  v-model="approvalForm.title"
                  class="cyber-input w-full px-3 py-1.5 text-xs"
                  maxlength="200"
                  placeholder="填写应用版本投产方案标题"
                  required
                />
              </label>
              <label class="field-label">
                投产文档内容
                <textarea
                  v-model="approvalForm.document_content"
                  rows="10"
                  class="cyber-input w-full px-3 py-2 text-xs leading-6"
                  placeholder="填写投产范围、变更窗口、回滚方案、验证与值守安排"
                  required
                ></textarea>
              </label>
              <button type="submit" class="btn btn-primary btn-sm w-full">提交审批</button>
            </form>
          </div>
          <div v-else class="info-callout">当前为只读角色，可查看投产文档审批记录；提交需要 operator 及以上角色。</div>
        </div>

        <div class="space-y-3">
          <div
            v-if="deepLinkError"
            class="rounded-control border border-rose-500/40 bg-rose-50 px-4 py-3 text-xs text-rose-800"
            role="alert"
            data-testid="release-approval-deeplink-error"
          >
            {{ deepLinkError }}
          </div>
          <div v-if="approvals.length === 0" class="surface-card p-8 text-center text-xs text-ink-subtle">
            暂无投产文档审批记录
          </div>
          <article
            v-for="item in approvals"
            :key="item.id"
            class="surface-card p-4"
            :class="{ 'ring-2 ring-rose-600': focusedApprovalId === item.id }"
            :data-testid="focusedApprovalId === item.id ? 'release-approval-target' : undefined"
          >
            <div class="flex flex-wrap items-start justify-between gap-3">
              <div class="min-w-0">
                <div class="flex flex-wrap items-center gap-2">
                  <h4 class="text-sm font-semibold text-ink-strong">{{ item.title }}</h4>
                  <StatusBadge :tone="approvalTone(item.status)" :label="approvalLabel(item.status)" />
                </div>
                <div class="tabular-mono mt-1 text-xs text-ink-subtle">
                  审批 #{{ item.id }} · {{ item.application }} · {{ item.release_date }} · 提交人
                  {{ item.submitted_by }} · {{ fmtTime(item.created_at) }}
                </div>
              </div>
              <div v-if="auth.isAdmin && item.status === 'pending'" class="flex gap-2">
                <button
                  type="button"
                  class="btn btn-primary btn-sm"
                  :disabled="approvingId === item.id"
                  @click="reviewApproval(item, 'approved')"
                >
                  通过
                </button>
                <button
                  type="button"
                  class="btn btn-danger btn-sm"
                  :disabled="approvingId === item.id"
                  @click="reviewApproval(item, 'rejected')"
                >
                  驳回
                </button>
              </div>
            </div>
            <details class="mt-3 rounded-control border border-line bg-surface-raised px-3 py-2">
              <summary class="cursor-pointer text-xs text-ink-muted">查看投产文档</summary>
              <pre class="mt-2 whitespace-pre-wrap break-words font-sans text-xs leading-6 text-ink">{{
                item.document_content
              }}</pre>
            </details>
            <p v-if="item.reviewed_by" class="mt-2 text-xs text-ink-muted">
              审批人 {{ item.reviewed_by }} · {{ fmtTime(item.reviewed_at)
              }}<span v-if="item.review_comment"> · 意见：{{ item.review_comment }}</span>
            </p>
          </article>
        </div>
      </div>
    </template>
  </div>
</template>
