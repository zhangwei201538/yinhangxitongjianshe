<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import {
  ArrowDown,
  ArrowLeft,
  ArrowRight,
  ArrowUp,
  CheckCircle2,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  X,
} from '@lucide/vue'
import BaseModal from '@/components/BaseModal.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { useLatestRequest } from '@/composables/usePolling'
import {
  createPipeline,
  getPipelineRunDetail,
  getPipelineTemplates,
  listPipelineRuns,
  listPipelines,
  opsApprovePipelineRun,
  qaSignoffPipelineRun,
  rollbackPipelineRun,
  triggerPipelineRun,
  updatePipeline,
  type PipelineRunItem,
  type PipelineStageConfig,
  type VisualPipelineItem,
} from '@/api/bankPlatform'
import { useAppContextStore } from '@/stores/appContext'
import { useUiStore } from '@/stores/ui'
import { fmtTime } from '@/utils/time'

interface StepDraft {
  step_type: string
  step_name: string
  config: Record<string, unknown>
}

interface StageDraft {
  name: string
  steps: StepDraft[]
}

interface PipelineTemplateItem {
  template_key: string
  name: string
  description: string
  recommended_tier?: string
  stages: StageDraft[]
}

interface StepCatalogItem {
  step_type: string
  label: string
  category: string
  role_hint: string
  is_gate?: boolean
  gate_type?: string
  description: string
  default_config: Record<string, unknown>
}

interface StepRunDetail {
  id: number
  stage_index: number
  step_index: number
  step_type: string
  step_name: string
  status: string
  logs: string
  actor_username?: string
  started_at?: string | null
  finished_at?: string | null
}

type RunDetailLike = PipelineRunItem & {
  submitted_by_username?: string
  qa_signed_by_username?: string
  ops_approved_by_username?: string
  steps?: StepRunDetail[]
}

const props = defineProps<{
  appId?: number | null
}>()

const appContext = useAppContextStore()
const ui = useUiStore()

const effectiveAppId = computed(() => props.appId ?? appContext.selectedAppId ?? null)

const templates = ref<PipelineTemplateItem[]>([])
const stepCatalog = ref<StepCatalogItem[]>([])
const pipelines = ref<VisualPipelineItem[]>([])
const selectedPipelineId = ref<number | null>(null)
const runs = ref<RunDetailLike[]>([])
const activeRun = ref<RunDetailLike | null>(null)

const loading = ref(false)
const saving = ref(false)
const triggering = ref(false)
const actionBusy = ref(false)
const builderLatest = useLatestRequest()

const pipelineForm = reactive({
  name: '银行标准容器发布流水线',
  description: '',
  template_key: 'bank_paas_standard',
  execution_mode: 'simulation' as 'simulation' | 'live',
})

const draftStages = ref<StageDraft[]>([])
const activeStepLoc = ref<{ stageIndex: number; stepIndex: number } | null>(null)
const pickerStageIndex = ref<number | null>(null)

// Trigger Run Modal
const triggerModalOpen = ref(false)
const triggerForm = reactive({
  version_ref: 'v2026.05.01',
  change_summary: '日常版本迭代发布',
  image_tag: '',
  git_commit: '',
  change_doc: 'JVM_XMX=2048m',
})

// Gate Action Comment Modal (QA Signoff / Ops Approve / Rollback)
const gateModalOpen = ref(false)
const gateMode = ref<'qa' | 'ops' | 'rollback'>('qa')
const gateInputText = ref('')

const catalogMap = computed<Record<string, StepCatalogItem>>(() => {
  const out: Record<string, StepCatalogItem> = {}
  for (const item of stepCatalog.value) {
    out[item.step_type] = item
  }
  return out
})

const activeStep = computed<StepDraft | null>(() => {
  if (!activeStepLoc.value) return null
  const stage = draftStages.value[activeStepLoc.value.stageIndex]
  if (!stage) return null
  return stage.steps[activeStepLoc.value.stepIndex] ?? null
})

function cloneStages(raw: Array<Record<string, unknown>> | StageDraft[] | undefined): StageDraft[] {
  if (!Array.isArray(raw)) return []
  return raw.map((st, idx) => {
    const stageObj = st as { name?: string; steps?: unknown[] }
    const stepsRaw = Array.isArray(stageObj.steps) ? stageObj.steps : []
    return {
      name: String(stageObj.name ?? `阶段 ${idx + 1}`),
      steps: stepsRaw.map((stepItem) => {
        const s = stepItem as { step_type?: string; step_name?: string; config?: Record<string, unknown> }
        return {
          step_type: String(s.step_type ?? 'git_build'),
          step_name: String(s.step_name ?? catalogMap.value[String(s.step_type ?? '')]?.label ?? '步骤'),
          config: s.config && typeof s.config === 'object' ? JSON.parse(JSON.stringify(s.config)) : {},
        }
      }),
    }
  })
}

function selectSavedPipeline(pipeline: VisualPipelineItem | null): void {
  if (!pipeline) {
    selectedPipelineId.value = null
    return
  }
  selectedPipelineId.value = pipeline.id
  pipelineForm.name = pipeline.name
  pipelineForm.description = pipeline.description || ''
  pipelineForm.template_key = pipeline.template_key || ''
  pipelineForm.execution_mode = pipeline.execution_mode === 'live' ? 'live' : 'simulation'
  draftStages.value = cloneStages(pipeline.stages as unknown as StageDraft[])
  activeStepLoc.value = draftStages.value[0]?.steps.length ? { stageIndex: 0, stepIndex: 0 } : null
  pickerStageIndex.value = null
}

