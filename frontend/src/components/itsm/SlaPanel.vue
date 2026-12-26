<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { itsmPortalApi, type SlaCalendarRecord, type SlaPolicyRecord, type SlaTrackerRecord } from '@/api/itsmPortal'
import BaseModal from '@/components/BaseModal.vue'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import { formatServerSeconds, itsmErrorText } from '@/utils/itsmWorkbench'

const WEEKDAY_KEYS = [
  { key: 'mon', label: '周一' },
  { key: 'tue', label: '周二' },
  { key: 'wed', label: '周三' },
  { key: 'thu', label: '周四' },
  { key: 'fri', label: '周五' },
  { key: 'sat', label: '周六' },
  { key: 'sun', label: '周日' },
] as const

const auth = useAuthStore()
const ui = useUiStore()
const canWrite = computed(() => auth.can('operator'))

const loading = ref(false)
const acting = ref(false)
const loadError = ref('')
const actionError = ref('')
const actionMsg = ref('')

const trackers = ref<SlaTrackerRecord[]>([])
const policies = ref<SlaPolicyRecord[]>([])
const calendars = ref<SlaCalendarRecord[]>([])
const lastEscalations = ref<string[]>([])

function calendarLabel(id: number): string {
  const cal = calendars.value.find((c) => c.id === id)
  return cal ? `${cal.code}（${cal.timezone}）` : `#${id}`
}

function weeklySummary(cal: SlaCalendarRecord): string {
  const parts: string[] = []
  for (const d of WEEKDAY_KEYS) {
    const windows = cal.weekly_schedule?.[d.key]
    if (Array.isArray(windows) && windows.length) {
      parts.push(`${d.label} ${windows.map((w) => `${w[0]}-${w[1]}`).join(',')}`)
    }
  }
  return parts.join('；') || '无工作时段'
}

async function loadAll() {
  loading.value = true
  loadError.value = ''
  try {
    const [trk, pol, cal] = await Promise.all([
      itsmPortalApi.listSlaTrackers(),
      itsmPortalApi.listSlaPolicies(),
      itsmPortalApi.listSlaCalendars(),
    ])
    trackers.value = trk.items || []
    policies.value = pol.items || []
    calendars.value = cal.items || []
  } catch (err) {
    loadError.value = itsmErrorText(err, 'SLA 数据加载失败')
  } finally {
    loading.value = false
  }
}

function upsertTracker(updated: SlaTrackerRecord) {
  const exists = trackers.value.some((t) => t.id === updated.id)
  trackers.value = exists
    ? trackers.value.map((t) => (t.id === updated.id ? updated : t))
    : [updated, ...trackers.value]
}

async function evaluateTracker(t: SlaTrackerRecord) {
  actionError.value = ''
  acting.value = true
  try {
    const updated = await itsmPortalApi.evaluateSlaTracker(t.id)
    upsertTracker(updated)
    const extra = updated as unknown as { new_escalations?: unknown[] }
    lastEscalations.value = Array.isArray(extra.new_escalations)
      ? extra.new_escalations.map((item) => JSON.stringify(item))
      : []
    actionMsg.value = `服务端已按业务日历重算 tracker #${t.id}：状态 ${updated.state}，剩余 ${formatServerSeconds(updated.remaining_seconds)}`
  } catch (err) {
    actionError.value = itsmErrorText(err, 'SLA 重算失败')
  } finally {
    acting.value = false
  }
}

const pauseOpen = ref(false)
const pauseReason = ref('')
const pauseTarget = ref<SlaTrackerRecord | null>(null)
const pauseError = ref('')

function openPause(t: SlaTrackerRecord) {
  pauseTarget.value = t
  pauseReason.value = ''
  pauseError.value = ''
  pauseOpen.value = true
}

async function submitPause() {
  pauseError.value = ''
  if (!pauseTarget.value) return
  if (!pauseReason.value.trim()) {
    pauseError.value = '暂停必须填写原因（pause_reason）。'
    return
  }
  acting.value = true
  try {
    const updated = await itsmPortalApi.pauseSlaTracker(pauseTarget.value.id, pauseReason.value.trim())
    upsertTracker(updated)
    pauseOpen.value = false
    actionMsg.value = `Tracker #${updated.id} 已暂停（原因：${updated.pause_reason || pauseReason.value.trim()}）`
  } catch (err) {
    pauseError.value = itsmErrorText(err, '暂停 SLA 失败')
  } finally {
    acting.value = false
  }
}

