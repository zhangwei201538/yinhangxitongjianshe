<script setup lang="ts">
import { computed } from 'vue'
import { Play, Plus, Save, Sparkles } from '@lucide/vue'
import PipelineGateModal from '@/components/pipeline/PipelineGateModal.vue'
import PipelineRunMonitor from '@/components/pipeline/PipelineRunMonitor.vue'
import PipelineStageCanvas from '@/components/pipeline/PipelineStageCanvas.vue'
import PipelineStepDrawer from '@/components/pipeline/PipelineStepDrawer.vue'
import PipelineTriggerModal from '@/components/pipeline/PipelineTriggerModal.vue'
import type { RunDetailLike } from '@/components/pipeline/pipelineTypes'
import { usePipelineBuilder } from '@/composables/usePipelineBuilder'

const props = defineProps<{
  appId?: number | null
  focusRunId?: number | null
}>()

const emit = defineEmits<{
  (e: 'run-changed', run: RunDetailLike): void
}>()

const {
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
} = usePipelineBuilder({
  appId: computed(() => props.appId),
  focusRunId: computed(() => props.focusRunId),
  onRunChanged: (run) => emit('run-changed', run),
})
</script>

<template>
  <div class="space-y-4">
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
