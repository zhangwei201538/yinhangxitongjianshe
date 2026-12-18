<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { api } from '@/api/client'
import PipelineFlow from '@/components/PipelineFlow.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import { fmtTime } from '@/utils/time'
import type {
  ReleaseApproval,
  ReleaseDeploymentRun,
  ReleasePipeline,
  ReleaseRunSummary,
  ReleaseSummary,
} from '@/api/releaseTypes'

const auth = useAuthStore()
const appContext = useAppContextStore()
const ui = useUiStore()

const summary = ref<ReleaseSummary>({ assets: 0, pipelines: 0, knowledge: 0, audits: 0 })
const pipelines = ref<ReleasePipeline[]>([])
const audits = ref<ReleaseRunSummary[]>([])
const approvals = ref<ReleaseApproval[]>([])
const deployments = ref<ReleaseDeploymentRun[]>([])
const selectedPipelineId = ref<number | null>(null)
const loading = ref(false)
const saving = ref(false)
const form = reactive({
  service_name: appContext.selectedApp?.code || '',
  branch: '',
  author: auth.user?.username || '',
  release_date: '',
  commit_msg: '',
  git_diff: '',
})

async function loadSummary(): Promise<void> {
  summary.value = await api.get<ReleaseSummary>('/release-audit/summary')
}

async function loadPipelines(): Promise<void> {
  const data = await api.get<{ items: ReleasePipeline[] }>('/release-audit/pipelines')
  pipelines.value = data.items
  if (!form.release_date && data.items.length) {
    form.release_date = data.items.find((item) => item.release_date)?.release_date || ''
  }
  if (selectedPipelineId.value === null || !data.items.some((item) => item.id === selectedPipelineId.value)) {
    selectedPipelineId.value = data.items[0]?.id ?? null
  }
}

async function loadContext(): Promise<void> {
  const [auditData, deploymentData, approvalData] = await Promise.all([
    api.get<{ items: ReleaseRunSummary[] }>('/release-audit/audits?limit=200'),
    api.get<{ items: ReleaseDeploymentRun[] }>('/release-audit/deployment-runs?limit=100'),
    api.get<{ items: ReleaseApproval[] }>('/release-audit/approvals'),
  ])
  audits.value = auditData.items
  deployments.value = deploymentData.items
  approvals.value = approvalData.items
}

async function loadAll(): Promise<void> {
  loading.value = true
  try {
    await Promise.all([loadSummary(), loadPipelines(), loadContext()])
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  } finally {
    loading.value = false
  }
}

async function createPipeline(): Promise<void> {
  if (saving.value) return
  if (
    !form.service_name.trim() ||
    !form.release_date ||
    !form.branch.trim() ||
    !form.author.trim() ||
    !form.commit_msg.trim()
  ) {
    ui.notify('应用、投产日期、分支、提交人和提交说明均不能为空', 'warning')
    return
  }
  saving.value = true
  try {
    await api.post('/release-audit/pipelines', {
      service_name: form.service_name.trim(),
      release_date: form.release_date,
      branch: form.branch.trim(),
      author: form.author.trim(),
      commit_msg: form.commit_msg.trim(),
      git_diff: form.git_diff,
    })
    ui.notify('已记录旧版发布流水线提交信息', 'success')
    await Promise.all([loadPipelines(), loadSummary(), loadContext()])
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  } finally {
    saving.value = false
  }
}

const selectedPipeline = computed(
  () => pipelines.value.find((item) => item.id === selectedPipelineId.value) ?? pipelines.value[0] ?? null,
)