async function resumeTracker(t: SlaTrackerRecord) {
  actionError.value = ''
  const ok = await ui.confirmDialog({
    title: '恢复 SLA 计时',
    message: `确认恢复 tracker #${t.id}（${t.subject_type}#${t.subject_id}）的业务计时？`,
    confirmText: '确认恢复',
  })
  if (!ok) return
  acting.value = true
  try {
    const updated = await itsmPortalApi.resumeSlaTracker(t.id)
    upsertTracker(updated)
    actionMsg.value = `Tracker #${t.id} 已恢复计时`
  } catch (err) {
    actionError.value = itsmErrorText(err, '恢复 SLA 失败')
  } finally {
    acting.value = false
  }
}

// Start tracker modal
const startOpen = ref(false)
const startError = ref('')
const startForm = reactive({
  policyId: '',
  subjectType: 'problem' as 'problem' | 'improvement' | 'knowledge',
  subjectId: '',
})

async function submitStart() {
  startError.value = ''
  const pid = Number(startForm.policyId)
  const sid = Number(startForm.subjectId)
  if (!Number.isInteger(pid) || pid < 1 || !Number.isInteger(sid) || sid < 1) {
    startError.value = '请选择 SLA 策略并填写正整数业务对象 ID（如问题单数字 ID）。'
    return
  }
  acting.value = true
  try {
    const created = await itsmPortalApi.startSlaTracker({
      policy_id: pid,
      subject_type: startForm.subjectType,
      subject_id: sid,
    })
    upsertTracker(created)
    startOpen.value = false
    actionMsg.value = `已为 ${startForm.subjectType}#${startForm.subjectId} 启动服务端业务日历 SLA 计时`
  } catch (err) {
    startError.value = itsmErrorText(err, '启动 SLA tracker 失败')
  } finally {
    acting.value = false
  }
}

// Calendar creation modal
const calOpen = ref(false)
const calError = ref('')
const calForm = reactive({
  code: '',
  name: '',
  timezone: 'Asia/Shanghai',
  startTime: '09:00',
  endTime: '17:00',
  days: ['mon', 'tue', 'wed', 'thu', 'fri'] as string[],
})

async function submitCalendar() {
  calError.value = ''
  if (!calForm.code.trim() || !calForm.name.trim() || calForm.days.length === 0) {
    calError.value = '请填写日历编码、名称并至少选择一个工作日。'
    return
  }
  const schedule: Record<string, Array<[string, string]>> = {}
  for (const d of calForm.days) schedule[d] = [[calForm.startTime, calForm.endTime]]
  acting.value = true
  try {
    await itsmPortalApi.createSlaCalendar({
      code: calForm.code.trim(),
      name: calForm.name.trim(),
      timezone: calForm.timezone.trim() || 'Asia/Shanghai',
      weekly_schedule: schedule,
    })
    calOpen.value = false
    actionMsg.value = '业务日历已创建'
    const cal = await itsmPortalApi.listSlaCalendars()
    calendars.value = cal.items || []
  } catch (err) {
    calError.value = itsmErrorText(err, '创建业务日历失败')
  } finally {
    acting.value = false
  }
}

// Policy creation modal
const polOpen = ref(false)
const polError = ref('')
const polForm = reactive({
  code: '',
  name: '',
  severity: 'P2',
  responseMinutes: 60,
  resolutionMinutes: 480,
  calendarId: '',
})

async function submitPolicy() {
  polError.value = ''
  const calId = Number(polForm.calendarId)
  if (!polForm.code.trim() || !polForm.name.trim() || !Number.isInteger(calId) || calId < 1) {
    polError.value = '请填写策略编码、名称并选择业务日历。'
    return
  }
  if (Number(polForm.resolutionMinutes) < Number(polForm.responseMinutes)) {
    polError.value = '解决时长 resolution_minutes 不能小于响应时长 response_minutes。'
    return
  }
  acting.value = true
  try {
    await itsmPortalApi.createSlaPolicy({
      code: polForm.code.trim(),
      name: polForm.name.trim(),
      severity: polForm.severity,
      response_minutes: Number(polForm.responseMinutes),
      resolution_minutes: Number(polForm.resolutionMinutes),
      calendar_id: calId,
    })
    polOpen.value = false
    actionMsg.value = 'SLA 策略已创建'
    const pol = await itsmPortalApi.listSlaPolicies()
    policies.value = pol.items || []
  } catch (err) {
    polError.value = itsmErrorText(err, '创建 SLA 策略失败')
  } finally {
    acting.value = false
  }
}

