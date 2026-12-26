<script setup lang="ts">
import { computed, getCurrentInstance, onMounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import {
  fetchChangeMetrics,
  listChangeRequests,
  type ChangeLevel,
  type ChangeMetricsResponse,
  type ChangeRequestItem,
  type ChangeStatus,
  type DataSourceStatus,
} from '@/api/itsm'
import {
  approveChangeRequest,
  closeChangeRequestPvt,
  createChangeRequest,
  executeChangeRequest,
  rejectChangeRequest,
  rollbackChangeRequest,
  startPvtChangeRequest,
  submitChangeRequest,
} from '@/api/itsmPortal'
import DualControlModal, { type DualControlConfirmPayload } from '@/components/DualControlModal.vue'
import MobileActionBar, { type MobileActionItem } from '@/components/MobileActionBar.vue'
import ChangeCalendarView from '@/components/itsm/ChangeCalendarView.vue'
import ChangeRequestCreateForm, { type ChangeRequestFormState } from '@/components/itsm/ChangeRequestCreateForm.vue'
import ChangeRequestDetail from '@/components/itsm/ChangeRequestDetail.vue'
import ChangeWorkflowExtras from '@/components/itsm/ChangeWorkflowExtras.vue'
import { useFormDraft } from '@/composables/useFormDraft'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'

const auth = useAuthStore()
const ui = useUiStore()
const hasRouter = Boolean(getCurrentInstance()?.appContext.config.globalProperties.$route)
const route = hasRouter ? useRoute() : null
const canWrite = computed(() => auth.can('operator'))
const isAdmin = computed(() => auth.isAdmin)

const activeSubView = ref<'list' | 'calendar'>('list')
const metrics = ref<ChangeMetricsResponse | null>(null)
const loading = ref(false)
const acting = ref(false)
const source = ref<DataSourceStatus>('live')
const statusNote = ref('')
const items = ref<ChangeRequestItem[]>([])
const selectedId = ref<number | null>(null)
const deepLinkError = ref('')
const formOpen = ref(false)
const formError = ref('')
const actionError = ref('')
const rejectComment = ref('')
const pvtNote = ref('')
const rollbackReason = ref('')
const dualModalOpen = ref(false)

const formDefaults: ChangeRequestFormState = {
  title: '',
  app_code: 'CBS',
  app_tier: 'A',
  change_level: 'major',
  impact_summary: '',
  rollback_plan: '',
  planned_window_start: '2026-12-20T01:00',
  planned_window_end: '2026-12-20T02:00',
  freeze_exemption_ref: '',
  cab_approvers_text: '',
}
const form = reactive<ChangeRequestFormState>({ ...formDefaults })
const { restored: crDraftRestored, clearDraft: clearCrDraft } = useFormDraft({
  username: () => auth.user?.username || 'anonymous',
  routePath: () => (typeof window !== 'undefined' ? window.location.pathname : '/itsm'),
  formId: 'change-request-create',
  form: form as unknown as Record<string, unknown>,
  defaults: formDefaults as unknown as Record<string, unknown>,
})

const STEPS: ChangeStatus[] = ['draft', 'pending_cab', 'approved', 'executing', 'pvt_pending', 'closed']
const STEP_LABELS: Record<ChangeStatus, string> = {
  draft: '草稿',
  pending_cab: 'CAB 会签',
  approved: '已批准',
  executing: '执行中',
  pvt_pending: '待 PVT 验证',
  closed: '已关闭',
  failed: '执行失败',
  rolled_back: '已回退',
  rejected: '已驳回',
}
const LEVEL_LABELS: Record<ChangeLevel, string> = {
  standard: '常规变更',
  major: '重大变更',
  emergency: '紧急变更',
}

const selected = computed(() => {
  if (deepLinkError.value) return null
  return items.value.find((i) => i.id === selectedId.value) ?? items.value[0] ?? null
})
const canRollback = computed(
  () => selected.value !== null && ['approved', 'executing', 'pvt_pending'].includes(selected.value.status),
)

const mobileActions = computed<MobileActionItem[]>(() => {
  const cur = selected.value
  if (!canWrite.value || !cur) return []
  if (cur.status === 'draft') return [{ id: 'submit', label: '提交 CAB 会签', tone: 'primary' }]
  if (cur.status === 'pending_cab') return [{ id: 'approve', label: 'CAB 双人复核', tone: 'primary' }]
  if (cur.status === 'approved') return [{ id: 'execute', label: '开始实施', tone: 'primary' }]
  if (cur.status === 'executing') return [{ id: 'start-pvt', label: '进入 PVT 验证', tone: 'primary' }]
  if (cur.status === 'pvt_pending') {
    return [
      { id: 'pvt-pass', label: 'PVT 通过', tone: 'primary' },
      { id: 'pvt-fail', label: 'PVT 不通过' },
    ]
  }
  return []
})

function parseApprovers(raw: string): string[] {
  return Array.from(
    new Set(
      raw
        .split(/[,，\s]+/)
        .map((s) => s.trim())
        .filter(Boolean),
    ),
  )
}

function getRequestedDeepLink(): { change: string; cr: string } {
  if (route) {
    const rawChange = Array.isArray(route.query.change) ? route.query.change[0] : route.query.change
    const rawCr = Array.isArray(route.query.cr) ? route.query.cr[0] : route.query.cr
    return {
      change: typeof rawChange === 'string' ? rawChange.trim() : '',
      cr: typeof rawCr === 'string' ? rawCr.trim() : '',
    }
  }
  if (typeof window !== 'undefined') {
    const sp = new URLSearchParams(window.location.search)
    return {
      change: (sp.get('change') || '').trim(),
      cr: (sp.get('cr') || '').trim(),
    }
  }
  return { change: '', cr: '' }
}

function applyDeepLinkSelection(list: ChangeRequestItem[]): boolean {
  const { change, cr } = getRequestedDeepLink()
  if (!change && !cr) {
    deepLinkError.value = ''
    return false
  }
  if (change) {
    const numId = Number(change)
    const found = Number.isInteger(numId) && numId > 0 ? list.find((i) => i.id === numId) : undefined
    if (found) {
      selectedId.value = found.id
      deepLinkError.value = ''
    } else {
      selectedId.value = null
      deepLinkError.value = `未找到目标变更单（change=${change}），请确认变更单号或当前权限。`
    }
    return true
  }
  const foundByCr = list.find((i) => i.cr_number.toLowerCase() === cr.toLowerCase() || String(i.id) === cr)
  if (foundByCr) {
    selectedId.value = foundByCr.id
    deepLinkError.value = ''
  } else {
    selectedId.value = null
    deepLinkError.value = `未找到目标变更单（cr=${cr}），请确认变更单号或当前权限。`
  }
  return true
}

function selectChangeItem(id: number): void {
  deepLinkError.value = ''
  selectedId.value = id
}

async function loadChanges() {
  loading.value = true
  try {
    const res = await listChangeRequests()
    items.value = res.items
    source.value = res.source
    statusNote.value = res.message || ''
    if (applyDeepLinkSelection(res.items)) {
      return
    }
    if (res.items.length === 0) selectedId.value = null
    else if (selectedId.value === null || !res.items.some((i) => i.id === selectedId.value)) {
      selectedId.value = res.items[0].id
    }
  } finally {
    loading.value = false
  }
}

if (route) {
  watch(
    () => [route.query.change, route.query.cr],
    () => {
      if (items.value.length > 0 || getRequestedDeepLink().change || getRequestedDeepLink().cr) {
        applyDeepLinkSelection(items.value)
      }
    },
  )
}

function validateCreateForm(): string {
  if (!form.title.trim()) return '请填写变更标题。'
  if (!form.impact_summary.trim() || form.impact_summary.trim().length < 6) return '影响面说明必填（至少 6 字）。'
  if (!form.rollback_plan.trim() || form.rollback_plan.trim().length < 6) return '回退方案必填（至少 6 字）。'
  const approvers = parseApprovers(form.cab_approvers_text)
  const applicant = (auth.user?.username || '').trim().toLowerCase()
  const eligible = approvers.filter((name) => name.toLowerCase() !== applicant)
  const required = form.change_level === 'major' || form.app_tier === 'A' ? 2 : 1
  if (eligible.length < required) {
    return `职责分离校验：该变更至少需要 ${required} 名非申请人 CAB 审批人（当前有效 ${eligible.length} 名）。`
  }
  return ''
}

async function handleCreateSubmit() {
  formError.value = validateCreateForm()
  if (formError.value) return
  try {
    const created = await createChangeRequest({
      title: form.title,
      app_code: form.app_code,
      app_tier: form.app_tier,
      change_level: form.change_level,
      impact_summary: form.impact_summary,
      rollback_plan: form.rollback_plan,
      planned_window_start: form.planned_window_start,
      planned_window_end: form.planned_window_end,
      freeze_exemption_ref: '',
      cab_approvers: parseApprovers(form.cab_approvers_text),
    })
    clearCrDraft(true)
    ui.notify(`变更单 ${created.cr_number} 已创建（草稿）`, 'success')
    formOpen.value = false
    await loadChanges()
    selectedId.value = created.id
  } catch (err) {
    formError.value = err instanceof Error ? err.message : '提交变更单失败'
  }
}

async function runAction(fn: () => Promise<unknown>, okMsg: string, failMsg: string) {
  acting.value = true
  actionError.value = ''
  try {
    await fn()
    ui.notify(okMsg, 'success')
    await loadChanges()
  } catch (err) {
    const message = err instanceof Error ? err.message : failMsg
    actionError.value = message
    ui.notify(message, 'error')
  } finally {
    acting.value = false
  }
}

async function handleSubmitCab() {
  if (!selected.value) return
  await runAction(
    () => submitChangeRequest(selected.value!.id),
    `变更单 ${selected.value.cr_number} 已提交 CAB 会签`,
    '提交 CAB 会签失败',
  )
}

async function handleDualControlApproved(payload: DualControlConfirmPayload) {
  dualModalOpen.value = false
  if (!selected.value) return
  await runAction(
    () =>
      approveChangeRequest(selected.value!.id, {
        comment: payload.comment,
        approval_token: payload.approvalToken,
      }),
    `变更单 ${selected.value.cr_number} CAB 会签通过`,
    'CAB 会签失败',
  )
}

async function handleReject() {
  if (!selected.value) return
  if (!rejectComment.value.trim()) {
    ui.notify('请填写驳回意见', 'error')
    return
  }
  const comment = rejectComment.value.trim()
  await runAction(
    async () => {
      await rejectChangeRequest(selected.value!.id, { comment })
      rejectComment.value = ''
    },
    `变更单 ${selected.value.cr_number} 已驳回`,
    '驳回失败',
  )
}

async function handleExecute() {
  if (!selected.value) return
  await runAction(
    () => executeChangeRequest(selected.value!.id),
    `变更单 ${selected.value.cr_number} 已开始实施`,
    '开始实施失败',
  )
}

async function handleStartPvt() {
  if (!selected.value) return
  await runAction(
    () => startPvtChangeRequest(selected.value!.id),
    `变更单 ${selected.value.cr_number} 已进入 PVT 验证`,
    '进入 PVT 验证失败',
  )
}

async function handlePvtClose(result: 'passed' | 'failed') {
  if (!selected.value) return
  if (!pvtNote.value.trim()) {
    ui.notify('请填写 PVT 生产验证说明', 'error')
    return
  }
  const summary = pvtNote.value.trim()
  await runAction(
    async () => {
      await closeChangeRequestPvt(selected.value!.id, { result, summary })
      pvtNote.value = ''
    },
    `变更单 ${selected.value.cr_number} 已登记 PVT ${result === 'passed' ? '通过' : '不通过'}`,
    '登记 PVT 结果失败',
  )
}

async function handleRollback() {
  if (!selected.value) return
  if (!rollbackReason.value.trim()) {
    ui.notify('请填写回滚原因', 'error')
    return
  }
  const reason = rollbackReason.value.trim()
  await runAction(
    async () => {
      await rollbackChangeRequest(selected.value!.id, { reason })
      rollbackReason.value = ''
    },
    `变更单 ${selected.value.cr_number} 已登记回滚`,
    '登记回滚失败',
  )
}

function handleMobileAction(id: string) {
  if (id === 'submit') void handleSubmitCab()
  if (id === 'approve') dualModalOpen.value = true
  if (id === 'execute') void handleExecute()
  if (id === 'start-pvt') void handleStartPvt()
  if (id === 'pvt-pass') void handlePvtClose('passed')
  if (id === 'pvt-fail') void handlePvtClose('failed')
}

onMounted(() => {
  void loadChanges()
  void fetchChangeMetrics().then((res) => {
    metrics.value = res
  })
})
</script>

<template>
  <section class="cr-panel" data-testid="change-request-panel">
    <div class="bank-card-head">
      <div>
        <h2>ITSM 变更单管理（CR / CAB / PVT）</h2>
        <span class="bank-card-meta">分级管控（常规/重大/紧急）、影响面与回退方案强校验、双人复核令牌会签</span>
      </div>
      <div class="cr-head-actions">
        <button
          type="button"
          class="bank-btn is-sm"
          :class="{ 'is-primary': activeSubView === 'list' }"
          data-testid="cr-tab-list"
          @click="activeSubView = 'list'"
        >
          变更单
        </button>
        <button
          type="button"
          class="bank-btn is-sm"
          :class="{ 'is-primary': activeSubView === 'calendar' }"
          data-testid="cr-tab-calendar"
          @click="activeSubView = 'calendar'"
        >
          变更日历
        </button>
        <button type="button" class="bank-btn is-sm" data-testid="cr-refresh-btn" @click="loadChanges">刷新</button>
        <button
          v-if="canWrite"
          type="button"
          class="bank-btn is-sm is-red"
          data-testid="cr-create-toggle"
          @click="formOpen = !formOpen"
        >
          {{ formOpen ? '收起表单' : '＋ 新建变更单' }}
        </button>
      </div>
    </div>

    <div v-if="metrics && metrics.source === 'live'" class="cr-metrics-bar" data-testid="cr-metrics-bar">
      <span
        >冻结窗口：<b>{{ metrics.active_freeze_windows ?? '—' }}</b></span
      >
      <span
        >平均审批(h)：<b>{{ metrics.avg_approval_hours ?? '—' }}</b></span
      >
      <span
        >成功率：<b>{{ metrics.change_success_rate != null ? `${metrics.change_success_rate}%` : '—' }}</b></span
      >
      <span
        >回滚率：<b>{{ metrics.rollback_rate != null ? `${metrics.rollback_rate}%` : '—' }}</b></span
      >
      <span
        >待复盘：<b>{{ metrics.unreviewed_count ?? '—' }}</b></span
      >
    </div>

    <div v-if="deepLinkError" class="bank-error-box cr-action-error" role="alert" data-testid="cr-deeplink-error">
      {{ deepLinkError }}
    </div>

    <div v-if="source === 'unavailable'" class="cr-fallback-banner" role="status" data-testid="cr-fallback-banner">
      {{ statusNote || '未接入：/api/v1/itsm/changes 暂不可用。' }}
    </div>

    <ChangeCalendarView v-if="activeSubView === 'calendar'" />

    <template v-else>
      <ChangeRequestCreateForm
        v-if="formOpen && canWrite"
        :form="form"
        :form-error="formError"
        :has-draft-restored="crDraftRestored"
        @submit="handleCreateSubmit"
        @cancel="formOpen = false"
        @clear-draft="clearCrDraft(true)"
        @update:form="(next) => Object.assign(form, next)"
      />

      <div class="cr-grid">
        <div class="cr-list">
          <div v-if="loading" class="bank-empty">正在加载变更单…</div>
          <div v-else-if="items.length === 0" class="bank-empty">暂无变更单记录。</div>
          <button
            v-for="item in items"
            :key="item.id"
            type="button"
            class="bank-list-item"
            :class="{ 'is-active': selected?.id === item.id }"
            @click="selectChangeItem(item.id)"
          >
            <span class="bank-list-title">
              <span class="bank-mono">{{ item.cr_number }}</span>
              <span class="bank-badge" :class="item.change_level === 'emergency' ? 'is-bad' : 'is-warn'">
                {{ LEVEL_LABELS[item.change_level] }}
              </span>
            </span>
            <span class="bank-list-sub">{{ item.title }} · {{ STEP_LABELS[item.status] }}</span>
          </button>
        </div>

        <div v-if="selected" class="cr-right-col">
          <div v-if="actionError" class="bank-error-box cr-action-error" role="alert" data-testid="cr-action-error">
            {{ actionError }}
          </div>
          <ChangeRequestDetail
            v-model:reject-comment="rejectComment"
            v-model:pvt-note="pvtNote"
            v-model:rollback-reason="rollbackReason"
            :selected="selected"
            :steps="STEPS"
            :step-labels="STEP_LABELS"
            :can-write="canWrite"
            :can-rollback="canRollback"
            :acting="acting"
            @submit-cab="handleSubmitCab"
            @open-dual-approve="dualModalOpen = true"
            @reject="handleReject"
            @execute="handleExecute"
            @start-pvt="handleStartPvt"
            @pvt-close="handlePvtClose"
            @rollback="handleRollback"
          />
          <ChangeWorkflowExtras
            :selected="selected"
            :current-username="auth.user?.username || ''"
            :is-admin="isAdmin"
            :can-write="canWrite"
            @updated="loadChanges"
          />
        </div>
      </div>
    </template>

    <DualControlModal
      :open="dualModalOpen"
      :applicant="selected?.requester || auth.user?.username || ''"
      :use-backend-token="true"
      action="ticket:ops_approve"
      :resource-id="selected?.cr_number || ''"
      :default-change-request-id="selected?.cr_number || ''"
      @cancel="dualModalOpen = false"
      @confirm="handleDualControlApproved"
    />

    <MobileActionBar
      aria-label="变更审批快捷栏"
      :summary="selected ? `${selected.cr_number} · ${STEP_LABELS[selected.status]}` : ''"
      :actions="mobileActions"
      @action="handleMobileAction"
    />
  </section>
</template>

<style scoped>
.cr-panel {
  border: 1px solid #d1d5db;
  background: #ffffff;
}

.cr-head-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.cr-metrics-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  padding: 6px 14px;
  border-bottom: 1px solid #e5e7eb;
  background: #f9fafb;
  font-size: 12px;
}

.cr-right-col {
  min-width: 0;
}

.cr-action-error {
  margin: 12px 14px 0;
}

.cr-fallback-banner {
  padding: 8px 14px;
  background: #fffbeb;
  border-bottom: 1px solid #f59e0b;
  color: #92400e;
  font-size: 12px;
}

.cr-grid {
  display: grid;
  grid-template-columns: 280px minmax(0, 1fr);
}

.cr-list {
  border-right: 1px solid #e5e7eb;
}

@media (max-width: 900px) {
  .cr-grid {
    grid-template-columns: minmax(0, 1fr);
  }
  .cr-list {
    border-right: 0;
    border-bottom: 1px solid #e5e7eb;
  }
}
</style>