const visualStages = computed(() => {
  const pipeline = selectedPipeline.value
  if (!pipeline) return []
  const latestAudit = audits.value.find((item) => item.pipeline_id === pipeline.id)
  const approval = approvals.value.find(
    (item) => item.application === pipeline.service_name && item.release_date === pipeline.release_date,
  )
  const deployment = deployments.value.find(
    (item) =>
      item.pipeline_type === 'production' &&
      item.application === pipeline.service_name &&
      item.release_date === pipeline.release_date,
  )
  const auditStatus = latestAudit
    ? latestAudit.verdict === 'PASS'
      ? 'success'
      : latestAudit.verdict === 'WARN'
        ? 'warning'
        : 'danger'
    : 'pending'
  const approvalStatus = approval
    ? approval.status === 'approved'
      ? 'success'
      : approval.status === 'rejected'
        ? 'danger'
        : 'warning'
    : 'pending'
  const deploymentStatus = deployment
    ? deployment.status === 'success'
      ? 'success'
      : deployment.status === 'failed'
        ? 'danger'
        : 'running'
    : 'pending'
  return [
    { key: 'commit', name: 'Git 提交', description: pipeline.commit_id, status: 'success' },
    { key: 'build', name: '构建打包', description: pipeline.branch, status: 'success' },
    {
      key: 'test_deploy',
      name: '测试环境部署',
      description: pipeline.paas_status,
      status: pipeline.paas_status.includes('SUCCESS') ? 'success' : 'running',
    },
    {
      key: 'audit',
      name: '发布审核',
      description: latestAudit ? `${latestAudit.verdict} · #${latestAudit.id}` : '尚未审核',
      status: auditStatus,
    },
    {
      key: 'approval',
      name: '投产审批',
      description: approval ? approval.status : '尚未提交',
      status: approvalStatus,
    },
    {
      key: 'production',
      name: '生产部署',
      description: deployment ? deployment.status : '尚未部署',
      status: deploymentStatus,
    },
  ]
})

watch(
  () => appContext.selectedApp?.code,
  (code) => {
    if (code) form.service_name = code
  },
)

void loadAll()
</script>