onMounted(() => {
  void loadAll()
})
</script>

<template>
  <div class="itsm-panel sla-panel" data-testid="sla-panel">
    <div class="bank-card">
      <div class="bank-card-head">
        <div>
          <h2>SLA 服务级别业务日历视图</h2>
          <span class="bank-card-meta"
            >剩余时间、暂停、逾期与升级全部由服务端业务日历计算，禁止前端 wall-clock 直减</span
          >
        </div>
        <div class="itsm-actions">
          <button type="button" class="bank-btn is-sm" data-testid="sla-refresh-btn" @click="loadAll">刷新</button>
          <button
            v-if="canWrite"
            type="button"
            class="bank-btn is-sm is-primary"
            :disabled="policies.length === 0"
            data-testid="sla-start-btn"
            @click="startOpen = true"
          >
            启动 SLA 计时
          </button>
        </div>
      </div>

      <div v-if="loadError" class="sla-error" role="alert" data-testid="sla-load-error">{{ loadError }}</div>
      <p v-if="actionMsg" class="sla-ok" role="status" data-testid="sla-action-msg">{{ actionMsg }}</p>
      <p v-if="actionError" class="sla-error" role="alert" data-testid="sla-action-error">{{ actionError }}</p>

      <div v-if="policies.length === 0 && !loading" class="bank-empty" data-testid="sla-unconfigured-banner">
        未配置 SLA 策略或业务日历（unconfigured）：系统不会用前端时间伪造剩余时间，请先配置业务日历与 SLA 策略。
      </div>

      <div class="itsm-toolbar">
        <span class="bank-muted"
          >策略 {{ policies.length }} 条 · 业务日历 {{ calendars.length }} 个 · 跟踪器 {{ trackers.length }} 个</span
        >
        <div v-if="canWrite" class="itsm-actions sla-toolbar-right">
          <button type="button" class="bank-btn is-sm" data-testid="sla-new-calendar-btn" @click="calOpen = true">
            新建业务日历
          </button>
          <button
            type="button"
            class="bank-btn is-sm"
            :disabled="calendars.length === 0"
            data-testid="sla-new-policy-btn"
            @click="polOpen = true"
          >
            新建 SLA 策略
          </button>
        </div>
      </div>

      <div class="bank-table-wrap">
        <table class="bank-table" data-testid="sla-tracker-table">
          <thead>
            <tr>
              <th>业务对象</th>
              <th>策略 / 业务日历</th>
              <th>业务状态</th>
              <th>服务端剩余时间</th>
              <th>暂停原因</th>
              <th>逾期 / 升级</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="loading">
              <td colspan="7" class="bank-empty">加载中…</td>
            </tr>
            <tr v-else-if="trackers.length === 0">
              <td colspan="7" class="bank-empty">暂无 SLA 跟踪实例</td>
            </tr>
            <tr v-for="t in trackers" :key="t.id" :data-testid="`sla-tracker-row-${t.id}`">
              <td>
                {{ t.subject_type }} #{{ t.subject_id }}
                <div class="bank-muted">tracker #{{ t.id }}</div>
              </td>
              <td>
                {{ t.policy_code }}
                <div class="bank-muted">{{ calendarLabel(t.calendar_id) }}</div>
              </td>
              <td>
                <span class="bank-badge" :class="t.breached ? 'is-bad' : t.paused ? 'is-warn' : 'is-ok'">{{
                  t.state
                }}</span>
              </td>
              <td>
                <strong :data-testid="`sla-remaining-${t.id}`">{{ formatServerSeconds(t.remaining_seconds) }}</strong>
                <div class="bank-muted">已消耗 {{ t.consumed_percent }}%</div>
              </td>
              <td>{{ t.paused ? t.pause_reason || '已暂停（未注明原因）' : '计时中' }}</td>
              <td>
                <span v-if="t.breached" class="bank-badge is-bad">已逾期</span>
                <span v-else class="bank-badge is-ok">未逾期</span>
                <div class="bank-muted">升级等级 L{{ t.escalation_level }}</div>
              </td>
              <td class="itsm-actions">
                <button
                  type="button"
                  class="bank-btn is-sm"
                  :disabled="acting"
                  :data-testid="`sla-eval-${t.id}`"
                  @click="evaluateTracker(t)"
                >
                  重算/评估
                </button>
                <button
                  v-if="canWrite && !t.paused"
                  type="button"
                  class="bank-btn is-sm"
                  :data-testid="`sla-pause-${t.id}`"
                  @click="openPause(t)"
                >
                  暂停
                </button>
                <button
                  v-if="canWrite && t.paused"
                  type="button"
                  class="bank-btn is-sm is-primary"
                  :data-testid="`sla-resume-${t.id}`"
                  @click="resumeTracker(t)"
                >
                  恢复
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <div v-if="lastEscalations.length" class="sla-esc-box" data-testid="sla-escalation-box">
        <strong>本次服务端评估触发的升级：</strong>
        <ul>
          <li v-for="(e, idx) in lastEscalations" :key="idx">{{ e }}</li>
        </ul>
      </div>
    </div>

    <div class="sla-two-col">
      <div class="bank-card">
        <div class="bank-card-head">
          <h3>业务日历（{{ calendars.length }}）</h3>
        </div>
        <div class="bank-table-wrap">
          <table class="bank-table">
            <thead>
              <tr>
                <th>编码 / 名称</th>
                <th>时区</th>
                <th>工作时段</th>
                <th>节假日</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="calendars.length === 0">
                <td colspan="4" class="bank-empty">未配置业务日历</td>
              </tr>
              <tr v-for="c in calendars" :key="c.id">
                <td>
                  <code>{{ c.code }}</code>
                  <div class="bank-muted">{{ c.name }}</div>
                </td>
                <td>{{ c.timezone }}</td>
                <td>{{ weeklySummary(c) }}</td>
                <td>{{ (c.holidays || []).length }} 天</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
      <div class="bank-card">
        <div class="bank-card-head">
          <h3>SLA 策略（{{ policies.length }}）</h3>
        </div>
        <div class="bank-table-wrap">
          <table class="bank-table">
            <thead>
              <tr>
                <th>编码 / 名称</th>
                <th>级别</th>
                <th>响应 / 解决</th>
                <th>日历</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="policies.length === 0">
                <td colspan="4" class="bank-empty">未配置 SLA 策略</td>
              </tr>
              <tr v-for="p in policies" :key="p.id">
                <td>
                  <code>{{ p.code }}</code>
                  <div class="bank-muted">{{ p.name }}</div>
                </td>
                <td>{{ p.severity }}</td>
                <td>{{ p.response_minutes }}m / {{ p.resolution_minutes }}m</td>
                <td>{{ calendarLabel(p.calendar_id) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>

    <BaseModal v-if="startOpen" title="启动 SLA 业务日历计时" @close="startOpen = false">
      <div class="itsm-form-stack">
        <label>SLA 策略</label>
        <select v-model="startForm.policyId" class="bank-select" data-testid="sla-start-policy">
          <option value="" disabled>选择策略</option>
          <option v-for="p in policies" :key="p.id" :value="String(p.id)">{{ p.code }} · {{ p.name }}</option>
        </select>
        <label>业务对象类型</label>
        <select v-model="startForm.subjectType" class="bank-select" data-testid="sla-start-subject-type">
          <option value="problem">problem（问题单）</option>
          <option value="improvement">improvement（改进项）</option>
          <option value="knowledge">knowledge（知识文章）</option>
        </select>
        <label>业务对象数字 ID（如问题单 ID）</label>
        <input
          v-model="startForm.subjectId"
          type="number"
          min="1"
          class="bank-input"
          data-testid="sla-start-subject-id"
        />
        <p v-if="startError" class="sla-modal-error" role="alert" data-testid="sla-start-error">{{ startError }}</p>
      </div>
      <template #footer>
        <button type="button" class="bank-btn" @click="startOpen = false">取消</button>
        <button
          type="button"
          class="bank-btn is-primary"
          :disabled="acting"
          data-testid="sla-start-submit"
          @click="submitStart"
        >
          启动计时
        </button>
      </template>
    </BaseModal>

    <BaseModal v-if="pauseOpen" title="暂停 SLA 计时（必填原因）" @close="pauseOpen = false">
      <div class="itsm-form-stack">
        <label>暂停原因 pause_reason *</label>
        <textarea v-model="pauseReason" class="bank-textarea" rows="3" data-testid="sla-pause-input"></textarea>
        <p v-if="pauseError" class="sla-modal-error" role="alert" data-testid="sla-pause-error">{{ pauseError }}</p>
      </div>
      <template #footer>
        <button type="button" class="bank-btn" @click="pauseOpen = false">取消</button>
        <button
          type="button"
          class="bank-btn is-primary"
          :disabled="acting"
          data-testid="sla-pause-submit"
          @click="submitPause"
        >
          确认暂停
        </button>
      </template>
    </BaseModal>

    <BaseModal v-if="calOpen" title="新建 SLA 业务日历" @close="calOpen = false">
      <div class="itsm-form-stack">
        <label>日历编码 code *</label>
        <input v-model="calForm.code" class="bank-input" placeholder="WORKDAY-CN" data-testid="sla-cal-code" />
        <label>名称 *</label>
        <input
          v-model="calForm.name"
          class="bank-input"
          placeholder="标准工作日 09:00-17:00"
          data-testid="sla-cal-name"
        />
        <label>时区 timezone</label>
        <input v-model="calForm.timezone" class="bank-input" data-testid="sla-cal-tz" />
        <div class="itsm-grid-2">
          <div><label>开始时间</label><input v-model="calForm.startTime" type="time" class="bank-input" /></div>
          <div><label>结束时间</label><input v-model="calForm.endTime" type="time" class="bank-input" /></div>
        </div>
        <fieldset>
          <legend>工作星期</legend>
          <label v-for="d in WEEKDAY_KEYS" :key="d.key" class="sla-day-label">
            <input v-model="calForm.days" type="checkbox" :value="d.key" />{{ d.label }}
          </label>
        </fieldset>
        <p v-if="calError" class="sla-modal-error" role="alert">{{ calError }}</p>
      </div>
      <template #footer>
        <button type="button" class="bank-btn" @click="calOpen = false">取消</button>
        <button
          type="button"
          class="bank-btn is-primary"
          :disabled="acting"
          data-testid="sla-cal-submit"
          @click="submitCalendar"
        >
          创建日历
        </button>
      </template>
    </BaseModal>

    <BaseModal v-if="polOpen" title="新建 SLA 策略" @close="polOpen = false">
      <div class="itsm-form-stack">
        <label>策略编码 code *</label>
        <input v-model="polForm.code" class="bank-input" data-testid="sla-pol-code" />
        <label>名称 *</label>
        <input v-model="polForm.name" class="bank-input" data-testid="sla-pol-name" />
        <label>严重度</label>
        <input v-model="polForm.severity" class="bank-input" />
        <div class="itsm-grid-2">
          <div>
            <label>响应分钟</label
            ><input v-model.number="polForm.responseMinutes" type="number" min="1" class="bank-input" />
          </div>
          <div>
            <label>解决分钟</label
            ><input v-model.number="polForm.resolutionMinutes" type="number" min="1" class="bank-input" />
          </div>
        </div>
        <label>业务日历</label>
        <select v-model="polForm.calendarId" class="bank-select" data-testid="sla-pol-calendar">
          <option value="" disabled>选择业务日历</option>
          <option v-for="c in calendars" :key="c.id" :value="String(c.id)">{{ c.code }} · {{ c.name }}</option>
        </select>
        <p v-if="polError" class="sla-modal-error" role="alert">{{ polError }}</p>
      </div>
      <template #footer>
        <button type="button" class="bank-btn" @click="polOpen = false">取消</button>
        <button
          type="button"
          class="bank-btn is-primary"
          :disabled="acting"
          data-testid="sla-pol-submit"
          @click="submitPolicy"
        >
          创建策略
        </button>
      </template>
    </BaseModal>
  </div>
</template>

<style scoped>
.itsm-panel {
  --b-line: #c9cdd2;
  --b-ink: #111214;
  --b-muted: #5b6167;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.itsm-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.itsm-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  padding: 10px 14px;
  border-bottom: 1px solid #e2e5e9;
  background: #fafafa;
}
.sla-toolbar-right {
  justify-content: flex-end;
}
.itsm-form-stack {
  --b-line: #c9cdd2;
  --b-ink: #111214;
  --b-muted: #5b6167;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.itsm-grid-2 {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}
.sla-ok {
  margin: 8px 14px 0;
  padding: 8px 12px;
  background: #f0f7f1;
  color: #1f6b2e;
}
.sla-error,
.sla-modal-error {
  margin: 8px 14px;
  padding: 8px 12px;
  background: #fbeded;
  color: #8e1b1d;
  border: 1px solid #dc4446;
}
.sla-modal-error {
  margin: 0;
}
.sla-two-col {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}
.sla-esc-box {
  margin: 0 14px 14px;
  padding: 8px 12px;
  border: 1px solid #d9a400;
  background: #fbf5e6;
  color: #7a5600;
}
.sla-day-label {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-right: 10px;
}
@media (max-width: 900px) {
  .sla-two-col,
  .itsm-grid-2 {
    grid-template-columns: 1fr;
  }
}
</style>
