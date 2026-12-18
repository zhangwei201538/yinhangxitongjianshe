<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { Play, Plus, Save, Sparkles } from '@lucide/vue'
import PipelineGateModal from '@/components/pipeline/PipelineGateModal.vue'
import PipelineRunMonitor from '@/components/pipeline/PipelineRunMonitor.vue'
import PipelineStageCanvas from '@/components/pipeline/PipelineStageCanvas.vue'
import PipelineStepDrawer from '@/components/pipeline/PipelineStepDrawer.vue'
import PipelineTriggerModal from '@/components/pipeline/PipelineTriggerModal.vue'
import {
  runStatusMeta,
  type PipelineTemplateItem,
  type RunDetailLike,
  type StageDraft,
  type StepCatalogItem,
  type StepDraft,
} from '@/components/pipeline/pipelineTypes'
import { useCapabilities } from '@/composables/useCapabilities'
import { useLatestRequest, usePolling } from '@/composables/usePolling'
import {
  cancelPipelineRun,
  createPipeline,
  getPipelineRunDetail,
  getPipelineRunSteps,
  getPipelineTemplates,
  listPipelineRuns,
  listPipelines,
  opsApprovePipelineRun,
  qaSignoffPipelineRun,
  rollbackPipelineRun,
  triggerPipelineRun,
  updatePipeline,
  type PipelineStageConfig,
  type VisualPipelineItem,
} from '@/api/bankPlatform'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'

const props = defineProps<{
  appId?: number | null
  focusRunId?: number | null
}>()

const emit = defineEmits<{
  (e: 'run-changed', run: RunDetailLike): void
}>()

const appContext = useAppContextStore()
const auth = useAuthStore()
const ui = useUiStore()
const { isPipelineLiveEnabled } = useCapabilities()

const effectiveAppId = computed(() => props.appId ?? appContext.selectedAppId ?? null)

const canEditPipeline = computed(() => {
  if (auth.isAdmin) return true
  const roles = appContext.selectedApp?.my_roles ?? []
  if (roles.length === 0) return auth.isOperator
  return roles.some((r) => ['dev', 'qa', 'ops', 'admin'].includes(r))
})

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
const runDetailLatest = useLatestRequest()

const pipelineForm = reactive({
  name: '',
  description: '',
  template_key: '',
  execution_mode: 'simulation' as 'simulation' | 'live',
})

const draftStages = ref<StageDraft[]>([])
const activeStepLoc = ref<{ stageIndex: number; stepIndex: number } | null>(null)
const pickerStageIndex = ref<number | null>(null)

// Trigger Run Modal
const triggerModalOpen = ref(false)
const triggerForm = reactive({
  version_ref: '',
  change_summary: '',
  image_tag: '',
  git_commit: '',
  change_doc: '',
})

