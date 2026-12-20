<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import {
  downloadDrBcmReport,
  executeDrBcmStep,
  fetchDrBcmSystems,
  triggerDrBcmFailback,
  type DrBcmRunbookStep,
  type DrBcmSystemItem,
} from '@/api/round3Subsystems'
import { useUiStore } from '@/stores/ui'

const ui = useUiStore()
const loading = ref(false)
const systems = ref<DrBcmSystemItem[]>([])
const steps = ref<DrBcmRunbookStep[]>([])
const notice = ref('')

const timerRunning = ref(false)
const elapsedSeconds = ref(0)
let drillTimer: number | null = null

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
    steps.value = res.steps
    notice.value = res.source === 'unavailable' ? res.message || '未配置 / 待采集' : ''
  } finally {
    loading.value = false
  }
}

async function runStep(step: DrBcmRunbookStep): Promise<void> {
  try {
    await executeDrBcmStep(step.id)
    step.status = 'done'
    ui.notify(`切换步骤「${step.title}」执行成功`, 'success')
  } catch (err) {
    ui.notify((err as Error).message || '执行切换步骤失败', 'error')
  }
}

async function handleFailback(): Promise<void> {
  const confirmed = await ui.confirmDialog({
    title: '确认执行一键回切',
    message: '回切将把流量从灾备中心切回主中心，请确认业务校验窗口已就绪。',
    confirmText: '确认回切',
    danger: true,
  })
  if (!confirmed) return
  try {
    await triggerDrBcmFailback('演练完成手动确认回切')
    ui.notify('已下发灾备回切指令', 'success')
    await loadData()
  } catch (err) {
    ui.notify((err as Error).message || '回切接口暂未接入', 'error')
  }
}

async function handleDownloadReport(): Promise<void> {
  try {
    await downloadDrBcmReport()
    ui.notify('已发起演练合规报告下载', 'info')
  } catch (err) {
    ui.notify((err as Error).message || '报告下载失败（请确认后端已生成报告）', 'error')
  }
}

function metricText(val: number | null): string {
  return typeof val === 'number' ? `${val} 分钟` : '待采集'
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
        <button type="button" class="bank-btn" @click="handleDownloadReport">下载合规报告</button>
        <button type="button" class="bank-btn bank-btn-danger" @click="handleFailback">一键回切</button>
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
              <th>系统</th>
              <th>等级</th>
              <th>RTO 目标 / 实测</th>
              <th>RPO 目标 / 实测</th>
              <th>最近演练</th>
              <th>状态</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="sys in systems" :key="sys.id">
              <td>{{ sys.system_name }}（{{ sys.system_code }}）</td>
              <td>{{ sys.tier }}</td>
              <td>{{ metricText(sys.rto_target_min) }} / {{ metricText(sys.rto_actual_min) }}</td>
              <td>{{ metricText(sys.rpo_target_min) }} / {{ metricText(sys.rpo_actual_min) }}</td>
              <td class="mono">{{ sys.last_drill_at || '待采集' }}</td>
              <td>
                <span class="bank-badge" :class="sys.status === 'compliant' ? 'is-ok' : 'is-warn'">
                  {{ sys.status === 'compliant' ? '达标' : sys.status === 'warning' ? '关注' : '未核验' }}
                </span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <div class="bcm-panel">
      <h2>标准化切换 Runbook 分步执行</h2>
      <div v-if="steps.length === 0" class="bcm-empty">未配置切换 Runbook 步骤。</div>
      <ol v-else class="bcm-steps">
        <li v-for="(step, idx) in steps" :key="step.id" class="bcm-step">
          <div class="bcm-step-main">
            <strong>{{ idx + 1 }}. {{ step.title }}</strong>
            <span class="bcm-step-meta">责任人：{{ step.owner || '待指定' }} · 状态：{{ step.status }}</span>
          </div>
          <button
            type="button"
            class="bank-btn bank-btn-primary"
            :disabled="step.status === 'done'"
            @click="runStep(step)"
          >
            {{ step.status === 'done' ? '已完成' : '执行步骤' }}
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
</style>
