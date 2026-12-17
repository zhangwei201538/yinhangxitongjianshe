<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'
import { CheckCircle2, RefreshCw, RotateCcw, ShieldCheck, X } from '@lucide/vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { runStatusMeta, type RunDetailLike } from '@/components/pipeline/pipelineTypes'
import { fmtTime } from '@/utils/time'

const props = defineProps<{
  run: RunDetailLike
  canQaSignoff?: boolean
  canOpsApprove?: boolean
  canCancel: boolean
  canRollback: boolean
}>()

const emit = defineEmits<{
  (event: 'refresh', runId: number): void
  (event: 'openGate', mode: 'qa' | 'ops' | 'rollback' | 'cancel'): void
}>()

const stepsContainerRef = ref<HTMLElement | null>(null)

watch(
  () => (props.run.steps ?? []).map((s) => `${s.id}:${s.status}:${String(s.logs || '').length}`).join('|'),
  () => {
    void nextTick(() => {
      const container = stepsContainerRef.value
      if (!container) return
      const blocks = container.querySelectorAll('pre')
      const last = blocks[blocks.length - 1]
      if (last) last.scrollTop = last.scrollHeight
    })
  },
)
</script>

<template>
  <div data-testid="pipeline-run-monitor" class="surface-card space-y-4 p-4">
    <div class="flex flex-wrap items-center justify-between gap-3 border-b border-line pb-3">
      <div>
        <div class="flex flex-wrap items-center gap-2">
          <h3 class="text-sm font-semibold text-ink-strong">
            运行实例 #{{ run.id }} · <span class="tabular-mono">{{ run.version_ref }}</span>
          </h3>
          <StatusBadge
            :tone="runStatusMeta(run.status).tone"
            :label="runStatusMeta(run.status).label"
          />
          <StatusBadge v-if="run.execution_mode === 'simulation'" tone="warning" label="演练" />
          <span class="rounded border border-line bg-surface-raised px-2 py-0.5 font-mono text-[10px] text-ink-muted">
            {{ run.execution_mode === 'live' ? '真实挂钩 (LIVE)' : '演练 (SIMULATION)' }}
          </span>
        </div>
        <p class="mt-1 text-xs text-ink-muted">
          提交人：{{ run.submitted_by_username || run.triggered_by || '未记录' }} ·
          QA 签核：{{ run.qa_signed_by_username || run.qa_signed_by || '未执行' }} ·
          Ops 审批：{{ run.ops_approved_by_username || run.ops_approved_by || '未执行' }} ·
          开始时间：{{ fmtTime(run.started_at) }}
        </p>
      </div>

      <div class="flex flex-wrap items-center gap-2">
        <button
          type="button"
          class="btn btn-ghost btn-sm"
          @click="emit('refresh', run.id)"
        >
          <RefreshCw class="h-3.5 w-3.5" />
          <span>刷新日志</span>
        </button>
        <button
          v-if="canQaSignoff ?? run.status === 'waiting_qa'"
          type="button"
          data-testid="qa-signoff-btn"
          class="btn btn-primary btn-sm"
          @click="emit('openGate', 'qa')"
        >
          <CheckCircle2 class="h-3.5 w-3.5" />
          <span>测试二次比对签核</span>
        </button>
        <button
          v-if="canOpsApprove ?? run.status === 'waiting_approval'"
          type="button"
          data-testid="ops-approve-btn"
          class="btn btn-primary btn-sm"
          @click="emit('openGate', 'ops')"
        >
          <ShieldCheck class="h-3.5 w-3.5" />
          <span>运维审批并生产发布</span>
        </button>
        <button
          v-if="canCancel"
          type="button"
          data-testid="cancel-run-btn"
          class="btn btn-secondary btn-sm"
          @click="emit('openGate', 'cancel')"
        >
          <X class="h-3.5 w-3.5" />
          <span>取消运行</span>
        </button>
        <button
          v-if="canRollback"
          type="button"
          data-testid="rollback-run-btn"
          class="btn btn-danger btn-sm"
          @click="emit('openGate', 'rollback')"
        >
          <RotateCcw class="h-3.5 w-3.5" />
          <span>回滚</span>
        </button>
      </div>
    </div>

    <div ref="stepsContainerRef" class="space-y-2.5">
      <div
        v-for="step in run.steps ?? []"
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
            <StatusBadge v-if="step.simulated === true" tone="warning" label="演练" />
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
</template>