// Gate Action Comment Modal (QA Signoff / Ops Approve / Rollback / Cancel)
const gateModalOpen = ref(false)
const gateMode = ref<'qa' | 'ops' | 'rollback' | 'cancel'>('qa')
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
  pipelineForm.execution_mode =
    pipeline.execution_mode === 'live' && isPipelineLiveEnabled.value ? 'live' : 'simulation'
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
  if (
    !selectedPipelineId.value ||
    !pipelineForm.name.trim() ||
    templates.value.some((t) => t.name === pipelineForm.name)
  ) {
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

function isGateStep(stepType: string): boolean {
  return (
    stepType === 'qa_verify_and_freeze' || stepType === 'ops_approval' || Boolean(catalogMap.value[stepType]?.is_gate)
  )
}

function updateActiveStep(nextStep: StepDraft): void {
  if (!activeStepLoc.value) return
  const stage = draftStages.value[activeStepLoc.value.stageIndex]
  if (!stage) return
  stage.steps.splice(activeStepLoc.value.stepIndex, 1, nextStep)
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

    const [pList, rList] = await Promise.all([listPipelines(appId), listPipelineRuns({ app_id: appId, limit: 20 })])
    if (!builderLatest.isCurrent(token)) return
    pipelines.value = pList
    runs.value = rList as RunDetailLike[]

    if (pList.length > 0) {
      const existing = pList.find((p) => p.id === selectedPipelineId.value) ?? pList[0]
      selectSavedPipeline(existing)
    } else {
      startNewPipeline()
    }

    if (props.focusRunId) {
      await loadRunDetail(props.focusRunId)
    } else if (rList.length > 0) {
      const targetRunId =
        activeRun.value?.id && rList.some((r) => r.id === activeRun.value?.id) ? activeRun.value.id : rList[0].id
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
  const token = runDetailLatest.begin()
  try {
    const res = (await getPipelineRunDetail(runId)) as RunDetailLike
    if (runDetailLatest.isCurrent(token)) {
      activeRun.value = res
    }
  } catch (err) {
    if (runDetailLatest.isCurrent(token)) {
      ui.notify((err as Error).message || '加载运行详情失败', 'error')
    }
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
  triggerForm.version_ref = ''
  triggerForm.change_summary = ''
  triggerForm.image_tag = ''
  triggerForm.git_commit = ''
  triggerForm.change_doc = ''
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
    emit('run-changed', run)
    ui.notify(`流水线运行 #${run.id} 已触发（当前状态：${runStatusMeta(run.status).label}）`, 'success')
  } catch (err) {
    ui.notify((err as Error).message || '触发流水线运行失败', 'error')
  } finally {
    triggering.value = false
  }
}

function openGateModal(mode: 'qa' | 'ops' | 'rollback' | 'cancel'): void {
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
    } else if (gateMode.value === 'cancel') {
      updated = (await cancelPipelineRun(activeRun.value.id, {
        reason: gateInputText.value.trim(),
      })) as RunDetailLike
      ui.notify('流水线运行实例已取消', 'info')
    } else {
      const reasonText = gateInputText.value.trim()
      if (!reasonText) {
        ui.notify('请填写应急回滚原因', 'warning')
        actionBusy.value = false
        return
      }
      updated = (await rollbackPipelineRun(activeRun.value.id, {
        reason: reasonText,
      })) as RunDetailLike
      ui.notify('已执行应急回滚', 'warning')
    }
    activeRun.value = updated
    if (effectiveAppId.value) {
      runs.value = (await listPipelineRuns({ app_id: effectiveAppId.value, limit: 20 })) as RunDetailLike[]
    }
    gateModalOpen.value = false
    emit('run-changed', updated)
  } catch (err) {
    ui.notify((err as Error).message || '门禁操作失败', 'error')
  } finally {
    actionBusy.value = false
  }
}

const canQaSignoffActiveRun = computed(() => {
  if (!activeRun.value || !canEditPipeline.value) return false
  if (Array.isArray(activeRun.value.allowed_actions)) {
    return activeRun.value.allowed_actions.some((a) => a === 'qa_signoff' || a === 'qa')
  }
  return activeRun.value.status === 'waiting_qa'
})

const canOpsApproveActiveRun = computed(() => {
  if (!activeRun.value || !canEditPipeline.value) return false
  if (Array.isArray(activeRun.value.allowed_actions)) {
    return activeRun.value.allowed_actions.some((a) => a === 'ops_approve' || a === 'ops')
  }
  return activeRun.value.status === 'waiting_approval'
})

const canCancelActiveRun = computed(() => {
  if (!activeRun.value || !canEditPipeline.value) return false
  if (Array.isArray(activeRun.value.allowed_actions)) {
    return activeRun.value.allowed_actions.includes('cancel')
  }
  return ['running', 'waiting_qa', 'waiting_approval'].includes(activeRun.value.status)
})

const canRollbackActiveRun = computed(() => {
  if (!activeRun.value || !canEditPipeline.value) return false
  if (Array.isArray(activeRun.value.allowed_actions)) {
    return activeRun.value.allowed_actions.includes('rollback')
  }
  return ['waiting_approval', 'succeeded', 'failed'].includes(activeRun.value.status)
})