function startNewPipeline(): void {
  selectedPipelineId.value = null
  pickerStageIndex.value = null
  const defaultTpl = templates.value[0]
  if (defaultTpl) {
    applyTemplate(defaultTpl)
  } else {
    pipelineForm.name = '新建可视化流水线'
    pipelineForm.description = ''
    pipelineForm.template_key = ''
    pipelineForm.execution_mode = 'simulation'
    draftStages.value = [{ name: '阶段 1：构建与校验', steps: [] }]
    activeStepLoc.value = null
  }
}

function applyTemplate(tpl: PipelineTemplateItem): void {
  pipelineForm.template_key = tpl.template_key
  if (!selectedPipelineId.value || !pipelineForm.name.trim() || templates.value.some((t) => t.name === pipelineForm.name)) {
    pipelineForm.name = tpl.name
  }
  pipelineForm.description = tpl.description
  draftStages.value = cloneStages(tpl.stages)
  activeStepLoc.value = draftStages.value[0]?.steps.length ? { stageIndex: 0, stepIndex: 0 } : null
  pickerStageIndex.value = null
}

function addStage(): void {
  draftStages.value.push({
    name: `阶段 ${draftStages.value.length + 1}：自定义阶段`,
    steps: [],
  })
}

function removeStage(sIdx: number): void {
  if (draftStages.value.length <= 1) {
    ui.notify('流水线至少需要保留 1 个阶段', 'warning')
    return
  }
  draftStages.value.splice(sIdx, 1)
  if (activeStepLoc.value?.stageIndex === sIdx) {
    activeStepLoc.value = null
  } else if (activeStepLoc.value && activeStepLoc.value.stageIndex > sIdx) {
    activeStepLoc.value = {
      stageIndex: activeStepLoc.value.stageIndex - 1,
      stepIndex: activeStepLoc.value.stepIndex,
    }
  }
}

function moveStage(sIdx: number, delta: -1 | 1): void {
  const target = sIdx + delta
  if (target < 0 || target >= draftStages.value.length) return
  const [item] = draftStages.value.splice(sIdx, 1)
  draftStages.value.splice(target, 0, item)
  activeStepLoc.value = null
}

function toggleStepPicker(sIdx: number): void {
  pickerStageIndex.value = pickerStageIndex.value === sIdx ? null : sIdx
}

function addStepFromCatalog(sIdx: number, item: StepCatalogItem): void {
  const stage = draftStages.value[sIdx]
  if (!stage) return
  stage.steps.push({
    step_type: item.step_type,
    step_name: item.label,
    config: JSON.parse(JSON.stringify(item.default_config ?? {})),
  })
  const newStepIdx = stage.steps.length - 1
  activeStepLoc.value = { stageIndex: sIdx, stepIndex: newStepIdx }
  pickerStageIndex.value = null
}

function selectStep(stageIndex: number, stepIndex: number): void {
  activeStepLoc.value = { stageIndex, stepIndex }
}

function removeStep(stageIndex: number, stepIndex: number): void {
  const stage = draftStages.value[stageIndex]
  if (!stage) return
  stage.steps.splice(stepIndex, 1)
  if (activeStepLoc.value?.stageIndex === stageIndex) {
    if (activeStepLoc.value.stepIndex === stepIndex) {
      activeStepLoc.value = null
    } else if (activeStepLoc.value.stepIndex > stepIndex) {
      activeStepLoc.value = { stageIndex, stepIndex: activeStepLoc.value.stepIndex - 1 }
    }
  }
}

function moveStep(stageIndex: number, stepIndex: number, delta: -1 | 1): void {
  const stage = draftStages.value[stageIndex]
  if (!stage) return
  const target = stepIndex + delta
  if (target < 0 || target >= stage.steps.length) return
  const [step] = stage.steps.splice(stepIndex, 1)
  stage.steps.splice(target, 0, step)
  activeStepLoc.value = { stageIndex, stepIndex: target }
}

function roleBadgeText(stepType: string): string {
  const meta = catalogMap.value[stepType]
  if (!meta) return stepType
  return meta.role_hint.toUpperCase()
}

function isGateStep(stepType: string): boolean {
  return stepType === 'qa_verify_and_freeze' || stepType === 'ops_approval' || Boolean(catalogMap.value[stepType]?.is_gate)
}

function stepConfigSummary(step: StepDraft): string {
  const parts: string[] = []
  if (step.config.source_env && step.config.target_env) {
    parts.push(`${step.config.source_env} → ${step.config.target_env}`)
  } else if (step.config.target_env) {
    parts.push(`目标: ${step.config.target_env}`)
  } else if (step.config.env) {
    parts.push(`环境: ${step.config.env}`)
  }
  if (step.config.build_tool) parts.push(`工具: ${step.config.build_tool}`)
  if (step.config.deploy_mode) {
    parts.push(step.config.deploy_mode === 'batch_ssh' ? '批量 SSH' : 'PaaS 滚动')
  }
  if (step.config.hotfix) parts.push('热修复')
  return parts.join(' · ') || '默认参数'
}

