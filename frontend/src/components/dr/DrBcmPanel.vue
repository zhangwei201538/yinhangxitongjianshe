<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  downloadDrBcmReport,
  executeDrBcmStep,
  fetchDrBcmSystems,
  triggerDrBcmFailback,
  type DrBcmExecutionItem,
  type DrBcmRunbookItem,
  type DrBcmRunbookStep,
  type DrBcmSystemItem,
} from '@/api/drBcm'
import { useUiStore } from '@/stores/ui'

const ui = useUiStore()
const loading = ref(false)
const acting = ref(false)
const systems = ref<DrBcmSystemItem[]>([])
const runbooks = ref<DrBcmRunbookItem[]>([])
const executions = ref<DrBcmExecutionItem[]>([])
const selectedTargetId = ref<number | null>(null)
const selectedRunbookId = ref<number | null>(null)
const selectedExecutionId = ref<number | null>(null)
const notice = ref('')

const timerRunning = ref(false)
const elapsedSeconds = ref(0)
let drillTimer: number | null = null

const filteredRunbooks = computed(() => {
  if (selectedTargetId.value === null) return runbooks.value
  const matched = runbooks.value.filter((rb) => rb.target_id === selectedTargetId.value || rb.target_id === null)
  return matched.length ? matched : runbooks.value
})

const filteredExecutions = computed(() => {
  let list = executions.value
  if (selectedTargetId.value !== null) {
    const byTarget = list.filter((ex) => ex.target_id === selectedTargetId.value)
    if (byTarget.length) list = byTarget
  }
  if (selectedRunbookId.value !== null) {
    const byRunbook = list.filter((ex) => ex.runbook_id === selectedRunbookId.value)
    if (byRunbook.length) list = byRunbook
  }
  return list
})

const selectedRunbook = computed(
  () => filteredRunbooks.value.find((rb) => rb.id === selectedRunbookId.value) ?? filteredRunbooks.value[0] ?? null,
)

const selectedExecution = computed(() => executions.value.find((ex) => ex.id === selectedExecutionId.value) ?? null)

const activeSteps = computed<DrBcmRunbookStep[]>(() => {
  if (selectedExecution.value) return selectedExecution.value.steps
  return selectedRunbook.value?.steps ?? []
})

const canAdvanceSelectedExecution = computed(() => selectedExecution.value?.status === 'running')
const canRollbackSelectedExecution = computed(
  () =>
    selectedExecution.value !== null &&
    (selectedExecution.value.status === 'switched' || selectedExecution.value.status === 'verifying'),
)

const nextPendingStepNo = computed<number | null>(() => {
  if (!selectedExecution.value) return null
  const pending = selectedExecution.value.steps.find((s) => s.status !== 'passed')
  return pending ? pending.step_no : null
})

function syncSelectionDefaults(): void {
  if (selectedTargetId.value === null || !systems.value.some((s) => s.id === selectedTargetId.value)) {
    selectedTargetId.value = systems.value[0]?.id ?? null
  }
  if (selectedRunbookId.value === null || !filteredRunbooks.value.some((r) => r.id === selectedRunbookId.value)) {
    selectedRunbookId.value = filteredRunbooks.value[0]?.id ?? null
  }
  if (selectedExecutionId.value === null || !executions.value.some((ex) => ex.id === selectedExecutionId.value)) {
    const preferred =
      filteredExecutions.value.find((ex) => ex.status === 'running') ?? filteredExecutions.value[0] ?? null
    selectedExecutionId.value = preferred?.id ?? null
  }
}

watch([selectedTargetId, selectedRunbookId], () => {
  if (selectedRunbookId.value !== null && !filteredRunbooks.value.some((r) => r.id === selectedRunbookId.value)) {
    selectedRunbookId.value = filteredRunbooks.value[0]?.id ?? null
  }
  if (
    selectedExecutionId.value !== null &&
    filteredExecutions.value.length > 0 &&
    !filteredExecutions.value.some((ex) => ex.id === selectedExecutionId.value)
  ) {
    selectedExecutionId.value = filteredExecutions.value[0]?.id ?? null
  }
})

const formattedTimer = computed(() => {
  const m = Math.floor(elapsedSeconds.value / 60)
  const s = elapsedSeconds.value % 60
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
})

