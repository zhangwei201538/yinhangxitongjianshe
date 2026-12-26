<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import {
  workflowCenterApi,
  type WorkflowDefinitionRecord,
  type WorkflowDelegationRecord,
  type WorkflowInstanceDetail,
  type WorkflowInstanceStatus,
  type WorkflowInstanceSummary,
  type WorkflowStageSpec,
} from '@/api/workflowCenter'
import { redactSensitiveText } from '@/api/notificationCenter'
import { ApiError } from '@/api/client'
import BaseModal from '@/components/BaseModal.vue'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import { itsmErrorText } from '@/utils/itsmWorkbench'

const STATUS_LABELS: Record<WorkflowInstanceStatus, string> = {
  running: '运行中',
  approved: '已通过',
  rejected: '已驳回',
  timed_out: '已超时',
  cancelled: '已取消',
}

const STAGE_STATUS_LABELS: Record<string, string> = {
  pending: '待开始',
  active: '进行中',
  approved: '已通过',
  rejected: '已驳回',
  skipped: '已跳过',
  timed_out: '已超时',
}

const STAGE_MODE_LABELS: Record<string, string> = {
  all: '会签 (all)',
  any: '或签 (any)',
}

const auth = useAuthStore()
const ui = useUiStore()
const route = useRoute()

const canWrite = computed(() => auth.can('operator'))
const isAdmin = computed(() => auth.isAdmin)

const loading = ref(false)
const acting = ref(false)
const loadError = ref('')
const forbidden = ref(false)
const definitions = ref<WorkflowDefinitionRecord[]>([])
const instances = ref<WorkflowInstanceSummary[]>([])
const delegations = ref<WorkflowDelegationRecord[]>([])
const statusFilter = ref<'all' | WorkflowInstanceStatus>('all')
const selectedId = ref<number | null>(null)
const detail = ref<WorkflowInstanceDetail | null>(null)
const detailLoading = ref(false)
const detailError = ref('')
const actionError = ref('')
const actionMsg = ref('')
const actionStageKey = ref('')
const comment = ref('')

const filteredInstances = computed(() =>
  statusFilter.value === 'all' ? instances.value : instances.value.filter((item) => item.status === statusFilter.value),
)

const activeStages = computed(() => (detail.value?.stages || []).filter((stage) => stage.status === 'active'))

const currentStage = computed(() => {
  const list = detail.value?.stages || []
  return (
    list.find((s) => s.stage_key === actionStageKey.value) ||
    list.find((s) => s.stage_key === detail.value?.current_stage) ||
    null
  )
})

const timeoutOrFailureNotice = computed(() => {
  const d = detail.value
  if (!d) return ''
  const timedOutStages = d.stages.filter((s) => s.status === 'timed_out')
  if (d.status === 'timed_out' || timedOutStages.length) {
    const due = timedOutStages
      .map((s) => s.due_at)
      .filter(Boolean)
      .join('、')
    return `节点超时（timed_out）${due ? `：截止时间 ${due}` : ''}。引擎已按超时策略 fail-closed 收敛，不会产生未确认副作用。`
  }
  if (d.outcome === 'unknown') {
    return '流程结果 outcome=unknown（结果未知）：上游结果不明确，平台禁止盲目重试，请人工核实后再处理。'
  }
  if (d.status === 'cancelled') {
    return '流程实例已取消（cancelled），所有待办节点已关闭，不可继续审批。'
  }
  if (d.status === 'rejected') {
    return '流程已被驳回（rejected），驳回意见与操作人已记录在下方决策时间线。'
  }
  return ''
})

interface TimelineRow {
  key: string
  at: string
  kind: string
  actor: string
  text: string
  correlation: string
}

const timelineRows = computed<TimelineRow[]>(() => {
  const d = detail.value
  if (!d) return []
  const rows: TimelineRow[] = []
  for (const dec of d.decisions) {
    rows.push({
      key: `dec-${dec.id}`,
      at: dec.created_at,
      kind: dec.decision === 'approve' ? '批准决策' : '驳回决策',
      actor: dec.acted_as ? `${dec.reviewer}（代理 ${dec.acted_as}）` : dec.reviewer,
      text: dec.comment || '（无审批意见）',
      correlation: dec.correlation_id,
    })
  }
  for (const ev of d.events) {
    rows.push({
      key: `ev-${ev.id}`,
      at: ev.created_at,
      kind: ev.event_type,
      actor: String(ev.payload?.actor || ev.payload?.username || 'engine'),
      text: redactSensitiveText(JSON.stringify(ev.payload || {}), 320),
      correlation: ev.correlation_id,
    })
  }
  return rows.sort((a, b) => a.at.localeCompare(b.at))
})