function runStatusMeta(status: string): { label: string; tone: 'success' | 'warning' | 'danger' | 'info' | 'neutral' } {
  if (status === 'succeeded') return { label: '发布成功', tone: 'success' }
  if (status === 'waiting_qa') return { label: '待测试签核冻结', tone: 'warning' }
  if (status === 'waiting_approval') return { label: '待运维审批发布', tone: 'warning' }
  if (status === 'running') return { label: '执行中', tone: 'info' }
  if (status === 'waiting') return { label: '待门禁处理', tone: 'warning' }
  if (status === 'failed') return { label: '执行失败', tone: 'danger' }
  if (status === 'rolled_back') return { label: '已回滚', tone: 'danger' }
  if (status === 'skipped') return { label: '已跳过', tone: 'neutral' }
  return { label: status, tone: 'neutral' }
}

async function loadAll(): Promise<void> {
  const appId = effectiveAppId.value
  const token = builderLatest.begin()
  loading.value = true
  try {
    const tplRes = await getPipelineTemplates()
    if (!builderLatest.isCurrent(token)) return
    templates.value = (tplRes.templates ?? []) as unknown as PipelineTemplateItem[]
    stepCatalog.value = (tplRes.step_catalog ?? []) as unknown as StepCatalogItem[]

    if (!appId) {
      pipelines.value = []
      runs.value = []
      activeRun.value = null
      return
    }

    const [pList, rList] = await Promise.all([
      listPipelines(appId),
      listPipelineRuns({ app_id: appId, limit: 20 }),
    ])
    if (!builderLatest.isCurrent(token)) return
    pipelines.value = pList
    runs.value = rList as RunDetailLike[]

    if (pList.length > 0) {
      const existing = pList.find((p) => p.id === selectedPipelineId.value) ?? pList[0]
      selectSavedPipeline(existing)
    } else {
      startNewPipeline()
    }

    if (rList.length > 0) {
      const targetRunId = activeRun.value?.id && rList.some((r) => r.id === activeRun.value?.id)
        ? activeRun.value.id
        : rList[0].id
      await loadRunDetail(targetRunId)
    } else {
      activeRun.value = null
    }
  } catch (err) {
    if (builderLatest.isCurrent(token)) {
      ui.notify((err as Error).message || '加载可视化流水线失败', 'error')
    }
  } finally {
    if (builderLatest.isCurrent(token)) {
      loading.value = false
    }
  }
}

async function loadRunDetail(runId: number): Promise<void> {
  try {
    activeRun.value = (await getPipelineRunDetail(runId)) as RunDetailLike
  } catch (err) {
    ui.notify((err as Error).message || '加载运行详情失败', 'error')
  }
}

async function savePipeline(): Promise<VisualPipelineItem | null> {
  const appId = effectiveAppId.value
  if (!appId) return null
  if (!pipelineForm.name.trim()) {
    ui.notify('请输入流水线名称', 'warning')
    return null
  }
  if (draftStages.value.length === 0 || draftStages.value.some((s) => s.steps.length === 0)) {
    ui.notify('每个阶段至少需要包含 1 个积木步骤', 'warning')
    return null
  }

  saving.value = true
  try {
    const stagesPayload = draftStages.value as unknown as PipelineStageConfig[]
    let saved: VisualPipelineItem
    if (selectedPipelineId.value) {
      saved = await updatePipeline(selectedPipelineId.value, {
        name: pipelineForm.name.trim(),
        description: pipelineForm.description.trim(),
        template_key: pipelineForm.template_key,
        stages: stagesPayload,
        execution_mode: pipelineForm.execution_mode,
      })
      ui.notify(`流水线「${saved.name}」已保存`, 'success')
    } else {
      saved = await createPipeline({
        app_id: appId,
        name: pipelineForm.name.trim(),
        description: pipelineForm.description.trim(),
        template_key: pipelineForm.template_key,
        stages: stagesPayload,
        execution_mode: pipelineForm.execution_mode,
      })
      ui.notify(`可视化流水线「${saved.name}」已创建`, 'success')
    }
    pipelines.value = await listPipelines(appId)
    selectSavedPipeline(saved)
    return saved
  } catch (err) {
    ui.notify((err as Error).message || '保存流水线失败', 'error')
    return null
  } finally {
    saving.value = false
  }
}

function openTriggerModal(): void {
  triggerModalOpen.value = true
}

async function handleTriggerRun(): Promise<void> {
  if (!triggerForm.version_ref.trim()) {
    ui.notify('请填写发布版本号', 'warning')
    return
  }
  triggering.value = true
  try {
    let targetId = selectedPipelineId.value
    if (!targetId) {
      const saved = await savePipeline()
      if (!saved) return
      targetId = saved.id
    }
    const run = (await triggerPipelineRun(targetId, {
      version_ref: triggerForm.version_ref.trim(),
      change_summary: triggerForm.change_summary.trim(),
      change_doc: triggerForm.change_doc,
      image_tag: triggerForm.image_tag.trim() || undefined,
      git_commit: triggerForm.git_commit.trim() || undefined,
    })) as RunDetailLike
    activeRun.value = run
    runs.value = [run, ...runs.value.filter((r) => r.id !== run.id)]
    triggerModalOpen.value = false
    ui.notify(`流水线运行 #${run.id} 已触发（当前状态：${runStatusMeta(run.status).label}）`, 'success')
  } catch (err) {
    ui.notify((err as Error).message || '触发流水线运行失败', 'error')
  } finally {
    triggering.value = false
  }
}