function toggleTimer(): void {
  if (timerRunning.value) {
    if (drillTimer !== null) window.clearInterval(drillTimer)
    drillTimer = null
    timerRunning.value = false
    return
  }
  timerRunning.value = true
  drillTimer = window.setInterval(() => {
    elapsedSeconds.value += 1
  }, 1000)
}

function resetTimer(): void {
  if (drillTimer !== null) window.clearInterval(drillTimer)
  drillTimer = null
  timerRunning.value = false
  elapsedSeconds.value = 0
}

async function loadData(): Promise<void> {
  loading.value = true
  try {
    const res = await fetchDrBcmSystems()
    systems.value = res.systems
    runbooks.value = res.runbooks
    executions.value = res.executions
    notice.value = res.source === 'unavailable' ? res.message || '未配置 / 待采集' : ''
    syncSelectionDefaults()
  } finally {
    loading.value = false
  }
}

function canAdvanceStep(step: DrBcmRunbookStep): boolean {
  if (!canAdvanceSelectedExecution.value) return false
  if (step.status === 'passed') return false
  return nextPendingStepNo.value === step.step_no
}

async function runStep(step: DrBcmRunbookStep): Promise<void> {
  const exec = selectedExecution.value
  if (!exec || exec.status !== 'running') {
    ui.notify('仅处于 running 状态的演练执行单允许推进步骤', 'warning')
    return
  }
  acting.value = true
  try {
    await executeDrBcmStep(exec.id, step.step_no)
    ui.notify(`演练 #${exec.id} 步骤 ${step.step_no}「${step.name}」推进成功`, 'success')
    await loadData()
  } catch (err) {
    ui.notify((err as Error).message || '执行切换步骤失败', 'error')
  } finally {
    acting.value = false
  }
}

async function handleFailback(): Promise<void> {
  const exec = selectedExecution.value
  if (!exec || !canRollbackSelectedExecution.value) {
    ui.notify('仅处于 switched / verifying 状态的演练执行单允许一键回切', 'warning')
    return
  }
  const confirmed = await ui.confirmDialog({
    title: '确认执行一键回切',
    message: `确认对演练 ${exec.code} (#${exec.id}) 执行回切吗？回切将把流量从灾备中心切回主中心。`,
    confirmText: '确认回切',
    danger: true,
  })
  if (!confirmed) return
  acting.value = true
  try {
    await triggerDrBcmFailback(exec.id, '演练完成手动确认回切')
    ui.notify(`已对演练 #${exec.id} 下发灾备回切指令`, 'success')
    await loadData()
  } catch (err) {
    ui.notify((err as Error).message || '回切失败', 'error')
  } finally {
    acting.value = false
  }
}

async function handleDownloadReport(): Promise<void> {
  const exec = selectedExecution.value
  if (!exec) {
    ui.notify('请先选择一个演练执行单', 'warning')
    return
  }
  try {
    await downloadDrBcmReport(exec.id)
    ui.notify(`已发起演练 #${exec.id} 合规报告下载`, 'info')
  } catch (err) {
    ui.notify((err as Error).message || '报告下载失败', 'error')
  }
}

function secondsText(val: number | null): string {
  return typeof val === 'number' ? `${val} 秒` : '待采集'
}

function drillStatusLabel(sys: DrBcmSystemItem): string {
  if (sys.last_drill_passed === true || sys.last_drill_status === 'passed') return '达标'
  if (sys.last_drill_passed === false || sys.last_drill_status === 'failed') return '未达标'
  if (sys.last_drill_status) return sys.last_drill_status
  return '未核验'
}

function executionStatusLabel(status: string): string {
  const map: Record<string, string> = {
    planned: '已计划 (planned)',
    running: '演练中 (running)',
    switched: '已切流 (switched)',
    verifying: '校验中 (verifying)',
    completed: '已完成 (completed)',
    rolled_back: '已回切 (rolled_back)',
    aborted: '已中止 (aborted)',
  }
  return map[status] || status
}

onMounted(() => {
  void loadData()
})

onBeforeUnmount(() => {
  if (drillTimer !== null) window.clearInterval(drillTimer)
})
</script>

