<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import ReleaseAuditResult from '@/components/ReleaseAuditResult.vue'
import { api } from '@/api/client'
import type { ReleasePipeline, ReleaseRun } from '@/api/releaseTypes'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'

const props = defineProps<{
  initialService?: string
  initialPipeline?: string
}>()

const emit = defineEmits<{
  (event: 'open-history'): void
}>()

const appContext = useAppContextStore()
const auth = useAuthStore()
const ui = useUiStore()

const serviceName = ref(props.initialService || appContext.selectedApp?.code || '')
const releaseDate = ref('')
const releaseDates = ref<string[]>([])
const pipelineId = ref(props.initialPipeline || '')
const pipelines = ref<ReleasePipeline[]>([])
const deployDoc = ref('')
const paramDoc = ref('')
const running = ref(false)
const loadingMeta = ref(false)
const run = ref<ReleaseRun | null>(null)

const servicePipelines = computed(() =>
  pipelines.value.filter(
    (p) =>
      p.service_name === serviceName.value.trim() &&
      (!releaseDate.value || !p.release_date || p.release_date === releaseDate.value),
  ),
)

function syncDefaultPipeline(): void {
  const queryPipeline = props.initialPipeline || ''
  if (queryPipeline && servicePipelines.value.some((p) => String(p.id) === queryPipeline)) {
    pipelineId.value = queryPipeline
  } else if (!servicePipelines.value.some((p) => String(p.id) === pipelineId.value)) {
    pipelineId.value = servicePipelines.value.length ? String(servicePipelines.value[0].id) : ''
  }
}

async function loadPipelines(): Promise<void> {
  loadingMeta.value = true
  try {
    const data = await api.get<{ items: ReleasePipeline[] }>('/release-audit/pipelines')
    pipelines.value = data.items
    syncDefaultPipeline()
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  } finally {
    loadingMeta.value = false
  }
}

async function loadReleaseDates(): Promise<void> {
  const svc = serviceName.value.trim()
  if (!svc) {
    releaseDates.value = []
    return
  }
  try {
    const data = await api.get<{ items: string[] }>(
      `/release-audit/release-dates?service_name=${encodeURIComponent(svc)}`,
    )
    releaseDates.value = data.items
    if (releaseDate.value && data.items.length && !data.items.includes(releaseDate.value)) {
      releaseDate.value = ''
    }
    if (!releaseDate.value && data.items.length) {
      releaseDate.value = data.items[0]
    }
    syncDefaultPipeline()
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  }
}

async function runAudit(): Promise<void> {
  if (running.value) return
  if (!serviceName.value.trim()) {
    ui.notify('目标服务/应用编码不能为空', 'warning')
    return
  }
  if (!releaseDate.value) {
    ui.notify('请填写投产日期', 'warning')
    return
  }
  running.value = true
  try {
    const data = await api.post<{ run: ReleaseRun }>(
      '/release-audit/audit',
      {
        service_name: serviceName.value.trim(),
        release_date: releaseDate.value,
        pipeline_id: pipelineId.value ? Number(pipelineId.value) : null,
        deploy_doc: deployDoc.value,
        param_doc: paramDoc.value,
      },
      { timeoutMs: 200000 },
    )
    run.value = data.run
    ui.notify(`发布审核完成：${data.run.verdict}`, data.run.verdict === 'PASS' ? 'success' : 'warning')
    await nextTick()
    const behavior = window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'
    document.getElementById('release-audit-result')?.scrollIntoView({ behavior, block: 'start' })
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  } finally {
    running.value = false
  }
}

watch(
  () => appContext.selectedApp?.code,
  (code) => {
    if (code && !props.initialService) {
      serviceName.value = code
    }
  },
)

watch(
  () => props.initialService,
  (val) => {
    if (val) serviceName.value = val
  },
)

watch(serviceName, () => {
  void loadReleaseDates()
})