function pickInitialStage(d: WorkflowInstanceDetail): string {
  const active = d.stages.filter((s) => s.status === 'active')
  if (active.some((s) => s.stage_key === d.current_stage)) return d.current_stage || ''
  return active[0]?.stage_key || ''
}

function requestedInstanceId(): number | null {
  const raw = Array.isArray(route?.query?.instance) ? route.query.instance[0] : route?.query?.instance
  if (raw === undefined || raw === null || raw === '') return null
  const num = Number(raw)
  return Number.isInteger(num) && num > 0 ? num : -1
}

async function loadDetail(id: number) {
  detailLoading.value = true
  detailError.value = ''
  try {
    const item = await workflowCenterApi.getInstance(id)
    detail.value = item
    selectedId.value = id
    actionStageKey.value = pickInitialStage(item)
  } catch (err) {
    detail.value = null
    selectedId.value = null
    detailError.value = itsmErrorText(err, '加载流程实例失败')
  } finally {
    detailLoading.value = false
  }
}

async function refreshLists() {
  const [defs, insts, dels] = await Promise.all([
    workflowCenterApi.listDefinitions(),
    workflowCenterApi.listInstances(),
    workflowCenterApi.listDelegations(),
  ])
  definitions.value = defs.items || []
  instances.value = insts.items || []
  delegations.value = dels.items || []
}

async function loadAll() {
  loading.value = true
  loadError.value = ''
  forbidden.value = false
  try {
    await refreshLists()
    const wanted = requestedInstanceId()
    if (wanted === -1) {
      detail.value = null
      selectedId.value = null
      detailError.value = '深链参数 instance 非法：请提供正整数实例 ID。'
    } else if (wanted !== null) {
      await loadDetail(wanted)
    } else if (instances.value.length > 0) {
      await loadDetail(instances.value[0].id)
    } else {
      detail.value = null
      selectedId.value = null
    }
  } catch (err) {
    if (err instanceof ApiError && err.status === 403) {
      forbidden.value = true
    } else {
      loadError.value = itsmErrorText(err, '工作流中心加载失败')
    }
  } finally {
    loading.value = false
  }
}

watch(
  () => route?.query?.instance,
  () => {
    const wanted = requestedInstanceId()
    if (wanted && wanted !== selectedId.value) void loadDetail(wanted)
  },
)

async function runDecision(decision: 'approve' | 'reject') {
  actionError.value = ''
  actionMsg.value = ''
  const d = detail.value
  if (!d) return
  const stageKey = actionStageKey.value
  if (!stageKey || !activeStages.value.some((s) => s.stage_key === stageKey)) {
    actionError.value = '请选择当前处于 active 状态的审批节点后再提交决策。'
    return
  }
  if (decision === 'reject' && !comment.value.trim()) {
    actionError.value = '驳回必须填写审批意见（reason/comment），不得空意见驳回。'
    return
  }
  const ok = await ui.confirmDialog({
    title: decision === 'approve' ? '确认批准该流程节点' : '确认驳回该流程节点',
    message: `实例 ${d.instance_no} · 节点 ${stageKey}。决策将直接提交真实工作流引擎并做四眼/角色校验，是否继续？`,
    confirmText: decision === 'approve' ? '提交批准' : '提交驳回',
    danger: decision === 'reject',
  })
  if (!ok) return
  acting.value = true
  try {
    const res = await workflowCenterApi.decide(d.id, stageKey, {
      decision,
      comment: comment.value.trim(),
      evidence: {},
    })
    detail.value = res.instance
    actionStageKey.value = pickInitialStage(res.instance)
    comment.value = ''
    actionMsg.value = `服务器已记录${decision === 'approve' ? '批准' : '驳回'}决策，当前状态：${STATUS_LABELS[res.instance.status] || res.instance.status}`
    await refreshLists()
  } catch (err) {
    actionError.value = itsmErrorText(err, '审批决策失败')
    // Sync to real server state after conflicts (409) or permission changes (403).
    await loadDetail(d.id).catch(() => undefined)
  } finally {
    acting.value = false
  }
}