function openGateModal(mode: 'qa' | 'ops' | 'rollback'): void {
  gateMode.value = mode
  gateInputText.value = ''
  gateModalOpen.value = true
}

async function submitGateAction(): Promise<void> {
  if (!activeRun.value || actionBusy.value) return
  actionBusy.value = true
  try {
    let updated: RunDetailLike
    if (gateMode.value === 'qa') {
      updated = (await qaSignoffPipelineRun(activeRun.value.id, {
        comment: gateInputText.value.trim(),
      })) as RunDetailLike
      ui.notify('测试二次比对签核通过，已冻结不可篡改 ReleaseBundle', 'success')
    } else if (gateMode.value === 'ops') {
      updated = (await opsApprovePipelineRun(activeRun.value.id, {
        comment: gateInputText.value.trim(),
      })) as RunDetailLike
      ui.notify('运维生产审批通过，已执行生产镜像晋级与发布', 'success')
    } else {
      updated = (await rollbackPipelineRun(activeRun.value.id, {
        reason: gateInputText.value.trim() || '控制台人工应急回滚',
      })) as RunDetailLike
      ui.notify('已执行应急回滚', 'warning')
    }
    activeRun.value = updated
    if (effectiveAppId.value) {
      runs.value = (await listPipelineRuns({ app_id: effectiveAppId.value, limit: 20 })) as RunDetailLike[]
    }
    gateModalOpen.value = false
  } catch (err) {
    ui.notify((err as Error).message || '门禁操作失败', 'error')
  } finally {
    actionBusy.value = false
  }
}

watch(
  effectiveAppId,
  () => {
    selectedPipelineId.value = null
    activeStepLoc.value = null
    pickerStageIndex.value = null
    draftStages.value = []
    pipelines.value = []
    runs.value = []
    activeRun.value = null
    void loadAll()
  },
  { immediate: true },
)
</script>