<template>
  <section class="bcm-page" aria-label="业务连续性与灾备演练工作台" data-testid="dr-bcm-panel">
    <div class="bcm-head">
      <div>
        <p class="bcm-kicker">银行容灾视角 · BCM / DR</p>
        <h1>核心/重要系统 RTO/RPO 与灾备切换演练</h1>
      </div>
      <div class="bcm-actions">
        <div class="bcm-timer" data-testid="dr-bcm-timer">演练计时：{{ formattedTimer }}</div>
        <button type="button" class="bank-btn" @click="toggleTimer">{{ timerRunning ? '暂停' : '开始计时' }}</button>
        <button type="button" class="bank-btn" @click="resetTimer">重置</button>
        <button type="button" class="bank-btn" data-testid="dr-refresh-btn" :disabled="loading" @click="loadData">
          刷新
        </button>
        <button
          type="button"
          class="bank-btn"
          data-testid="dr-download-report-btn"
          :disabled="!selectedExecution || acting"
          @click="handleDownloadReport"
        >
          下载合规报告
        </button>
        <button
          type="button"
          class="bank-btn bank-btn-danger"
          data-testid="dr-rollback-btn"
          :disabled="!canRollbackSelectedExecution || acting"
          @click="handleFailback"
        >
          一键回切
        </button>
      </div>
    </div>

    <div v-if="notice" class="bcm-notice">{{ notice }}</div>

    <div class="bcm-panel">
      <h2>RTO / RPO 指标达标矩阵</h2>
      <div v-if="loading" class="bcm-empty">正在加载容灾指标…</div>
      <div v-else-if="systems.length === 0" class="bcm-empty">未配置 / 待采集：暂无系统容灾 RTO/RPO 指标。</div>
      <div v-else class="bcm-table-wrap">
        <table class="bank-table">
          <thead>
            <tr>
              <th>系统与目标编码</th>
              <th>等级</th>
              <th>RTO 目标</th>
              <th>RPO 目标</th>
              <th>最近演练</th>
              <th>达标状态</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="sys in systems" :key="sys.id">
              <td>
                <strong>{{ sys.application_name }}</strong>
                <span class="mono">（{{ sys.code }} / {{ sys.application }}）</span>
              </td>
              <td>{{ sys.system_tier_label || sys.system_tier }}</td>
              <td>{{ secondsText(sys.rto_seconds) }}</td>
              <td>{{ secondsText(sys.rpo_seconds) }}</td>
              <td class="mono">{{ sys.last_drill_at || '待采集' }}</td>
              <td>
                <span
                  class="bank-badge"
                  :class="
                    sys.last_drill_passed === true ? 'is-ok' : sys.last_drill_passed === false ? 'is-bad' : 'is-warn'
                  "
                >
                  {{ drillStatusLabel(sys) }}
                </span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <div class="bcm-panel">
      <h2>演练上下文选择（目标 → Runbook → 执行单）</h2>
      <div class="bcm-selector-grid">
        <label class="bcm-field">
          <span>灾备目标</span>
          <select
            :value="selectedTargetId ?? ''"
            data-testid="dr-target-select"
            @change="
              selectedTargetId = ($event.target as HTMLSelectElement).value
                ? Number(($event.target as HTMLSelectElement).value)
                : null
            "
          >
            <option value="">全部目标</option>
            <option v-for="sys in systems" :key="sys.id" :value="sys.id">
              {{ sys.application_name }} ({{ sys.code }})
            </option>
          </select>
        </label>
        <label class="bcm-field">
          <span>切换 Runbook</span>
          <select
            :value="selectedRunbookId ?? ''"
            data-testid="dr-runbook-select"
            @change="
              selectedRunbookId = ($event.target as HTMLSelectElement).value
                ? Number(($event.target as HTMLSelectElement).value)
                : null
            "
          >
            <option value="">请选择 Runbook</option>
            <option v-for="rb in filteredRunbooks" :key="rb.id" :value="rb.id">
              {{ rb.name }} ({{ rb.code }} {{ rb.version }})
            </option>
          </select>
        </label>
        <label class="bcm-field">
          <span>当前演练执行单</span>
          <select
            :value="selectedExecutionId ?? ''"
            data-testid="dr-execution-select"
            @change="
              selectedExecutionId = ($event.target as HTMLSelectElement).value
                ? Number(($event.target as HTMLSelectElement).value)
                : null
            "
          >
            <option value="">请选择演练执行单</option>
            <option v-for="ex in filteredExecutions" :key="ex.id" :value="ex.id">
              #{{ ex.id }} {{ ex.code }} · {{ executionStatusLabel(ex.status) }}
            </option>
          </select>
        </label>
      </div>
      <p v-if="selectedExecution" class="bcm-step-meta" data-testid="dr-execution-summary">
        当前执行单：#{{ selectedExecution.id }} {{ selectedExecution.code }} · 状态：{{
          executionStatusLabel(selectedExecution.status)
        }}
        · 实测 RTO/RPO：{{ secondsText(selectedExecution.actual_rto_seconds) }} /
        {{ secondsText(selectedExecution.actual_rpo_seconds) }}
      </p>
      <p v-else class="bcm-step-meta">未选中演练执行单：步骤推进、一键回切与报告下载已禁用。</p>
    </div>

    <div class="bcm-panel">
      <h2>标准化切换 Runbook 分步执行</h2>
      <div v-if="activeSteps.length === 0" class="bcm-empty">未配置切换 Runbook 步骤。</div>
      <ol v-else class="bcm-steps">
        <li v-for="step in activeSteps" :key="`${selectedExecution?.id ?? 'rb'}-${step.step_no}`" class="bcm-step">
          <div class="bcm-step-main">
            <strong>{{ step.step_no }}. {{ step.name }}</strong>
            <span class="bcm-step-meta">
              角色：{{ step.executor_role || '待指定' }} · 状态：{{ step.status }}
              <span v-if="step.executed_by"> · 执行人：{{ step.executed_by }}</span>
            </span>
          </div>
          <button
            type="button"
            class="bank-btn bank-btn-primary"
            :data-testid="`dr-step-advance-${step.step_no}`"
            :disabled="!canAdvanceStep(step) || acting"
            @click="runStep(step)"
          >
            {{ step.status === 'passed' ? '已通过' : '推进步骤' }}
          </button>
        </li>
      </ol>
    </div>
  </section>