const startOpen = ref(false)
const startError = ref('')
const startForm = reactive({
  definitionKey: '',
  businessType: 'manual_request',
  businessId: '',
  title: '',
  contextText: '{}',
})

function openStartModal() {
  startError.value = ''
  if (!startForm.definitionKey && definitions.value.length) {
    startForm.definitionKey = definitions.value[0].key
  }
  startOpen.value = true
}

async function submitStart() {
  startError.value = ''
  const businessId = startForm.businessId.trim()
  if (!startForm.definitionKey || !startForm.businessType.trim() || !businessId) {
    startError.value = '请填写流程定义、业务类型与业务 ID。'
    return
  }
  let context: Record<string, unknown>
  try {
    const parsed = JSON.parse(startForm.contextText.trim() || '{}')
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
      startError.value = 'context 必须是 JSON 对象。'
      return
    }
    context = parsed
  } catch {
    startError.value = 'context 不是合法 JSON，请检查格式。'
    return
  }
  acting.value = true
  try {
    const created = await workflowCenterApi.startInstance({
      definition_key: startForm.definitionKey,
      business_type: startForm.businessType.trim(),
      business_id: businessId,
      title: startForm.title.trim(),
      context,
    })
    startOpen.value = false
    actionMsg.value = `流程实例 ${created.instance_no} 已由引擎启动`
    await loadAll()
    await loadDetail(created.id)
  } catch (err) {
    startError.value = itsmErrorText(err, '启动流程实例失败')
  } finally {
    acting.value = false
  }
}

const delegateOpen = ref(false)
const delegateMode = ref<'instance' | 'global'>('global')
const delegateError = ref('')
const delegateForm = reactive({
  delegate: '',
  startsAt: '',
  endsAt: '',
  reason: '',
})

function toIsoOrRaw(raw: string): string {
  const d = new Date(raw)
  return Number.isNaN(d.getTime()) ? raw : d.toISOString()
}

function openDelegateModal(mode: 'instance' | 'global') {
  delegateMode.value = mode
  delegateError.value = ''
  delegateOpen.value = true
}

async function submitDelegate() {
  delegateError.value = ''
  if (!delegateForm.delegate.trim() || !delegateForm.startsAt || !delegateForm.endsAt) {
    delegateError.value = '请填写受托人与完整的起止时间。'
    return
  }
  const startsIso = toIsoOrRaw(delegateForm.startsAt)
  const endsIso = toIsoOrRaw(delegateForm.endsAt)
  if (new Date(endsIso).getTime() <= new Date(startsIso).getTime()) {
    delegateError.value = '结束时间必须晚于开始时间。'
    return
  }
  acting.value = true
  try {
    if (delegateMode.value === 'instance') {
      if (!detail.value) return
      await workflowCenterApi.delegate(detail.value.id, {
        delegate: delegateForm.delegate.trim(),
        starts_at: startsIso,
        ends_at: endsIso,
        reason: delegateForm.reason.trim(),
      })
      await loadDetail(detail.value.id)
    } else {
      await workflowCenterApi.createDelegation({
        delegate: delegateForm.delegate.trim(),
        starts_at: startsIso,
        ends_at: endsIso,
        reason: delegateForm.reason.trim(),
      })
    }
    delegateOpen.value = false
    actionMsg.value = '委托已由服务器登记（委托仅改变受托代理，不绕过实例创建人四眼约束）'
    const dels = await workflowCenterApi.listDelegations()
    delegations.value = dels.items || []
  } catch (err) {
    delegateError.value = itsmErrorText(err, '登记委托失败')
  } finally {
    acting.value = false
  }
}

const regOpen = ref(false)
const regError = ref('')
const regForm = reactive({
  key: '',
  version: 1,
  name: '',
  description: '',
  stages: [
    { stage_key: 'review', name: '初审', approval_mode: 'all', rolesText: 'operator', dueMinutes: '' },
  ] as Array<{
    stage_key: string
    name: string
    approval_mode: 'all' | 'any'
    rolesText: string
    dueMinutes: string
  }>,
})

function addRegStage() {
  regForm.stages.push({
    stage_key: `stage_${regForm.stages.length + 1}`,
    name: `第 ${regForm.stages.length + 1} 节点`,
    approval_mode: 'all',
    rolesText: 'operator',
    dueMinutes: '',
  })
}

function removeRegStage(index: number) {
  if (regForm.stages.length > 1) regForm.stages.splice(index, 1)
}