watch(releaseDate, () => {
  syncDefaultPipeline()
})

void loadPipelines().then(loadReleaseDates)
</script>

<template>
  <div class="space-y-4">
    <div v-if="!auth.isOperator" class="info-callout text-xs">
      当前账号为只读角色，可查看本页审核规范与结果；执行 AI 红线审核需要具备相应操作权限。
    </div>

    <div class="surface-card space-y-4 p-4">
      <div class="flex flex-wrap items-center justify-between gap-2 border-b border-line pb-3">
        <div>
          <h3 class="text-sm font-semibold text-ink-strong">AI 变更文档与环境资产红线审核</h3>
          <p class="text-xs text-ink-muted">
            按应用编码与投产日期加载对应环境资产，对部署文档与参数文档执行红线 01–06 确定性审核与模型辅助研判。
          </p>
        </div>
        <button type="button" class="btn btn-secondary btn-sm" @click="emit('open-history')">
          查看历史审核记录
        </button>
      </div>

      <form class="space-y-4" @submit.prevent="runAudit">
        <div class="grid gap-3 md:grid-cols-3">
          <label class="field-label">
            目标应用编码 *
            <input
              v-model="serviceName"
              class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono"
              placeholder="如 core-ledger"
              maxlength="128"
              required
            />
          </label>
          <label class="field-label">
            投产日期 *
            <input
              v-model="releaseDate"
              type="date"
              list="release-date-options"
              class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono"
              required
            />
            <datalist id="release-date-options">
              <option v-for="dateValue in releaseDates" :key="dateValue" :value="dateValue"></option>
            </datalist>
          </label>
          <label class="field-label">
            关联发布流水线（可选）
            <select v-model="pipelineId" class="cyber-input w-full px-3 py-1.5 text-xs" :disabled="loadingMeta">
              <option value="">不关联流水线</option>
              <option v-for="pipeline in servicePipelines" :key="pipeline.id" :value="String(pipeline.id)">
                #{{ pipeline.id }} {{ pipeline.commit_id }} · {{ pipeline.branch }}
              </option>
            </select>
          </label>
        </div>

        <div class="grid gap-4 xl:grid-cols-2">
          <label class="doc-editor">
            <span class="flex items-center justify-between gap-2 text-xs text-ink-muted">
              <span>部署文档（域名 / SLB / F5 / ZK / Kafka / NOS / NAS）</span>
              <span class="tabular-mono text-[11px] text-ink-subtle">{{ deployDoc.length }} 字符</span>
            </span>
            <textarea
              v-model="deployDoc"
              rows="12"
              class="cyber-input w-full px-3 py-2 font-mono text-xs"
              placeholder="粘贴部署文档内容，支持 Markdown 表格或 key: value"
            ></textarea>
          </label>
          <label class="doc-editor">
            <span class="flex items-center justify-between gap-2 text-xs text-ink-muted">
              <span>参数文档（CMC / etcd 变更参数）</span>
              <span class="tabular-mono text-[11px] text-ink-subtle">{{ paramDoc.length }} 字符</span>
            </span>
            <textarea
              v-model="paramDoc"
              rows="12"
              class="cyber-input w-full px-3 py-2 font-mono text-xs"
              placeholder="粘贴参数文档内容"
            ></textarea>
          </label>
        </div>

        <div class="action-bar">
          <button type="submit" class="btn btn-primary btn-sm" :disabled="running || !auth.isOperator">
            {{ running ? '审核中，请稍候...' : '开始发布审核' }}
          </button>
          <span class="text-xs text-ink-muted">
            审核结论由确定性红线策略定底线，大模型仅可提升风险等级、不能降低风险结论。
          </span>
        </div>
      </form>
    </div>

    <div v-if="run" id="release-audit-result" class="space-y-4 scroll-mt-24">
      <ReleaseAuditResult :run="run" />
    </div>
  </div>
</template>
