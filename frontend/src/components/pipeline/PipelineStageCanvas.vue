<script setup lang="ts">
import { ArrowDown, ArrowLeft, ArrowRight, ArrowUp, Plus, Trash2, X } from '@lucide/vue'
import type { StageDraft, StepCatalogItem, StepDraft } from '@/components/pipeline/pipelineTypes'

const props = defineProps<{
  draftStages: StageDraft[]
  stepCatalog: StepCatalogItem[]
  catalogMap: Record<string, StepCatalogItem>
  activeStepLoc: { stageIndex: number; stepIndex: number } | null
  pickerStageIndex: number | null
  hasActiveStep: boolean
  loading: boolean
  canEditPipeline: boolean
}>()

const emit = defineEmits<{
  (event: 'addStage'): void
  (event: 'removeStage', stageIndex: number): void
  (event: 'moveStage', stageIndex: number, delta: -1 | 1): void
  (event: 'toggleStepPicker', stageIndex: number): void
  (event: 'addStepFromCatalog', stageIndex: number, item: StepCatalogItem): void
  (event: 'selectStep', stageIndex: number, stepIndex: number): void
  (event: 'removeStep', stageIndex: number, stepIndex: number): void
  (event: 'moveStep', stageIndex: number, stepIndex: number, delta: -1 | 1): void
}>()

function roleBadgeText(stepType: string): string {
  const meta = props.catalogMap[stepType]
  if (!meta) return stepType
  return meta.role_hint.toUpperCase()
}

function isGateStep(stepType: string): boolean {
  return (
    stepType === 'qa_verify_and_freeze' || stepType === 'ops_approval' || Boolean(props.catalogMap[stepType]?.is_gate)
  )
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
</script>

<template>
  <div class="surface-card p-4" :class="hasActiveStep ? 'xl:col-span-8' : 'xl:col-span-12'">
    <div class="mb-3 flex items-center justify-between gap-2">
      <div>
        <h3 class="text-xs font-semibold text-ink-strong">可视化阶段泳道编排</h3>
        <p class="text-[11px] text-ink-subtle">点击「+ 添加步骤」点选积木块，点击任意步骤卡片在右侧抽屉配置参数</p>
      </div>
      <button
        v-if="canEditPipeline"
        type="button"
        data-testid="add-stage-btn"
        class="btn btn-secondary btn-sm"
        @click="emit('addStage')"
      >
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
        <div class="mb-2.5 flex items-center gap-1 border-b border-line pb-2">
          <input
            v-model="stage.name"
            type="text"
            aria-label="阶段名称"
            :disabled="!canEditPipeline"
            class="min-w-0 flex-1 rounded-control border border-transparent bg-transparent px-1.5 py-0.5 text-xs font-semibold text-ink-strong focus:border-line focus:bg-surface"
          />
          <template v-if="canEditPipeline">
            <button
              type="button"
              class="rounded p-1 text-ink-subtle hover:bg-surface-hover hover:text-ink"
              title="左移阶段"
              :disabled="sIdx === 0"
              @click="emit('moveStage', sIdx, -1)"
            >
              <ArrowLeft class="h-3 w-3" />
            </button>
            <button
              type="button"
              class="rounded p-1 text-ink-subtle hover:bg-surface-hover hover:text-ink"
              title="右移阶段"
              :disabled="sIdx === draftStages.length - 1"
              @click="emit('moveStage', sIdx, 1)"
            >
              <ArrowRight class="h-3 w-3" />
            </button>
            <button
              type="button"
              class="rounded p-1 text-ink-subtle hover:bg-surface-hover hover:text-status-danger"
              title="删除阶段"
              @click="emit('removeStage', sIdx)"
            >
              <Trash2 class="h-3 w-3" />
            </button>
          </template>
        </div>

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
            @click="emit('selectStep', sIdx, stIdx)"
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
              <div v-if="canEditPipeline" class="flex shrink-0 flex-col gap-0.5" @click.stop>
                <button
                  type="button"
                  class="rounded p-0.5 text-ink-subtle hover:bg-surface-hover"
                  title="上移"
                  :disabled="stIdx === 0"
                  @click="emit('moveStep', sIdx, stIdx, -1)"
                >
                  <ArrowUp class="h-3 w-3" />
                </button>
                <button
                  type="button"
                  class="rounded p-0.5 text-ink-subtle hover:bg-surface-hover"
                  title="下移"
                  :disabled="stIdx === stage.steps.length - 1"
                  @click="emit('moveStep', sIdx, stIdx, 1)"
                >
                  <ArrowDown class="h-3 w-3" />
                </button>
                <button
                  type="button"
                  class="rounded p-0.5 text-ink-subtle hover:text-status-danger"
                  title="移除步骤"
                  @click="emit('removeStep', sIdx, stIdx)"
                >
                  <X class="h-3 w-3" />
                </button>
              </div>
            </div>
          </div>
        </div>

        <div v-if="canEditPipeline" class="mt-3 border-t border-line pt-2">
          <button
            type="button"
            :data-testid="`add-step-btn-${sIdx}`"
            class="btn btn-secondary btn-sm w-full"
            @click="emit('toggleStepPicker', sIdx)"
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
              @click="emit('addStepFromCatalog', sIdx, cat)"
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
</template>