<template>
  <div class="space-y-4">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <div class="text-xs text-ink-muted">以只读/记录方式查看旧版 Git / PaaS 发布流水线。</div>
      <button type="button" class="btn btn-secondary btn-sm" :disabled="loading" @click="loadAll">
        {{ loading ? '刷新中...' : '刷新数据' }}
      </button>
    </div>

    <div class="bank-kpi-strip">
      <div class="bank-kpi-cell">
        <div class="bank-kpi-label">纳管发布环境资产</div>
        <div class="bank-kpi-value tabular-mono">{{ summary.assets }}</div>
      </div>
      <div class="bank-kpi-cell">
        <div class="bank-kpi-label">流水线记录</div>
        <div class="bank-kpi-value tabular-mono">{{ summary.pipelines }}</div>
      </div>
      <div class="bank-kpi-cell">
        <div class="bank-kpi-label">发布规范条目</div>
        <div class="bank-kpi-value tabular-mono">{{ summary.knowledge }}</div>
      </div>
      <div class="bank-kpi-cell">
        <div class="bank-kpi-label">累计发布审核</div>
        <div class="bank-kpi-value tabular-mono">{{ summary.audits }}</div>
      </div>
    </div>

    <div v-if="selectedPipeline" class="surface-card p-4">
      <div class="section-header">
        <div>
          <h3 class="section-title">流水线视图 · {{ selectedPipeline.commit_id }}</h3>
          <p class="section-caption">
            {{ selectedPipeline.service_name }} · 投产日期 {{ selectedPipeline.release_date || '未指定' }} ·
            {{ selectedPipeline.branch }}
          </p>
        </div>
        <StatusBadge tone="info" :label="selectedPipeline.paas_status" />
      </div>
      <PipelineFlow :stages="visualStages" />
      <details class="mt-4 rounded-control border border-line bg-surface-raised px-3 py-2">
        <summary class="cursor-pointer text-xs text-ink-muted">查看提交说明与 Git Diff</summary>
        <p class="mt-2 text-xs leading-5 text-ink">{{ selectedPipeline.commit_msg }}</p>
        <pre class="code-block mt-2 max-h-56 text-[11px]">{{ selectedPipeline.git_diff || '无 Diff 内容' }}</pre>
      </details>
    </div>

    <div v-if="auth.isOperator" class="surface-card p-4">
      <div class="section-header">
        <div>
          <h3 class="section-title">记录旧版 Git / PaaS 流水线</h3>
          <p class="section-caption">仅记录提交信息与 Diff，供审核与迁移过渡期参考</p>
        </div>
      </div>
      <form class="space-y-3" @submit.prevent="createPipeline">
        <div class="grid gap-3 md:grid-cols-5">
          <label class="text-xs text-ink-muted">
            应用
            <input
              v-model="form.service_name"
              class="cyber-input mt-1 w-full px-3 py-1.5 text-xs"
              placeholder="应用编码"
              maxlength="128"
              required
            />
          </label>
          <label class="text-xs text-ink-muted">
            投产日期
            <input
              v-model="form.release_date"
              type="date"
              class="cyber-input mt-1 w-full px-3 py-1.5 text-xs"
              required
            />
          </label>
          <label class="text-xs text-ink-muted">
            分支
            <input
              v-model="form.branch"
              class="cyber-input mt-1 w-full px-3 py-1.5 text-xs"
              placeholder="如 release/v1.0"
              maxlength="128"
              required
            />
          </label>
          <label class="text-xs text-ink-muted">
            提交人
            <input
              v-model="form.author"
              class="cyber-input mt-1 w-full px-3 py-1.5 text-xs"
              placeholder="用户名"
              maxlength="128"
              required
            />
          </label>
          <label class="text-xs text-ink-muted">
            提交说明
            <input
              v-model="form.commit_msg"
              class="cyber-input mt-1 w-full px-3 py-1.5 text-xs"
              placeholder="变更说明"
              maxlength="500"
              required
            />
          </label>
        </div>
        <label class="block text-xs text-ink-muted">
          Git Diff（仅作审核参考）
          <textarea
            v-model="form.git_diff"
            rows="4"
            class="cyber-input mt-1 w-full px-3 py-2 font-mono text-xs"
            maxlength="200000"
          ></textarea>
        </label>
        <button type="submit" class="btn btn-primary btn-sm" :disabled="saving">
          {{ saving ? '写入中...' : '记录提交' }}
        </button>
      </form>
    </div>

    <div class="table-shell">
      <div class="overflow-x-auto">
        <table class="w-full text-left text-xs">
          <thead class="border-b border-line bg-surface-raised text-[11px] text-ink-muted">
            <tr>
              <th class="px-4 py-2.5">ID</th>
              <th class="px-4 py-2.5">Commit</th>
              <th class="px-4 py-2.5">应用 / 投产日期 / 分支</th>
              <th class="px-4 py-2.5">提交说明</th>
              <th class="px-4 py-2.5">PaaS 状态</th>
              <th class="px-4 py-2.5">记录时间</th>
              <th class="px-4 py-2.5">操作</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-line">
            <tr v-if="pipelines.length === 0">
              <td colspan="7" class="px-4 py-10 text-center text-ink-subtle">暂无流水线记录</td>
            </tr>
            <tr
              v-for="pipeline in pipelines"
              :key="pipeline.id"
              class="cursor-pointer hover:bg-surface-hover/60"
              :class="selectedPipeline?.id === pipeline.id ? 'bg-brand-50/40 dark:bg-brand-950/20' : ''"
              @click="selectedPipelineId = pipeline.id"
            >
              <td class="px-4 py-2.5 font-mono text-ink-subtle">#{{ pipeline.id }}</td>
              <td class="px-4 py-2.5 font-mono text-ink-brand">{{ pipeline.commit_id }}</td>
              <td class="px-4 py-2.5">
                <span class="text-ink-strong">{{ pipeline.service_name }}</span>
                <span class="ml-1 font-mono text-[11px] text-ink-subtle">{{ pipeline.release_date || '未指定' }}</span>
                <div class="mt-0.5 text-[11px] text-ink-subtle">{{ pipeline.branch }}</div>
              </td>
              <td class="max-w-md break-words px-4 py-2.5 text-ink">{{ pipeline.commit_msg }}</td>
              <td class="px-4 py-2.5"><StatusBadge tone="success" :label="pipeline.paas_status" /></td>
              <td class="whitespace-nowrap px-4 py-2.5 font-mono text-ink-muted">{{ fmtTime(pipeline.created_at) }}</td>
              <td class="px-4 py-2.5">
                <RouterLink
                  :to="{
                    path: '/dev-release',
                    query: {
                      tab: 'diff',
                      mode: 'ai-audit',
                      service: pipeline.service_name,
                      pipeline: String(pipeline.id),
                    },
                  }"
                  class="btn btn-secondary btn-sm whitespace-nowrap"
                  @click.stop
                >
                  去审核
                </RouterLink>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  </div>
</template>
