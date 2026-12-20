import { computed, reactive, ref, watch, type ComputedRef } from 'vue'
import {
  runStatusMeta,
  type PipelineTemplateItem,
  type RunDetailLike,
  type StageDraft,
  type StepCatalogItem,
  type StepDraft,
} from '@/components/pipeline/pipelineTypes'
import {
  clonePipelineStages,
  isPipelineGateStep,
  moveStageItem,
  moveStepItem,
  removeStageAt,
  removeStepAt,
  replaceActiveStep,
  type StepLoc,
} from '@/components/pipeline/pipelineStageOps'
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

export function usePipelineBuilder(options: {
  appId: ComputedRef<number | null | undefined>
  focusRunId: ComputedRef<number | null | undefined>
  onRunChanged: (run: RunDetailLike) => void
}) {
  const appContext = useAppContextStore()
  const auth = useAuthStore()
  const ui = useUiStore()
  const { isPipelineLiveEnabled } = useCapabilities()

  const effectiveAppId = computed(() => options.appId.value ?? appContext.selectedAppId ?? null)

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
  const activeStepLoc = ref<StepLoc | null>(null)
  const pickerStageIndex = ref<number | null>(null)

  const triggerModalOpen = ref(false)
  const triggerForm = reactive({
    version_ref: '',
    change_summary: '',
    image_tag: '',
    git_commit: '',
    change_doc: '',
  })

  const gateModalOpen = ref(false)
  const gateMode = ref<'qa' | 'ops' | 'rollback' | 'cancel'>('qa')
  const gateInputText = ref('')

  const catalogMap = computed<Record<string, StepCatalogItem>>(() => {
    const out: Record<string, StepCatalogItem> = {}
    for (const item of stepCatalog.value) out[item.step_type] = item
    return out
  })

  const activeStep = computed<StepDraft | null>(() => {
    if (!activeStepLoc.value) return null
    const stage = draftStages.value[activeStepLoc.value.stageIndex]
    return stage?.steps[activeStepLoc.value.stepIndex] ?? null
  })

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
    draftStages.value = clonePipelineStages(pipeline.stages as unknown as StageDraft[], catalogMap.value)
    activeStepLoc.value = draftStages.value[0]?.steps.length ? { stageIndex: 0, stepIndex: 0 } : null
    pickerStageIndex.value = null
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
    draftStages.value = clonePipelineStages(tpl.stages, catalogMap.value)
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

  function addStage(): void {
    draftStages.value.push({ name: `阶段 ${draftStages.value.length + 1}：自定义阶段`, steps: [] })
  }

  function removeStage(sIdx: number): void {
    if (draftStages.value.length <= 1) {
      ui.notify('流水线至少需要保留 1 个阶段', 'warning')
      return
    }
    activeStepLoc.value = removeStageAt(draftStages.value, sIdx, activeStepLoc.value)
  }

  function moveStage(sIdx: number, delta: -1 | 1): void {
    if (moveStageItem(draftStages.value, sIdx, delta)) activeStepLoc.value = null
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
    activeStepLoc.value = { stageIndex: sIdx, stepIndex: stage.steps.length - 1 }
    pickerStageIndex.value = null
  }

  function selectStep(stageIndex: number, stepIndex: number): void {
    activeStepLoc.value = { stageIndex, stepIndex }
  }

  function removeStep(stageIndex: number, stepIndex: number): void {
    activeStepLoc.value = removeStepAt(draftStages.value, stageIndex, stepIndex, activeStepLoc.value)
  }

  function moveStep(stageIndex: number, stepIndex: number, delta: -1 | 1): void {
    const next = moveStepItem(draftStages.value, stageIndex, stepIndex, delta)
    if (next) activeStepLoc.value = next
  }

  function isGateStep(stepType: string): boolean {
    return isPipelineGateStep(stepType, catalogMap.value)
  }

  function updateActiveStep(nextStep: StepDraft): void {
    replaceActiveStep(draftStages.value, activeStepLoc.value, nextStep)
  }

  async function loadRunDetail(runId: number): Promise<void> {
    const token = runDetailLatest.begin()
    try {
      const res = (await getPipelineRunDetail(runId)) as RunDetailLike
      if (runDetailLatest.isCurrent(token)) activeRun.value = res
    } catch (err) {
      if (runDetailLatest.isCurrent(token)) ui.notify((err as Error).message || '加载运行详情失败', 'error')
    }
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
        selectSavedPipeline(pList.find((p) => p.id === selectedPipelineId.value) ?? pList[0])
      } else {
        startNewPipeline()
      }

      if (options.focusRunId.value) {
        await loadRunDetail(options.focusRunId.value)
      } else if (rList.length > 0) {
        const targetRunId =
          activeRun.value?.id && rList.some((r) => r.id === activeRun.value?.id) ? activeRun.value.id : rList[0].id
        await loadRunDetail(targetRunId)
      } else {
        activeRun.value = null
      }
    } catch (err) {
      if (builderLatest.isCurrent(token)) ui.notify((err as Error).message || '加载可视化流水线失败', 'error')
    } finally {
      if (builderLatest.isCurrent(token)) loading.value = false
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
      const payload = {
        name: pipelineForm.name.trim(),
        description: pipelineForm.description.trim(),
        template_key: pipelineForm.template_key,
        stages: stagesPayload,
        execution_mode: pipelineForm.execution_mode,
      }
      const saved = selectedPipelineId.value
        ? await updatePipeline(selectedPipelineId.value, payload)
        : await createPipeline({ app_id: appId, ...payload })
      ui.notify(
        selectedPipelineId.value ? `流水线「${saved.name}」已保存` : `可视化流水线「${saved.name}」已创建`,
        'success',
      )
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
    Object.assign(triggerForm, { version_ref: '', change_summary: '', image_tag: '', git_commit: '', change_doc: '' })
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
      options.onRunChanged(run)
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
      const comment = gateInputText.value.trim()
      if (gateMode.value === 'qa') {
        updated = (await qaSignoffPipelineRun(activeRun.value.id, { comment })) as RunDetailLike
        ui.notify('测试二次比对签核通过，已冻结不可篡改 ReleaseBundle', 'success')
      } else if (gateMode.value === 'ops') {
        updated = (await opsApprovePipelineRun(activeRun.value.id, { comment })) as RunDetailLike
        ui.notify('运维生产审批通过，已执行生产镜像晋级与发布', 'success')
      } else if (gateMode.value === 'cancel') {
        updated = (await cancelPipelineRun(activeRun.value.id, { reason: comment })) as RunDetailLike
        ui.notify('流水线运行实例已取消', 'info')
      } else {
        if (!comment) {
          ui.notify('请填写应急回滚原因', 'warning')
          return
        }
        updated = (await rollbackPipelineRun(activeRun.value.id, { reason: comment })) as RunDetailLike
        ui.notify('已执行应急回滚', 'warning')
      }
      activeRun.value = updated
      if (effectiveAppId.value) {
        runs.value = (await listPipelineRuns({ app_id: effectiveAppId.value, limit: 20 })) as RunDetailLike[]
      }
      gateModalOpen.value = false
      options.onRunChanged(updated)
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
    if (Array.isArray(activeRun.value.allowed_actions)) return activeRun.value.allowed_actions.includes('cancel')
    return ['running', 'waiting_qa', 'waiting_approval'].includes(activeRun.value.status)
  })

  const canRollbackActiveRun = computed(() => {
    if (!activeRun.value || !canEditPipeline.value) return false
    if (Array.isArray(activeRun.value.allowed_actions)) return activeRun.value.allowed_actions.includes('rollback')
    return ['waiting_approval', 'succeeded', 'failed'].includes(activeRun.value.status)
  })

  usePolling(async () => {
    if (!activeRun.value) return
    if (['pending', 'running', 'waiting_qa', 'waiting_approval'].includes(activeRun.value.status)) {
      try {
        const steps = await getPipelineRunSteps(activeRun.value.id)
        if (Array.isArray(steps) && activeRun.value) {
          activeRun.value = { ...activeRun.value, steps: steps as unknown as RunDetailLike['steps'] }
        }
      } catch {
        await loadRunDetail(activeRun.value.id)
      }
    }
  }, 2000)

  watch(options.focusRunId, (runId) => {
    if (runId) void loadRunDetail(runId)
  })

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

  return {
    isPipelineLiveEnabled,
    effectiveAppId,
    canEditPipeline,
    templates,
    stepCatalog,
    catalogMap,
    pipelines,
    selectedPipelineId,
    activeRun,
    loading,
    saving,
    triggering,
    actionBusy,
    pipelineForm,
    draftStages,
    activeStepLoc,
    activeStep,
    pickerStageIndex,
    triggerModalOpen,
    triggerForm,
    gateModalOpen,
    gateMode,
    gateInputText,
    canQaSignoffActiveRun,
    canOpsApproveActiveRun,
    canCancelActiveRun,
    canRollbackActiveRun,
    selectSavedPipeline,
    startNewPipeline,
    applyTemplate,
    addStage,
    removeStage,
    moveStage,
    toggleStepPicker,
    addStepFromCatalog,
    selectStep,
    removeStep,
    moveStep,
    isGateStep,
    updateActiveStep,
    loadRunDetail,
    savePipeline,
    openTriggerModal,
    handleTriggerRun,
    openGateModal,
    submitGateAction,
  }
}
