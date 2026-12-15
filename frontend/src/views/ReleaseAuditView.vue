<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import ReleaseAuditResult from '@/components/ReleaseAuditResult.vue'
import PageHeader from '@/components/PageHeader.vue'
import { api } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import type { ReleasePipeline, ReleaseRun } from '@/api/releaseTypes'

const route = useRoute()
const auth = useAuthStore()
const ui = useUiStore()

const serviceName = ref(typeof route.query.service === 'string' && route.query.service ? route.query.service : 'payment-core')
const releaseDate = ref(typeof route.query.release_date === 'string' ? route.query.release_date : '')
const releaseDates = ref<string[]>([])
const pipelineId = ref('')
const pipelines = ref<ReleasePipeline[]>([])
const deployDoc = ref('')
const paramDoc = ref('')
const running = ref(false)
const loadingMeta = ref(false)
const run = ref<ReleaseRun | null>(null)

const servicePipelines = computed(() =>
  pipelines.value.filter(
    (p) =>
      p.service_name === serviceName.value.trim()
      && (!releaseDate.value || !p.release_date || p.release_date === releaseDate.value),
  ),
)

async function syncDefaultPipeline(): Promise<void> {
  const queryPipeline = typeof route.query.pipeline === 'string' ? route.query.pipeline : ''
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
    await syncDefaultPipeline()
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  } finally {
    loadingMeta.value = false
  }
}

async function loadReleaseDates(): Promise<void> {
  try {
    const data = await api.get<{ items: string[] }>(
      `/release-audit/release-dates?service_name=${encodeURIComponent(serviceName.value.trim())}`,
    )
    releaseDates.value = data.items
    if (releaseDate.value && data.items.length && !data.items.includes(releaseDate.value)) {
      releaseDate.value = ''
    }
    if (!releaseDate.value && data.items.length) {
      releaseDate.value = data.items[0]
    }
    await syncDefaultPipeline()
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  }
}

async function loadSampleDocs(): Promise<void> {
  try {
    const data = await api.get<{ deploy_doc: string; param_doc: string }>('/release-audit/sample-docs')
    deployDoc.value = data.deploy_doc
    paramDoc.value = data.param_doc
    if (!paramDoc.value.includes(serviceName.value.trim()) && serviceName.value.trim() !== 'payment-core') {
      ui.notify('已载入示例文档；当前目标服务不是 payment-core，请按实际服务调整文档', 'warning')
    } else {
      ui.notify('已载入示例部署文档与参数文档', 'success')
    }
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  }
}

async function runAudit(): Promise<void> {
  if (running.value) return
  if (!serviceName.value.trim()) {
    ui.notify('目标服务不能为空', 'warning')
    return
  }
  if (!releaseDate.value) {
    ui.notify('请填写投产日期', 'warning')
    return
  }
  running.value = true
  try {
    const data = await api.post<{ run: ReleaseRun }>('/release-audit/audit', {
      service_name: serviceName.value.trim(),
      release_date: releaseDate.value,
      pipeline_id: pipelineId.value ? Number(pipelineId.value) : null,
      deploy_doc: deployDoc.value,
      param_doc: paramDoc.value,
    }, { timeoutMs: 200000 })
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

watch(serviceName, () => {
  void loadReleaseDates()
})
watch(releaseDate, () => {
  void syncDefaultPipeline()
})

void loadPipelines().then(loadReleaseDates)
</script>

<template>
  <section class="page-shell">
    <PageHeader
      title="发布审核"
      description="按应用与投产日期上传部署/参数文档，与对应日期的测试环境资产做确定性比对。"
    >
      <template #actions>
        <button type="button" class="btn btn-secondary" @click="loadSampleDocs">
          载入示例文档
        </button>
        <RouterLink to="/release-audit/history" class="btn btn-ghost">
          历史审核记录
        </RouterLink>
      </template>
    </PageHeader>

    <div v-if="!auth.isOperator" class="info-callout border-amber-400/30 bg-amber-500/10 text-amber-200">
      当前账号为只读角色，可查看本页和示例文档；执行审核需要 operator 及以上角色。
    </div>

    <div class="audit-workbench space-y-5">
      <form class="space-y-4" @submit.prevent="runAudit">
        <div class="flex items-center gap-2 text-xs font-semibold text-slate-200">
          审核对象
        </div>
        <div class="grid gap-3 md:grid-cols-3">
          <label class="field-label">
            目标服务
            <input v-model="serviceName" class="field-input w-full px-3 py-2 text-sm" maxlength="128" required />
          </label>
          <label class="field-label">
            投产日期
            <input
              v-model="releaseDate"
              type="date"
              list="release-date-options"
              class="field-input w-full px-3 py-2 text-sm"
              required
            />
            <datalist id="release-date-options">
              <option v-for="dateValue in releaseDates" :key="dateValue" :value="dateValue"></option>
            </datalist>
          </label>
          <label class="field-label">
            关联流水线（必须与目标服务一致）
            <select v-model="pipelineId" class="field-input w-full px-3 py-2 text-sm" :disabled="loadingMeta">
              <option value="">不关联流水线</option>
              <option v-for="pipeline in servicePipelines" :key="pipeline.id" :value="String(pipeline.id)">
                #{{ pipeline.id }} {{ pipeline.commit_id }} · {{ pipeline.branch }}
              </option>
            </select>
          </label>
        </div>
        <div class="flex items-center gap-2 border-t border-slate-800 pt-4 text-xs font-semibold text-slate-200">
          部署变更与参数声明
        </div>
        <div class="grid gap-4 xl:grid-cols-2">
          <label class="doc-editor">
            <span class="flex items-center justify-between gap-2 text-xs text-slate-400">
              <span>部署文档（域名 / SLB / F5 / ZK / Kafka / NOS / NAS）</span>
              <span class="font-mono text-[11px] text-slate-500">{{ deployDoc.length }} 字符</span>
            </span>
            <textarea
              v-model="deployDoc"
              rows="16"
              class="field-input w-full px-3 py-2 font-mono text-[13px]"
              placeholder="粘贴部署文档内容，支持 Markdown 表格或 key: value"
            ></textarea>
          </label>
          <label class="doc-editor">
            <span class="flex items-center justify-between gap-2 text-xs text-slate-400">
              <span>参数文档（CMC / etcd 变更参数）</span>
              <span class="font-mono text-[11px] text-slate-500">{{ paramDoc.length }} 字符</span>
            </span>
            <textarea
              v-model="paramDoc"
              rows="16"
              class="field-input w-full px-3 py-2 font-mono text-[13px]"
              placeholder="粘贴参数文档内容"
            ></textarea>
          </label>
        </div>
        <div class="action-bar">
          <button type="submit" class="btn btn-primary px-5 py-2.5 text-sm" :disabled="running || !auth.isOperator">
            {{ running ? '审核中，请稍候...' : '开始发布审核' }}
          </button>
          <span class="max-w-2xl text-xs leading-5 text-slate-500">审核结果由系统确定性策略定底线，大模型只能提升等级、不能降低风险结论。</span>
          <span v-if="loadingMeta" class="text-xs text-slate-500">流水线加载中...</span>
        </div>
      </form>
    </div>

    <div v-if="run" id="release-audit-result" class="space-y-4 scroll-mt-24">
      <ReleaseAuditResult :run="run" />
    </div>
  </section>
</template>