</template>

<style scoped>
.bcm-page {
  display: flex;
  flex-direction: column;
  gap: 14px;
  max-width: 100%;
  overflow-x: hidden;
}

.bcm-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.bcm-kicker {
  margin: 0;
  font-size: 11px;
  font-weight: 700;
  color: #8e1b1d;
}

.bcm-head h1 {
  margin: 2px 0 0;
  font-size: 18px;
  font-weight: 800;
}

.bcm-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.bcm-timer {
  font-family: ui-monospace, monospace;
  font-size: 12px;
  font-weight: 700;
  padding: 5px 10px;
  border: 1px solid #111111;
  border-radius: 4px;
  background: #f9fafb;
}

.bcm-panel {
  background: #ffffff;
  border: 1px solid #d1d5db;
  border-radius: 6px;
  padding: 14px;
  min-width: 0;
}

.bcm-panel h2 {
  margin: 0 0 10px;
  font-size: 14px;
  font-weight: 800;
}

.bcm-table-wrap {
  width: 100%;
  overflow-x: auto;
}

.bcm-notice {
  background: #fffbeb;
  border: 1px solid #f59e0b;
  color: #92400e;
  border-radius: 4px;
  padding: 8px 10px;
  font-size: 12px;
}

.bcm-empty {
  color: #6b7280;
  font-size: 12px;
  padding: 12px 0;
}

.bcm-steps {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.bcm-step {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  border: 1px solid #e5e7eb;
  border-radius: 6px;
  padding: 10px;
}

.bcm-step-main {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 13px;
  min-width: 0;
  overflow-wrap: anywhere;
}

.bcm-step-meta {
  font-size: 12px;
  color: #4b5563;
}

.bcm-selector-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
  gap: 10px;
  margin-bottom: 8px;
}

.bcm-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
}

.bcm-field select {
  border: 1px solid #d1d5db;
  border-radius: 4px;
  padding: 6px 8px;
  font-size: 12px;
}
</style>