<template>
  <div class="space-y-4">
    <!-- Top Header & Template Bar -->
    <div class="surface-card space-y-3 p-4">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div class="flex flex-wrap items-center gap-2">
          <select
            v-if="pipelines.length > 0"
            :value="selectedPipelineId ?? ''"
            aria-label="选择已保存流水线"
            class="cyber-input px-3 py-1.5 text-xs font-medium"
            @change="selectSavedPipeline(pipelines.find((p) => p.id === Number(($event.target as HTMLSelectElement).value)) ?? null)"
          >
            <option v-for="p in pipelines" :key="p.id" :value="p.id">
              {{ p.name }} ({{ p.execution_mode === 'live' ? '生产挂钩' : '模拟演练' }})
            </option>
          </select>
          <button type="button" class="btn btn-secondary btn-sm" @click="startNewPipeline">
            <Plus class="h-3.5 w-3.5" />
            <span>新建流水线</span>
          </button>

          <div class="flex items-center gap-1 border-l border-line pl-2.5">
            <button
              type="button"
              data-testid="mode-simulation"
              class="rounded-control border px-2.5 py-1 text-[11px] font-medium"
              :class="
                pipelineForm.execution_mode === 'simulation'
                  ? 'border-brand-600 bg-brand-600 text-white'
                  : 'border-line bg-surface-raised text-ink-muted'
              "
              @click="pipelineForm.execution_mode = 'simulation'"
            >
              模拟演练模式
            </button>
            <button
              type="button"
              data-testid="mode-live"
              class="rounded-control border px-2.5 py-1 text-[11px] font-medium"
              :class="
                pipelineForm.execution_mode === 'live'
                  ? 'border-brand-600 bg-brand-600 text-white'
                  : 'border-line bg-surface-raised text-ink-muted'
              "
              @click="pipelineForm.execution_mode = 'live'"
            >
              真实 CI/CD 挂钩
            </button>
          </div>
        </div>

        <div class="flex flex-wrap items-center gap-2">
          <button
            type="button"
            data-testid="save-pipeline-btn"
            class="btn btn-secondary btn-sm"
            :disabled="saving || !effectiveAppId"
            @click="savePipeline"
          >
            <Save class="h-3.5 w-3.5" />
            <span>{{ saving ? '保存中...' : '保存编排' }}</span>
          </button>
          <button
            type="button"
            data-testid="trigger-run-btn"
            class="btn btn-primary btn-sm"
            :disabled="!effectiveAppId"
            @click="openTriggerModal"
          >
            <Play class="h-3.5 w-3.5" />
            <span>一键触发运行</span>
          </button>
        </div>
      </div>

      <!-- Pipeline Metadata Inputs (No YAML) -->
      <div class="grid grid-cols-1 gap-3 border-t border-line pt-3 md:grid-cols-2">
        <div>
          <label class="mb-1 block text-[11px] font-semibold text-ink-muted">流水线名称 *</label>
          <input
            v-model="pipelineForm.name"
            type="text"
            data-testid="pipeline-name-input"
            placeholder="例如：核心账务标准发布流水线"
            class="cyber-input w-full px-3 py-1.5 text-xs"
          />
        </div>
        <div>
          <label class="mb-1 block text-[11px] font-semibold text-ink-muted">编排说明（纯鼠标点选，无需手写代码）</label>
          <input
            v-model="pipelineForm.description"
            type="text"
            placeholder="说明适用环境或变更规范"
            class="cyber-input w-full px-3 py-1.5 text-xs"
          />
        </div>
      </div>

      <!-- 3 Bank Standard Templates One-Click Strip -->
      <div class="border-t border-line pt-3">
        <div class="mb-2 flex items-center gap-1.5 text-xs font-semibold text-ink-strong">
          <Sparkles class="h-3.5 w-3.5 text-ink-brand" />
          <span>一键套用银行标准流水线模板</span>
        </div>
        <div class="grid grid-cols-1 gap-2.5 lg:grid-cols-3">
          <button
            v-for="tpl in templates"
            :key="tpl.template_key"
            type="button"
            :data-testid="`apply-template-${tpl.template_key}`"
            class="flex flex-col items-start rounded-card border p-3 text-left transition-colors"
            :class="
              pipelineForm.template_key === tpl.template_key
                ? 'border-brand-600 bg-brand-50/60 dark:bg-brand-950/30'
                : 'border-line bg-surface-raised hover:border-line-strong hover:bg-surface-hover'
            "
            @click="applyTemplate(tpl)"
          >
            <div class="flex w-full items-center justify-between gap-2">
              <span class="text-xs font-semibold text-ink-strong">{{ tpl.name }}</span>
              <span class="rounded border border-line bg-surface px-1.5 py-0.5 font-mono text-[10px] text-ink-brand">
                {{ tpl.stages.length }} 阶段
              </span>
            </div>
            <p class="mt-1 line-clamp-2 text-[11px] leading-relaxed text-ink-muted">{{ tpl.description }}</p>
          </button>
        </div>
      </div>
    </div>

    <!-- Visual Horizontal Stage Lanes + Right Step Config Drawer -->
    <div class="grid grid-cols-1 gap-4 xl:grid-cols-12">
      <!-- Stage Lanes Canvas -->
      <div class="surface-card p-4" :class="activeStep ? 'xl:col-span-8' : 'xl:col-span-12'">
        <div class="mb-3 flex items-center justify-between gap-2">
          <div>
            <h3 class="text-xs font-semibold text-ink-strong">可视化阶段泳道编排</h3>
            <p class="text-[11px] text-ink-subtle">点击「+ 添加步骤」点选积木块，点击任意步骤卡片在右侧抽屉配置参数</p>
          </div>
          <button type="button" data-testid="add-stage-btn" class="btn btn-secondary btn-sm" @click="addStage">
            <Plus class="h-3.5 w-3.5" />
            <span>添加阶段</span>
          </button>
        </div>

        <div v-if="loading && draftStages.length === 0" class="py-10 text-center text-xs text-ink-subtle">
          正在加载流水线编排画布...
        </div>

        <div v-else class="flex gap-3 overflow-x-auto pb-2">
          <div
            v-for="(stage, sIdx) in draftStages"
            :key="`stage-${sIdx}`"
            :data-testid="`stage-lane-${sIdx}`"
            class="flex w-72 shrink-0 flex-col rounded-card border border-line bg-surface-raised p-3"
          >
            <!-- Stage Header -->
            <div class="mb-2.5 flex items-center gap-1 border-b border-line pb-2">
              <input
                v-model="stage.name"
                type="text"
                aria-label="阶段名称"
                class="min-w-0 flex-1 rounded-control border border-transparent bg-transparent px-1.5 py-0.5 text-xs font-semibold text-ink-strong focus:border-line focus:bg-surface"
              />
              <button
                type="button"
                class="rounded p-1 text-ink-subtle hover:bg-surface-hover hover:text-ink"
                title="左移阶段"
                :disabled="sIdx === 0"
                @click="moveStage(sIdx, -1)"
              >
                <ArrowLeft class="h-3 w-3" />
              </button>
              <button
                type="button"
                class="rounded p-1 text-ink-subtle hover:bg-surface-hover hover:text-ink"
                title="右移阶段"
                :disabled="sIdx === draftStages.length - 1"
                @click="moveStage(sIdx, 1)"
              >
                <ArrowRight class="h-3 w-3" />
              </button>
              <button
                type="button"
                class="rounded p-1 text-ink-subtle hover:bg-surface-hover hover:text-status-danger"
                title="删除阶段"
                @click="removeStage(sIdx)"
              >
                <Trash2 class="h-3 w-3" />
              </button>
            </div>

            <!-- Step Cards -->
            <div class="flex-1 space-y-2">
              <div
                v-for="(step, stIdx) in stage.steps"
                :key="`step-${sIdx}-${stIdx}`"
                :data-testid="`step-card-${sIdx}-${stIdx}`"
                class="cursor-pointer rounded-control border p-2.5 transition-colors"
                :class="
                  activeStepLoc?.stageIndex === sIdx && activeStepLoc?.stepIndex === stIdx
                    ? 'border-brand-600 bg-surface ring-1 ring-brand-600/30'
                    : 'border-line bg-surface hover:border-line-strong'
                "
                @click="selectStep(sIdx, stIdx)"
              >
                <div class="flex items-start justify-between gap-1.5">
                  <div class="min-w-0 flex-1">
                    <div class="flex items-center gap-1.5">
                      <span class="tabular-mono text-[10px] font-semibold text-ink-subtle">#{{ stIdx + 1 }}</span>
                      <span class="truncate text-xs font-semibold text-ink-strong">{{ step.step_name }}</span>
                    </div>
                    <div class="mt-1 flex flex-wrap items-center gap-1">
                      <span
                        class="rounded px-1.5 py-0.5 font-mono text-[10px] font-semibold"
                        :class="
                          isGateStep(step.step_type)
                            ? 'bg-amber-500/15 text-status-warning'
                            : 'bg-brand-600/10 text-ink-brand'
                        "
                      >
                        {{ roleBadgeText(step.step_type) }}
                      </span>
                      <span class="text-[10px] text-ink-muted">{{ stepConfigSummary(step) }}</span>
                    </div>
                  </div>
                  <div class="flex shrink-0 flex-col gap-0.5" @click.stop>
                    <button
                      type="button"
                      class="rounded p-0.5 text-ink-subtle hover:bg-surface-hover"
                      title="上移"
                      :disabled="stIdx === 0"
                      @click="moveStep(sIdx, stIdx, -1)"
                    >
                      <ArrowUp class="h-3 w-3" />
                    </button>
                    <button
                      type="button"
                      class="rounded p-0.5 text-ink-subtle hover:bg-surface-hover"
                      title="下移"
                      :disabled="stIdx === stage.steps.length - 1"
                      @click="moveStep(sIdx, stIdx, 1)"
                    >
                      <ArrowDown class="h-3 w-3" />
                    </button>
                    <button
                      type="button"
                      class="rounded p-0.5 text-ink-subtle hover:text-status-danger"
                      title="移除步骤"
                      @click="removeStep(sIdx, stIdx)"
                    >
                      <X class="h-3 w-3" />
                    </button>
                  </div>
                </div>
              </div>
            </div>

            <!-- Add Step Trigger & Inline Catalog Picker -->
            <div class="mt-3 pt-2 border-t border-line">
              <button
                type="button"
                :data-testid="`add-step-btn-${sIdx}`"
                class="btn btn-secondary btn-sm w-full"
                @click="toggleStepPicker(sIdx)"
              >
                <Plus class="h-3.5 w-3.5" />
                <span>添加步骤</span>
              </button>

              <div
                v-if="pickerStageIndex === sIdx"
                data-testid="step-catalog-picker"
                class="mt-2 max-h-60 space-y-1 overflow-y-auto rounded-control border border-line bg-surface p-1.5 shadow-card"
              >
                <div class="px-2 py-1 text-[10px] font-semibold uppercase tracking-wider text-ink-subtle">
                  选择标准积木步骤
                </div>
                <button
                  v-for="cat in stepCatalog"
                  :key="cat.step_type"
                  type="button"
                  :data-testid="`catalog-step-${cat.step_type}`"
                  class="flex w-full flex-col rounded-control px-2 py-1.5 text-left transition-colors hover:bg-surface-hover"
                  @click="addStepFromCatalog(sIdx, cat)"
                >
                  <div class="flex items-center justify-between gap-1">
                    <span class="text-xs font-medium text-ink-strong">{{ cat.label }}</span>
                    <span class="rounded bg-surface-raised px-1 py-0.5 font-mono text-[10px] text-ink-brand">
                      {{ cat.role_hint }}
                    </span>
                  </div>
                  <span class="text-[10px] text-ink-subtle">{{ cat.description }}</span>
                </button>
              </div>
            </div>
          </div>
        </div>
      </div>

      <!-- Right Step Configuration Drawer (Pure Visual Form Inputs) -->
      <aside
        v-if="activeStep"
        data-testid="pipeline-step-drawer"
        class="surface-card flex flex-col gap-3 p-4 xl:col-span-4"
      >
        <div class="flex items-center justify-between border-b border-line pb-2.5">
          <div class="flex items-center gap-1.5">
            <SlidersHorizontal class="h-4 w-4 text-ink-brand" />
            <h3 class="text-xs font-semibold text-ink-strong">步骤参数配置</h3>
          </div>
          <button
            type="button"
            class="rounded p-1 text-ink-subtle hover:bg-surface-hover"
            aria-label="关闭步骤配置抽屉"
            @click="activeStepLoc = null"
          >
            <X class="h-3.5 w-3.5" />
          </button>
        </div>

        <div class="rounded-control border border-line bg-surface-raised px-3 py-2 text-[11px]">
          <div class="font-semibold text-ink-strong">
            {{ catalogMap[activeStep.step_type]?.label || activeStep.step_type }}
          </div>
          <div class="mt-0.5 text-ink-subtle">
            {{ catalogMap[activeStep.step_type]?.description }}
          </div>
        </div>

        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">步骤显示名称 *</label>
          <input
            v-model="activeStep.step_name"
            type="text"
            data-testid="step-name-input"
            class="cyber-input w-full px-3 py-1.5 text-xs"
          />
        </div>

        <!-- Dynamic form fields per step_type -->
        <div v-if="activeStep.step_type === 'git_build'">
          <label class="mb-1 block text-xs font-medium text-ink-muted">构建工具 (Build Tool)</label>
          <select
            v-model="activeStep.config.build_tool"
            data-testid="step-config-build-tool"
            class="cyber-input w-full px-3 py-1.5 text-xs"
          >
            <option value="docker">Docker / OCI 容器镜像</option>
            <option value="tarball">Tarball 程序包介质</option>
            <option value="maven">Maven Java 构建</option>
            <option value="gradle">Gradle 构建</option>
          </select>
        </div>

        <div v-if="activeStep.step_type === 'promote_image'">
          <label class="mb-1 block text-xs font-medium text-ink-muted">源镜像环境</label>
          <select
            v-model="activeStep.config.source_env"
            data-testid="step-config-source-env"
            class="cyber-input w-full px-3 py-1.5 text-xs"
          >
            <option value="dev">dev（开发环境）</option>
            <option value="preprod">preprod（模拟生产）</option>
          </select>
        </div>

        <div
          v-if="['push_dev_image', 'ai_doc_audit', 'promote_image', 'qa_verify_and_freeze', 'ops_approval', 'paas_or_batch_deploy'].includes(activeStep.step_type)"
        >
          <label class="mb-1 block text-xs font-medium text-ink-muted">目标环境</label>
          <select
            v-model="activeStep.config.target_env"
            data-testid="step-config-target-env"
            class="cyber-input w-full px-3 py-1.5 text-xs"
          >
            <option value="dev">dev（开发环境）</option>
            <option value="preprod">preprod（模拟生产）</option>
            <option value="prod">prod（生产受控）</option>
          </select>
        </div>

        <div v-if="activeStep.step_type === 'paas_or_batch_deploy'">
          <label class="mb-1 block text-xs font-medium text-ink-muted">部署执行方式</label>
          <select
            v-model="activeStep.config.deploy_mode"
            data-testid="step-config-deploy-mode"
            class="cyber-input w-full px-3 py-1.5 text-xs"
          >
            <option value="paas_rolling">PaaS 容器滚动发布</option>
            <option value="batch_ssh">传统虚机 / 批量 SSH 分批升级</option>
          </select>
        </div>

        <template v-if="activeStep.step_type === 'publish_announcement'">
          <div>
            <label class="mb-1 block text-xs font-medium text-ink-muted">公告环境范围</label>
            <select
              v-model="activeStep.config.env"
              data-testid="step-config-env"
              class="cyber-input w-full px-3 py-1.5 text-xs"
            >
              <option value="prod">prod（生产环境）</option>
              <option value="preprod">preprod（模拟生产）</option>
              <option value="dev">dev（开发环境）</option>
            </select>
          </div>
          <div>
            <label class="mb-1 block text-xs font-medium text-ink-muted">公告级别</label>
            <select
              v-model="activeStep.config.severity"
              data-testid="step-config-severity"
              class="cyber-input w-full px-3 py-1.5 text-xs"
            >
              <option value="info">普通通知 (info)</option>
              <option value="warning">变更预警 (warning)</option>
              <option value="critical">重要应急 (critical)</option>
            </select>
          </div>
        </template>

        <label
          v-if="['git_build', 'paas_or_batch_deploy'].includes(activeStep.step_type)"
          class="flex items-center gap-2 rounded-control border border-line bg-surface-raised px-3 py-2 text-xs text-ink"
        >
          <input
            v-model="activeStep.config.hotfix"
            type="checkbox"
            data-testid="step-config-hotfix"
            class="accent-brand-600"
          />
          <span>启用紧急热修复快速通道标识</span>
        </label>

        <div v-if="isGateStep(activeStep.step_type)" class="info-callout text-[11px]">
          <ShieldCheck class="mr-1 inline h-3.5 w-3.5" />
          该步骤受同单三权分立 (SoD) 强约束：提交人、测试签核人、运维审批人必须为不同人员。
        </div>
      </aside>
    </div>

    <!-- Active Pipeline Run Execution Monitor & Step Logs -->
    <div v-if="activeRun" data-testid="pipeline-run-monitor" class="surface-card space-y-4 p-4">
      <div class="flex flex-wrap items-center justify-between gap-3 border-b border-line pb-3">
        <div>
          <div class="flex flex-wrap items-center gap-2">
            <h3 class="text-sm font-semibold text-ink-strong">
              运行实例 #{{ activeRun.id }} · <span class="tabular-mono">{{ activeRun.version_ref }}</span>
            </h3>
            <StatusBadge
              :tone="runStatusMeta(activeRun.status).tone"
              :label="runStatusMeta(activeRun.status).label"
            />
            <span class="rounded border border-line bg-surface-raised px-2 py-0.5 font-mono text-[10px] text-ink-muted">
              {{ activeRun.execution_mode === 'live' ? 'LIVE' : 'SIMULATION' }}
            </span>
          </div>
          <p class="mt-1 text-xs text-ink-muted">
            提交人：{{ activeRun.submitted_by_username || activeRun.triggered_by || '—' }} ·
            QA 签核：{{ activeRun.qa_signed_by_username || activeRun.qa_signed_by || '待签核' }} ·
            Ops 审批：{{ activeRun.ops_approved_by_username || activeRun.ops_approved_by || '待审批' }} ·
            开始时间：{{ fmtTime(activeRun.started_at) }}
          </p>
        </div>

        <!-- SoD Gate Action Buttons -->
        <div class="flex flex-wrap items-center gap-2">
          <button
            type="button"
            class="btn btn-ghost btn-sm"
            @click="loadRunDetail(activeRun.id)"
          >
            <RefreshCw class="h-3.5 w-3.5" />
            <span>刷新日志</span>
          </button>
          <button
            v-if="activeRun.status === 'waiting_qa'"
            type="button"
            data-testid="qa-signoff-btn"
            class="btn btn-primary btn-sm"
            @click="openGateModal('qa')"
          >
            <CheckCircle2 class="h-3.5 w-3.5" />
            <span>测试二次比对签核</span>
          </button>
          <button
            v-if="activeRun.status === 'waiting_approval'"
            type="button"
            data-testid="ops-approve-btn"
            class="btn btn-primary btn-sm"
            @click="openGateModal('ops')"
          >
            <ShieldCheck class="h-3.5 w-3.5" />
            <span>运维审批并生产发布</span>
          </button>
          <button
            v-if="activeRun.status !== 'rolled_back'"
            type="button"
            data-testid="rollback-run-btn"
            class="btn btn-danger btn-sm"
            @click="openGateModal('rollback')"
          >
            <RotateCcw class="h-3.5 w-3.5" />
            <span>回滚</span>
          </button>
        </div>
      </div>

      <!-- Step Execution Timeline & Live Logs -->
      <div class="space-y-2.5">
        <div
          v-for="step in activeRun.steps ?? []"
          :key="step.id"
          class="rounded-card border border-line bg-surface-raised p-3"
        >
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="flex items-center gap-2">
              <span class="tabular-mono text-xs font-semibold text-ink-subtle">
                S{{ step.stage_index + 1 }}.{{ step.step_index + 1 }}
              </span>
              <span class="text-xs font-semibold text-ink-strong">{{ step.step_name }}</span>
              <span class="code-inline text-[10px]">{{ step.step_type }}</span>
            </div>
            <div class="flex items-center gap-2">
              <span v-if="step.actor_username" class="text-[11px] text-ink-muted">
                执行人: {{ step.actor_username }}
              </span>
              <StatusBadge
                :tone="runStatusMeta(step.status).tone"
                :label="runStatusMeta(step.status).label"
              />
            </div>
          </div>
          <pre
            v-if="step.logs"
            class="code-block mt-2 max-h-40 text-[11px] tabular-mono"
          >{{ step.logs }}</pre>
        </div>
      </div>
    </div>

    <!-- Trigger Run Modal (No YAML, structured inputs) -->
    <BaseModal
      v-if="triggerModalOpen"
      title="触发可视化流水线运行"
      width-class="max-w-lg"
      :close-on-overlay="false"
      @close="triggerModalOpen = false"
    >
      <form id="trigger-pipeline-form" class="space-y-3 text-ink" @submit.prevent="handleTriggerRun">
        <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div>
            <label class="mb-1 block text-xs font-medium text-ink-muted">发布版本号 (version_ref) *</label>
            <input
              v-model="triggerForm.version_ref"
              type="text"
              class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono"
              placeholder="如 v2026.05.01"
            />
          </div>
          <div>
            <label class="mb-1 block text-xs font-medium text-ink-muted">镜像 Tag（可选）</label>
            <input
              v-model="triggerForm.image_tag"
              type="text"
              class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono"
              placeholder="默认同 version_ref"
            />
          </div>
        </div>

        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">本次改造摘要</label>
          <input
            v-model="triggerForm.change_summary"
            type="text"
            class="cyber-input w-full px-3 py-1.5 text-xs"
            placeholder="概述本次需求改造内容"
          />
        </div>

        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">变更参数声明（用于 AI 预审与 QA 二次比对）</label>
          <input
            v-model="triggerForm.change_doc"
            type="text"
            class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono"
            placeholder="例如 JVM_XMX=2048m"
          />
        </div>
      </form>
      <template #footer>
        <button type="button" class="btn btn-secondary btn-sm" @click="triggerModalOpen = false">取消</button>
        <button type="submit" form="trigger-pipeline-form" class="btn btn-primary btn-sm" :disabled="triggering">
          {{ triggering ? '触发中...' : '确认触发运行' }}
        </button>
      </template>
    </BaseModal>

    <!-- Gate Signoff / Approval / Rollback Modal -->
    <BaseModal
      v-if="gateModalOpen"
      :title="
        gateMode === 'qa'
          ? '测试二次比对签核与冻结发布包'
          : gateMode === 'ops'
            ? '运维审批并生产发布'
            : '应急回滚确认'
      "
      width-class="max-w-md"
      :danger="gateMode === 'rollback'"
      :close-on-overlay="false"
      @close="gateModalOpen = false"
    >
      <div class="space-y-3 text-ink">
        <div v-if="gateMode !== 'rollback'" class="info-callout text-[11px]">
          <ShieldAlert class="mr-1 inline h-3.5 w-3.5" />
          平台将强制校验 SoD 三权分立：提交人、测试签核人、运维审批人不可为同一账号。
        </div>
        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">
            {{ gateMode === 'rollback' ? '回滚原因 *' : '签核 / 审批备注' }}
          </label>
          <input
            v-model="gateInputText"
            type="text"
            class="cyber-input w-full px-3 py-1.5 text-xs"
            :placeholder="gateMode === 'rollback' ? '请填写应急回滚原因' : '填写核验结论或放行意见'"
          />
        </div>
      </div>
      <template #footer>
        <button type="button" class="btn btn-secondary btn-sm" @click="gateModalOpen = false">取消</button>
        <button
          type="button"
          class="btn btn-sm"
          :class="gateMode === 'rollback' ? 'btn-danger' : 'btn-primary'"
          :disabled="actionBusy"
          @click="submitGateAction"
        >
          {{ actionBusy ? '处理中...' : '确认执行' }}
        </button>
      </template>
    </BaseModal>
  </div>
</template>