async function submitRegister() {
  regError.value = ''
  if (!regForm.key.trim() || !regForm.name.trim() || regForm.version < 1) {
    regError.value = '请填写合法的 key、名称与正整数版本号。'
    return
  }
  const allowedRoles = new Set(['operator', 'admin', 'sys_admin'])
  const stages: WorkflowStageSpec[] = []
  for (const row of regForm.stages) {
    const roles = Array.from(
      new Set(
        row.rolesText
          .split(',')
          .map((r) => r.trim())
          .filter(Boolean),
      ),
    )
    if (!row.stage_key.trim() || !row.name.trim() || roles.length === 0) {
      regError.value = '每个节点必须填写 stage_key、名称与 required_roles。'
      return
    }
    if (!roles.every((r) => allowedRoles.has(r))) {
      regError.value = `节点角色仅限 operator / admin / sys_admin（收到：${roles.join(', ')}）`
      return
    }
    const due = row.dueMinutes.trim() ? Number(row.dueMinutes) : undefined
    if (due !== undefined && (!Number.isInteger(due) || due < 1)) {
      regError.value = 'due_minutes 必须是正整数分钟。'
      return
    }
    stages.push({
      stage_key: row.stage_key.trim(),
      name: row.name.trim(),
      approval_mode: row.approval_mode,
      required_roles: roles,
      due_minutes: due ?? null,
    })
  }
  acting.value = true
  try {
    await workflowCenterApi.registerDefinition({
      key: regForm.key.trim(),
      version: Number(regForm.version),
      name: regForm.name.trim(),
      description: regForm.description.trim(),
      stages,
    })
    regOpen.value = false
    actionMsg.value = `流程定义 ${regForm.key.trim()} v${regForm.version} 已注册（版本只读）`
    await refreshLists()
  } catch (err) {
    regError.value = itsmErrorText(err, '注册流程定义失败')
  } finally {
    acting.value = false
  }
}

function fmtTime(raw: string | null | undefined): string {
  return raw ? raw.replace('T', ' ').replace('Z', ' UTC') : '—'
}

onMounted(() => {
  void loadAll()
})
</script>

