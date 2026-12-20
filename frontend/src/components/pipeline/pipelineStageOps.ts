import type { StageDraft, StepCatalogItem, StepDraft } from '@/components/pipeline/pipelineTypes'

export type StepLoc = { stageIndex: number; stepIndex: number }

export function clonePipelineStages(
  raw: Array<Record<string, unknown>> | StageDraft[] | undefined,
  catalogMap: Record<string, StepCatalogItem>,
): StageDraft[] {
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
          step_name: String(s.step_name ?? catalogMap[String(s.step_type ?? '')]?.label ?? '步骤'),
          config: s.config && typeof s.config === 'object' ? JSON.parse(JSON.stringify(s.config)) : {},
        }
      }),
    }
  })
}

export function isPipelineGateStep(stepType: string, catalogMap: Record<string, StepCatalogItem>): boolean {
  return stepType === 'qa_verify_and_freeze' || stepType === 'ops_approval' || Boolean(catalogMap[stepType]?.is_gate)
}

export function removeStageAt(stages: StageDraft[], sIdx: number, loc: StepLoc | null): StepLoc | null {
  stages.splice(sIdx, 1)
  if (!loc) return null
  if (loc.stageIndex === sIdx) return null
  if (loc.stageIndex > sIdx) return { stageIndex: loc.stageIndex - 1, stepIndex: loc.stepIndex }
  return loc
}

export function moveStageItem(stages: StageDraft[], sIdx: number, delta: -1 | 1): boolean {
  const target = sIdx + delta
  if (target < 0 || target >= stages.length) return false
  const [item] = stages.splice(sIdx, 1)
  stages.splice(target, 0, item)
  return true
}

export function addStepToStage(stage: StageDraft, item: StepCatalogItem): StepLoc {
  stage.steps.push({
    step_type: item.step_type,
    step_name: item.label,
    config: JSON.parse(JSON.stringify(item.default_config ?? {})),
  })
  return { stageIndex: -1, stepIndex: stage.steps.length - 1 }
}

export function removeStepAt(
  stages: StageDraft[],
  stageIndex: number,
  stepIndex: number,
  loc: StepLoc | null,
): StepLoc | null {
  const stage = stages[stageIndex]
  if (!stage) return loc
  stage.steps.splice(stepIndex, 1)
  if (loc?.stageIndex === stageIndex) {
    if (loc.stepIndex === stepIndex) return null
    if (loc.stepIndex > stepIndex) return { stageIndex, stepIndex: loc.stepIndex - 1 }
  }
  return loc
}

export function moveStepItem(
  stages: StageDraft[],
  stageIndex: number,
  stepIndex: number,
  delta: -1 | 1,
): StepLoc | null {
  const stage = stages[stageIndex]
  if (!stage) return null
  const target = stepIndex + delta
  if (target < 0 || target >= stage.steps.length) return null
  const [step] = stage.steps.splice(stepIndex, 1)
  stage.steps.splice(target, 0, step)
  return { stageIndex, stepIndex: target }
}

export function replaceActiveStep(stages: StageDraft[], loc: StepLoc | null, nextStep: StepDraft): void {
  if (!loc) return
  const stage = stages[loc.stageIndex]
  if (!stage) return
  stage.steps.splice(loc.stepIndex, 1, nextStep)
}