usePolling(async () => {
  if (!activeRun.value) return
  if (['pending', 'running', 'waiting_qa', 'waiting_approval'].includes(activeRun.value.status)) {
    try {
      const steps = await getPipelineRunSteps(activeRun.value.id)
      if (Array.isArray(steps) && activeRun.value) {
        activeRun.value = {
          ...activeRun.value,
          steps: steps as unknown as RunDetailLike['steps'],
        }
      }
    } catch {
      // Fallback to detail endpoint if /steps is not yet available
      await loadRunDetail(activeRun.value.id)
    }
  }
}, 2000)

watch(
  () => props.focusRunId,
  (runId) => {
    if (runId) {
      void loadRunDetail(runId)
    }
  },
)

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
    runDetailLatest.begin()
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
            @change="
              selectSavedPipeline(
                pipelines.find((p) => p.id === Number(($event.target as HTMLSelectElement).value)) ?? null,
              )
            "
          >
            <option v-for="p in pipelines" :key="p.id" :value="p.id">
              {{ p.name }} ({{ p.execution_mode === 'live' ? '生产挂钩' : '模拟演练' }})
            </option>
          </select>
          <button v-if="canEditPipeline" type="button" class="btn btn-secondary btn-sm" @click="startNewPipeline">
            <Plus class="h-3.5 w-3.5" />
            <span>新建流水线</span>
          </button>

          <div v-if="canEditPipeline" class="flex items-center gap-1 border-l border-line pl-2.5">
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
              v-if="isPipelineLiveEnabled"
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

        <div v-if="canEditPipeline" class="flex flex-wrap items-center gap-2">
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
        <div v-else class="text-xs text-ink-subtle">只读视图（无编排与执行权限）</div>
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
          <label class="mb-1 block text-[11px] font-semibold text-ink-muted"
            >编排说明（纯鼠标点选，无需手写代码）</label
          >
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
      <PipelineStageCanvas
        :draft-stages="draftStages"
        :step-catalog="stepCatalog"
        :catalog-map="catalogMap"
        :active-step-loc="activeStepLoc"
        :picker-stage-index="pickerStageIndex"
        :has-active-step="Boolean(activeStep)"
        :loading="loading"
        :can-edit-pipeline="canEditPipeline"
        @add-stage="addStage"
        @remove-stage="removeStage"
        @move-stage="moveStage"
        @toggle-step-picker="toggleStepPicker"
        @add-step-from-catalog="addStepFromCatalog"
        @select-step="selectStep"
        @remove-step="removeStep"
        @move-step="moveStep"
      />

      <PipelineStepDrawer
        v-if="activeStep"
        :step="activeStep"
        :catalog-meta="catalogMap[activeStep.step_type]"
        :is-gate="isGateStep(activeStep.step_type)"
        @close="activeStepLoc = null"
        @update:step="updateActiveStep"
      />
    </div>

    <PipelineRunMonitor
      v-if="activeRun"
      :run="activeRun"
      :can-qa-signoff="canQaSignoffActiveRun"
      :can-ops-approve="canOpsApproveActiveRun"
      :can-cancel="canCancelActiveRun"
      :can-rollback="canRollbackActiveRun"
      @refresh="loadRunDetail"
      @open-gate="openGateModal"
    />

    <PipelineTriggerModal
      v-if="triggerModalOpen"
      :form="triggerForm"
      :triggering="triggering"
      @close="triggerModalOpen = false"
      @submit="handleTriggerRun"
      @update:form="(next) => Object.assign(triggerForm, next)"
    />

    <PipelineGateModal
      v-if="gateModalOpen"
      v-model:input-text="gateInputText"
      :mode="gateMode"
      :action-busy="actionBusy"
      @close="gateModalOpen = false"
      @submit="submitGateAction"
    />
  </div>
</template>