<template>
  <div class="itsm-panel wf-panel" data-testid="workflow-center-panel">
    <div class="bank-card">
      <div class="bank-card-head">
        <div>
          <h2>统一工作流中心</h2>
          <span class="bank-card-meta">真实引擎决策 · 会签/或签 · 四眼 SoD · 超时与结果未知 fail-closed</span>
        </div>
        <div class="itsm-actions">
          <button type="button" class="bank-btn is-sm" data-testid="wf-refresh-btn" @click="loadAll">刷新</button>
          <button
            v-if="canWrite"
            type="button"
            class="bank-btn is-sm"
            data-testid="wf-open-delegate-btn"
            @click="openDelegateModal('global')"
          >
            新建委托
          </button>
          <button
            v-if="canWrite"
            type="button"
            class="bank-btn is-sm is-primary"
            data-testid="wf-open-start-btn"
            @click="openStartModal"
          >
            发起流程实例
          </button>
          <button
            v-if="isAdmin"
            type="button"
            class="bank-btn is-sm"
            data-testid="wf-open-register-btn"
            @click="regOpen = true"
          >
            注册定义版本
          </button>
        </div>
      </div>

      <div v-if="forbidden" class="bank-empty" role="status" data-testid="wf-forbidden">
        无权限访问工作流数据（403）。请联系管理员调整角色权限。
      </div>
      <div v-else-if="loadError" class="wf-error-banner" role="alert" data-testid="wf-load-error">
        {{ loadError }}
      </div>

      <template v-else>
        <div class="itsm-toolbar">
          <label for="wf-status-filter" class="bank-muted">状态筛选</label>
          <select id="wf-status-filter" v-model="statusFilter" class="bank-select" data-testid="wf-status-filter">
            <option value="all">全部状态</option>
            <option value="running">运行中</option>
            <option value="approved">已通过</option>
            <option value="rejected">已驳回</option>
            <option value="timed_out">已超时</option>
            <option value="cancelled">已取消</option>
          </select>
          <span class="bank-muted">共 {{ filteredInstances.length }} 条实例 · {{ definitions.length }} 个定义版本</span>
        </div>

        <p v-if="actionMsg" class="itsm-ok" role="status" data-testid="wf-action-msg">{{ actionMsg }}</p>

        <div class="bank-table-wrap">
          <table class="bank-table" data-testid="wf-instance-table">
            <thead>
              <tr>
                <th>实例编号 / 标题</th>
                <th>定义与版本</th>
                <th>业务对象</th>
                <th>状态 / 结果</th>
                <th>当前节点</th>
                <th>发起人</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="loading">
                <td colspan="7" class="bank-empty">加载中…</td>
              </tr>
              <tr v-else-if="filteredInstances.length === 0">
                <td colspan="7" class="bank-empty" data-testid="wf-empty">暂无工作流实例</td>
              </tr>
              <tr
                v-for="inst in filteredInstances"
                :key="inst.id"
                :class="{ 'wf-row-active': selectedId === inst.id }"
                :data-testid="`wf-instance-row-${inst.id}`"
              >
                <td>
                  <strong>{{ inst.instance_no }}</strong>
                  <div class="bank-muted">{{ inst.title || '—' }}</div>
                </td>
                <td>{{ inst.definition_key }} @v{{ inst.definition_version }}</td>
                <td>{{ inst.business_type }} / {{ inst.business_id }}</td>
                <td>
                  <span
                    class="bank-badge"
                    :class="
                      inst.status === 'approved'
                        ? 'is-ok'
                        : inst.status === 'rejected' || inst.status === 'timed_out'
                          ? 'is-bad'
                          : 'is-info'
                    "
                  >
                    {{ STATUS_LABELS[inst.status] || inst.status }}
                  </span>
                  <span v-if="inst.outcome === 'unknown'" class="bank-badge is-warn">outcome: unknown</span>
                </td>
                <td>{{ inst.current_stage || '—' }}</td>
                <td>{{ inst.created_by }}</td>
                <td>
                  <button
                    type="button"
                    class="bank-btn is-sm"
                    :data-testid="`wf-view-${inst.id}`"
                    @click="loadDetail(inst.id)"
                  >
                    时间线
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </template>
    </div>

    <div v-if="detailError" class="wf-error-banner" role="alert" data-testid="wf-detail-error">{{ detailError }}</div>

    <div v-if="detail" class="bank-card" data-testid="wf-detail-card">
      <div class="bank-card-head">
        <div>
          <h2>实例时间线：{{ detail.instance_no }}（{{ detail.title || '无标题' }}）</h2>
          <span class="bank-card-meta">
            业务 {{ detail.business_type }}/{{ detail.business_id }} · 发起人 {{ detail.created_by }} · correlation
            {{ detail.correlation_id }}
          </span>
        </div>
        <div class="itsm-actions">
          <span
            class="bank-badge"
            :class="detail.status === 'running' ? 'is-info' : detail.status === 'approved' ? 'is-ok' : 'is-bad'"
            data-testid="wf-detail-status"
          >
            {{ STATUS_LABELS[detail.status] || detail.status }} / {{ detail.outcome }}
          </span>
        </div>
      </div>

      <div class="bank-card-body">
        <div v-if="timeoutOrFailureNotice" class="wf-timeout-banner" role="alert" data-testid="wf-timeout-notice">
          {{ timeoutOrFailureNotice }}
        </div>

        <h3 class="itsm-subhead">节点进度（会签 all / 或签 any）</h3>
        <div class="wf-stage-grid">
          <div
            v-for="stage in detail.stages"
            :key="stage.id"
            class="wf-stage-card"
            :class="{ 'is-current': stage.stage_key === detail.current_stage && detail.status === 'running' }"
            :data-testid="`wf-stage-${stage.stage_key}`"
          >
            <div class="wf-stage-title">
              <strong>{{ stage.name }}（{{ stage.stage_key }}）</strong>
              <span
                class="bank-badge"
                :class="
                  stage.status === 'approved'
                    ? 'is-ok'
                    : stage.status === 'timed_out' || stage.status === 'rejected'
                      ? 'is-bad'
                      : 'is-info'
                "
              >
                {{ STAGE_STATUS_LABELS[stage.status] || stage.status }}
              </span>
            </div>
            <div class="bank-muted">
              {{ STAGE_MODE_LABELS[stage.approval_mode] }} · 角色 {{ stage.required_roles.join(',') || '不限' }}
            </div>
            <div class="bank-muted">决策进度 {{ stage.decided_count }}/{{ stage.required_count }}</div>
            <div v-if="stage.due_at" class="bank-muted">截止：{{ fmtTime(stage.due_at) }}</div>
            <div v-if="stage.escalated_at" class="bank-muted">
              已升级至 {{ stage.escalation_target || '管理员' }}（{{ fmtTime(stage.escalated_at) }}）
            </div>
          </div>
        </div>

        <div v-if="detail.status === 'running' && canWrite" class="wf-decide-box">
          <h3 class="itsm-subhead">提交服务器审批决策</h3>
          <div class="itsm-form-row">
            <label for="wf-action-stage">审批节点</label>
            <select id="wf-action-stage" v-model="actionStageKey" class="bank-select" data-testid="wf-stage-select">
              <option value="" disabled>请选择进行中节点</option>
              <option v-for="st in activeStages" :key="st.id" :value="st.stage_key">
                {{ st.name }}（{{ st.stage_key }} · {{ STAGE_MODE_LABELS[st.approval_mode] }}）
              </option>
            </select>
          </div>
          <div v-if="currentStage" class="bank-muted">
            当前节点 {{ currentStage.stage_key }}：需 {{ currentStage.required_count }} 票，已决
            {{ currentStage.decided_count }} 票，要求角色 {{ currentStage.required_roles.join('/') }}
          </div>
          <label class="itsm-sr-only" for="wf-comment-input">审批意见</label>
          <textarea
            id="wf-comment-input"
            v-model="comment"
            class="bank-textarea"
            rows="2"
            placeholder="填写审批意见（驳回时必填）"
            data-testid="wf-comment-input"
          ></textarea>
          <div class="itsm-actions">
            <button
              type="button"
              class="bank-btn is-primary"
              :disabled="acting || !activeStages.length"
              data-testid="wf-approve-btn"
              @click="runDecision('approve')"
            >
              批准（提交服务器）
            </button>
            <button
              type="button"
              class="bank-btn is-danger"
              :disabled="acting || !activeStages.length"
              data-testid="wf-reject-btn"
              @click="runDecision('reject')"
            >
              驳回
            </button>
            <button
              type="button"
              class="bank-btn"
              :disabled="acting"
              data-testid="wf-instance-delegate-btn"
              @click="openDelegateModal('instance')"
            >
              委托本实例审批
            </button>
          </div>
        </div>
        <p v-else-if="!canWrite && detail.status === 'running'" class="bank-muted">
          当前为只读角色，审批动作需 operator 及以上权限（服务端同样强制拦截）。
        </p>

        <div v-if="actionError" class="wf-error-banner" role="alert" data-testid="wf-action-error">
          {{ actionError }}
        </div>

        <h3 class="itsm-subhead">决策与事件时间线（含超时/委托/取消记录）</h3>
        <ul class="wf-timeline" data-testid="wf-timeline">
          <li v-if="timelineRows.length === 0" class="bank-muted">暂无决策或引擎事件</li>
          <li v-for="row in timelineRows" :key="row.key" class="wf-timeline-item">
            <div class="wf-timeline-head">
              <strong>{{ row.kind }}</strong>
              <span class="bank-muted">{{ row.actor }} · {{ fmtTime(row.at) }}</span>
            </div>
            <div>{{ row.text }}</div>
            <div class="bank-muted wf-mono">correlation: {{ row.correlation }}</div>
          </li>
        </ul>
      </div>
    </div>

    <div class="bank-card">
      <div class="bank-card-head">
        <h3>流程定义版本（只读模板，新版本递增注册）</h3>
        <h3>审批委托规则（{{ delegations.length }}）</h3>
      </div>
      <div class="bank-card-body wf-two-col">
        <div class="bank-table-wrap">
          <table class="bank-table" data-testid="wf-definition-table">
            <thead>
              <tr>
                <th>Key / 名称</th>
                <th>版本</th>
                <th>节点摘要</th>
                <th>状态</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="definitions.length === 0">
                <td colspan="4" class="bank-empty">尚未注册流程定义</td>
              </tr>
              <tr v-for="def in definitions" :key="def.id">
                <td>
                  <code>{{ def.key }}</code>
                  <div class="bank-muted">{{ def.name }}</div>
                </td>
                <td>v{{ def.version }}</td>
                <td>
                  <div v-for="st in def.stages" :key="st.stage_key">
                    {{ st.name }}（{{ st.approval_mode }} · {{ st.required_roles.join('/') }}
                    <span v-if="st.due_minutes"> · {{ st.due_minutes }}分钟超时</span>）
                  </div>
                </td>
                <td>{{ def.status }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <div class="bank-table-wrap">
          <table class="bank-table" data-testid="wf-delegation-table">
            <thead>
              <tr>
                <th>委托人 → 受托人</th>
                <th>时间窗</th>
                <th>生效</th>
                <th>原因</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="delegations.length === 0">
                <td colspan="4" class="bank-empty">暂无委托规则</td>
              </tr>
              <tr v-for="del in delegations" :key="del.id">
                <td>
                  {{ del.delegator }} → {{ del.delegate }}
                  <div class="bank-muted">{{ del.workflow_key || '全部流程' }}</div>
                </td>
                <td>{{ fmtTime(del.starts_at) }}<br />{{ fmtTime(del.ends_at) }}</td>
                <td>{{ del.active ? '生效中' : del.enabled ? '未在时间窗' : '已停用' }}</td>
                <td>{{ del.reason || '—' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>

    <BaseModal v-if="startOpen" title="发起工作流实例" width-class="max-w-lg" @close="startOpen = false">
      <div class="itsm-form-stack">
        <label>流程定义 Key</label>
        <input v-model="startForm.definitionKey" class="bank-input" list="wf-def-keys" data-testid="wf-start-def-key" />
        <datalist id="wf-def-keys">
          <option v-for="def in definitions" :key="def.id" :value="def.key">{{ def.name }} v{{ def.version }}</option>
        </datalist>
        <label>业务类型（business_type）</label>
        <input v-model="startForm.businessType" class="bank-input" data-testid="wf-start-biz-type" />
        <label>业务 ID（business_id）</label>
        <input
          v-model="startForm.businessId"
          class="bank-input"
          placeholder="如 1001 或单号"
          data-testid="wf-start-biz-id"
        />
        <label>标题</label>
        <input v-model="startForm.title" class="bank-input" data-testid="wf-start-title" />
        <label>上下文 JSON（context，不可含秘密字段）</label>
        <textarea
          v-model="startForm.contextText"
          class="bank-textarea"
          rows="3"
          data-testid="wf-start-context"
        ></textarea>
        <p v-if="startError" class="wf-modal-error" role="alert" data-testid="wf-start-error">{{ startError }}</p>
      </div>
      <template #footer>
        <button type="button" class="bank-btn" @click="startOpen = false">取消</button>
        <button
          type="button"
          class="bank-btn is-primary"
          :disabled="acting"
          data-testid="wf-start-submit"
          @click="submitStart"
        >
          启动实例
        </button>
      </template>
    </BaseModal>

    <BaseModal
      v-if="delegateOpen"
      :title="delegateMode === 'instance' ? '委托当前实例审批' : '新建全局/范围委托'"
      @close="delegateOpen = false"
    >
      <div class="itsm-form-stack">
        <label>受托人用户名（delegate）</label>
        <input v-model="delegateForm.delegate" class="bank-input" data-testid="wf-delegate-user" />
        <label>开始时间</label>
        <input
          v-model="delegateForm.startsAt"
          type="datetime-local"
          class="bank-input"
          data-testid="wf-delegate-start"
        />
        <label>结束时间</label>
        <input v-model="delegateForm.endsAt" type="datetime-local" class="bank-input" data-testid="wf-delegate-end" />
        <label>委托原因</label>
        <textarea
          v-model="delegateForm.reason"
          class="bank-textarea"
          rows="2"
          data-testid="wf-delegate-reason"
        ></textarea>
        <p class="bank-muted">
          安全约束：委托不能把审批权交回实例发起人本人，也不能用于自审洗钱（服务端 fail-closed 校验）。
        </p>
        <p v-if="delegateError" class="wf-modal-error" role="alert" data-testid="wf-delegate-error">
          {{ delegateError }}
        </p>
      </div>
      <template #footer>
        <button type="button" class="bank-btn" @click="delegateOpen = false">取消</button>
        <button
          type="button"
          class="bank-btn is-primary"
          :disabled="acting"
          data-testid="wf-delegate-submit"
          @click="submitDelegate"
        >
          登记委托
        </button>
      </template>
    </BaseModal>

    <BaseModal v-if="regOpen" title="注册流程定义版本（只读快照）" width-class="max-w-2xl" @close="regOpen = false">
      <div class="itsm-form-stack">
        <div class="itsm-grid-2">
          <div>
            <label>定义 Key</label>
            <input
              v-model="regForm.key"
              class="bank-input"
              placeholder="itsm_knowledge_review"
              data-testid="wf-reg-key"
            />
          </div>
          <div>
            <label>版本号</label>
            <input
              v-model.number="regForm.version"
              type="number"
              min="1"
              class="bank-input"
              data-testid="wf-reg-version"
            />
          </div>
        </div>
        <label>名称</label>
        <input v-model="regForm.name" class="bank-input" data-testid="wf-reg-name" />
        <label>说明</label>
        <input v-model="regForm.description" class="bank-input" />
        <div v-for="(st, idx) in regForm.stages" :key="idx" class="wf-reg-stage">
          <div class="itsm-grid-2">
            <div>
              <label>stage_key</label>
              <input v-model="st.stage_key" class="bank-input" />
            </div>
            <div>
              <label>节点名称</label>
              <input v-model="st.name" class="bank-input" />
            </div>
          </div>
          <div class="itsm-grid-2">
            <div>
              <label>审批模式</label>
              <select v-model="st.approval_mode" class="bank-select">
                <option value="all">会签 all</option>
                <option value="any">或签 any</option>
              </select>
            </div>
            <div>
              <label>要求角色（逗号分隔）</label>
              <input v-model="st.rolesText" class="bank-input" />
            </div>
          </div>
          <div class="itsm-actions">
            <input v-model="st.dueMinutes" class="bank-input" placeholder="超时分钟（可选）" />
            <button
              type="button"
              class="bank-btn is-sm is-danger"
              :disabled="regForm.stages.length <= 1"
              @click="removeRegStage(idx)"
            >
              移除节点
            </button>
          </div>
        </div>
        <button type="button" class="bank-btn is-sm" @click="addRegStage">增加节点</button>
        <p v-if="regError" class="wf-modal-error" role="alert" data-testid="wf-reg-error">{{ regError }}</p>
      </div>
      <template #footer>
        <button type="button" class="bank-btn" @click="regOpen = false">取消</button>
        <button
          type="button"
          class="bank-btn is-primary"
          :disabled="acting"
          data-testid="wf-reg-submit"
          @click="submitRegister"
        >
          注册版本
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
  gap: 10px;
  flex-wrap: wrap;
  padding: 10px 14px;
  border-bottom: 1px solid #e2e5e9;
  background: #fafafa;
}
.itsm-subhead {
  margin: 14px 0 8px;
  font-size: 13px;
  font-weight: 700;
  color: #111214;
}
.itsm-form-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 8px;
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
.itsm-ok {
  padding: 8px 14px;
  color: #1f6b2e;
  background: #f0f7f1;
  border-bottom: 1px solid #cde6d1;
  margin: 0;
}
.itsm-sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
}
.wf-error-banner,
.wf-modal-error {
  padding: 8px 12px;
  color: #8e1b1d;
  background: #fbeded;
  border: 1px solid #dc4446;
  margin: 8px 14px;
}
.wf-modal-error {
  margin: 0;
}
.wf-timeout-banner {
  padding: 10px 12px;
  background: #fbf5e6;
  border: 1px solid #d9a400;
  color: #7a5600;
  margin-bottom: 10px;
}
.wf-row-active {
  background: #fbeded;
}
.wf-stage-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 8px;
}
.wf-stage-card {
  border: 1px solid #d7dbe0;
  padding: 8px 10px;
  background: #fff;
}
.wf-stage-card.is-current {
  border-color: #dc4446;
  box-shadow: inset 0 0 0 1px #dc4446;
}
.wf-stage-title {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 6px;
  margin-bottom: 4px;
  flex-wrap: wrap;
}
.wf-decide-box {
  margin-top: 12px;
  padding: 12px;
  border: 1px dashed #c9cdd2;
  background: #fcfcfd;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.wf-timeline {
  list-style: none;
  margin: 0;
  padding: 0;
  border-left: 2px solid #dc4446;
}
.wf-timeline-item {
  padding: 6px 12px;
  border-bottom: 1px solid #f0f1f3;
}
.wf-timeline-head {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
}
.wf-mono {
  font-family: Consolas, 'Courier New', monospace;
  font-size: 11px;
}
.wf-two-col {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 14px;
}
.wf-reg-stage {
  border: 1px solid #e2e5e9;
  padding: 8px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
@media (max-width: 900px) {
  .wf-two-col,
  .itsm-grid-2 {
    grid-template-columns: 1fr;
  }
}
</style>
