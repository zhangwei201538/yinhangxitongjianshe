<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { ApiError } from '@/api/client'
import {
  defaultPostReviewOutcome,
  type ChangeExecutionResult,
  type ChangePostReviewOutcome,
  type ChangeRequestItem,
  type ChangeStageConfigItem,
} from '@/api/itsm'
import {
  configureChangeApprovals,
  createEmergencyExemption,
  decideChangeApprovalStage,
  recordChangeExecution,
  submitChangePostReview,
} from '@/api/itsmPortal'
import { fmtTime } from '@/utils/time'

const props = defineProps<{
  selected: ChangeRequestItem
  currentUsername: string
  isAdmin: boolean
  canWrite: boolean
}>()

const emit = defineEmits<{
  (e: 'updated'): void
}>()

const stageComment = reactive<Record<string, string>>({})
const stageError = ref('')
const stageActing = ref('')

const isSelfRequester = computed(
  () =>
    Boolean(props.currentUsername) &&
    props.currentUsername.trim().toLowerCase() === (props.selected.requester || '').trim().toLowerCase(),
)

const needsPostReview = computed(
  () =>
    props.selected.status === 'failed' ||
    props.selected.status === 'rolled_back' ||
    props.selected.pvt_result === 'failed' ||
    props.selected.pvt_result === 'rolled_back',
)

const canConfigureStages = computed(
  () =>
    props.isAdmin &&
    (props.selected.status === 'draft' || props.selected.status === 'pending_cab') &&
    !props.selected.cab_approvals.some((ap) => ap.decision !== 'pending'),
)

const exemptionIneligibleNote = computed(() => {
  if (props.selected.change_level !== 'emergency') {
    return '仅紧急变更（emergency）可登记正式封网豁免，当前工单为非紧急变更。'
  }
  if (['closed', 'rejected', 'failed', 'rolled_back'].includes(props.selected.status)) {
    return '当前变更已结束，无法再登记紧急豁免。'
  }
  return ''
})

const stageConfigText = ref('tech_review:operator\ncab_final:admin')
const stageConfigError = ref('')
const stageConfigMsg = ref('')

const execForm = reactive<{
  center: 'release' | 'pipeline' | 'manual'
  external_run_ref: string
  result: ChangeExecutionResult
  evidence_digest: string
}>({
  center: 'release',
  external_run_ref: '',
  result: 'succeeded',
  evidence_digest: '',
})
const execError = ref('')
const execMsg = ref('')

const reviewForm = reactive<{
  outcome: ChangePostReviewOutcome
  incident_ref: string
  lesson: string
  action_items_text: string
}>({
  outcome: defaultPostReviewOutcome(props.selected),
  incident_ref: '',
  lesson: '',
  action_items_text: '',
})
const reviewError = ref('')
const reviewMsg = ref('')

const exemptionForm = reactive({
  ticket_id: props.selected.id,
  reason: '',
  expires_at: '',
  reviewer: '',
})
const exemptionError = ref('')
const exemptionMsg = ref('')

function resetFormsForChange(change: ChangeRequestItem): void {
  Object.keys(stageComment).forEach((key) => {
    delete stageComment[key]
  })
  stageError.value = ''
  stageConfigError.value = ''
  stageConfigMsg.value = ''
  execForm.center = 'release'
  execForm.external_run_ref = ''
  execForm.result = 'succeeded'
  execForm.evidence_digest = ''
  execError.value = ''
  execMsg.value = ''
  reviewForm.outcome = defaultPostReviewOutcome(change)
  reviewForm.incident_ref = ''
  reviewForm.lesson = ''
  reviewForm.action_items_text = ''
  reviewError.value = ''
  reviewMsg.value = ''
  exemptionForm.ticket_id = change.id
  exemptionForm.reason = ''
  exemptionForm.expires_at = ''
  exemptionForm.reviewer = ''
  exemptionError.value = ''
  exemptionMsg.value = ''
}

watch(
  () => props.selected.id,
  () => {
    resetFormsForChange(props.selected)
  },
)

watch(
  () => [props.selected.status, props.selected.pvt_result] as const,
  () => {
    reviewForm.outcome = defaultPostReviewOutcome(props.selected)
  },
)

const exemptionExpiringSoon = computed(() => {
  if (!exemptionForm.expires_at) return ''
  const ts = Date.parse(exemptionForm.expires_at)
  if (Number.isNaN(ts)) return ''
  const diffHours = (ts - Date.now()) / (1000 * 60 * 60)
  if (diffHours < 0) return '所选到期时间已过期，请重新设置。'
  if (diffHours <= 24) return '提示：该豁免将在 24 小时内自动失效，请确保关联复盘按时完成。'
  return ''
})

function formatStageError(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.status === 409) return '该审批阶段已完成决策（409 冲突），请刷新后查看最新状态。'
    if (err.status === 403) return '禁止自提自批或权限不足（403 SoD 校验拦截）。'
    return err.message
  }
  return err instanceof Error ? err.message : '审批阶段决策失败'
}

async function handleStageDecide(stage: string, decision: 'approved' | 'rejected'): Promise<void> {
  if (isSelfRequester.value) {
    stageError.value = '禁止自提自批（职责分离约束）。'
    return
  }
  stageError.value = ''
  stageActing.value = stage
  try {
    await decideChangeApprovalStage(props.selected.id, stage, {
      decision,
      comment: stageComment[stage] || '',
    })
    stageComment[stage] = ''
    emit('updated')
  } catch (err) {
    stageError.value = formatStageError(err)
  } finally {
    stageActing.value = ''
  }
}

async function handleRecordExecution(): Promise<void> {
  execError.value = ''
  execMsg.value = ''
  if (!execForm.external_run_ref.trim()) {
    execError.value = '请填写外部执行单号/流水线引用。'
    return
  }
  try {
    await recordChangeExecution(props.selected.id, execForm)
    execMsg.value = '执行记录已登记。'
    execForm.external_run_ref = ''
    execForm.evidence_digest = ''
    emit('updated')
  } catch (err) {
    execError.value = err instanceof Error ? err.message : '执行登记失败'
  }
}

async function handleSubmitReview(): Promise<void> {
  reviewError.value = ''
  reviewMsg.value = ''
  if (!reviewForm.outcome.trim() || !reviewForm.lesson.trim()) {
    reviewError.value = '复盘结论与经验教训均为必填项。'
    return
  }
  try {
    const actionItems = reviewForm.action_items_text
      .split(/\r?\n/)
      .map((s) => s.trim())
      .filter(Boolean)
    await submitChangePostReview(props.selected.id, {
      outcome: reviewForm.outcome,
      incident_ref: reviewForm.incident_ref,
      lesson: reviewForm.lesson,
      action_items: actionItems,
    })
    reviewMsg.value = '复盘记录已提交。'
    reviewForm.lesson = ''
    reviewForm.action_items_text = ''
    emit('updated')
  } catch (err) {
    reviewError.value = err instanceof Error ? err.message : '提交复盘失败'
  }
}

async function handleConfigureStages(): Promise<void> {
  stageConfigError.value = ''
  stageConfigMsg.value = ''
  const parsed: ChangeStageConfigItem[] = []
  for (const rawLine of stageConfigText.value.split(/\r?\n/)) {
    const line = rawLine.trim()
    if (!line) continue
    const [stageRaw, roleRaw = 'admin'] = line.split(':')
    const stage = stageRaw.trim()
    const role = roleRaw.trim().toLowerCase()
    if (!stage || (role !== 'operator' && role !== 'admin')) {
      stageConfigError.value = '阶段格式应为 stage:operator 或 stage:admin（每行一项）。'
      return
    }
    parsed.push({ stage, required_role: role })
  }
  if (parsed.length === 0) {
    stageConfigError.value = '请至少配置一个审批阶段。'
    return
  }
  try {
    await configureChangeApprovals(props.selected.id, parsed)
    stageConfigMsg.value = `已配置 ${parsed.length} 个多阶段审批节点。`
    emit('updated')
  } catch (err) {
    stageConfigError.value = err instanceof Error ? err.message : '配置审批阶段失败'
  }
}

async function handleCreateExemption(): Promise<void> {
  exemptionError.value = ''
  exemptionMsg.value = ''
  const ticketId = Number(exemptionForm.ticket_id)
  if (
    !Number.isInteger(ticketId) ||
    ticketId < 1 ||
    !exemptionForm.reason.trim() ||
    !exemptionForm.expires_at.trim() ||
    !exemptionForm.reviewer.trim()
  ) {
    exemptionError.value = '请填写全部必填字段：工单 ID、豁免原因、到期时间、复核人。'
    return
  }
  try {
    const created = await createEmergencyExemption({
      ticket_id: ticketId,
      reason: exemptionForm.reason,
      expires_at: exemptionForm.expires_at,
      reviewer: exemptionForm.reviewer,
    })
    const refNo = created?.exemption_no ? `（批复号 ${created.exemption_no}）` : ''
    exemptionMsg.value = `正式紧急豁免已登记${refNo}，到期自动失效并强制关联复盘。`
    exemptionForm.reason = ''
    emit('updated')
  } catch (err) {
    exemptionError.value = err instanceof Error ? err.message : '登记紧急豁免失败'
  }
}
</script>

<template>
  <div class="wf-extras" data-testid="itsm-workflow-extras">
    <section class="wf-block" data-testid="itsm-approval-chain">
      <h4 class="bank-section-heading">多阶段审批链</h4>
      <div v-if="isSelfRequester" class="wf-note is-warn" data-testid="sod-self-disabled-note">
        当前用户为变更申请人，已禁用自批操作（SoD 职责分离）。
      </div>
      <div v-if="stageError" class="wf-note is-err" role="alert" data-testid="stage-decide-error">
        {{ stageError }}
      </div>
      <div v-if="selected.cab_approvals.length === 0" class="bank-muted">尚未配置多阶段审批链。</div>
      <ul v-else class="stage-list">
        <li
          v-for="(ap, idx) in selected.cab_approvals"
          :key="`${ap.stage}-${ap.id ?? idx}`"
          class="stage-card"
          :data-testid="`stage-card-${ap.stage}`"
        >
          <div class="stage-head">
            <strong>{{ ap.stage }}</strong>
            <span v-if="ap.required_role" class="bank-muted">要求角色：{{ ap.required_role }}</span>
            <span
              class="bank-badge"
              :class="ap.decision === 'approved' ? 'is-ok' : ap.decision === 'rejected' ? 'is-bad' : 'is-warn'"
            >
              {{ ap.decision === 'approved' ? '已通过' : ap.decision === 'rejected' ? '已驳回' : '待审批' }}
            </span>
          </div>
          <div class="stage-meta">
            <span>审批人：{{ ap.reviewer || ap.approver || '待定' }}</span>
            <span v-if="ap.decided_at">时间：{{ fmtTime(ap.decided_at) }}</span>
            <span v-if="ap.comment">意见：{{ ap.comment }}</span>
          </div>
          <div v-if="canWrite && ap.decision === 'pending'" class="stage-actions">
            <input
              v-model="stageComment[ap.stage]"
              class="bank-input"
              placeholder="审批意见"
              :data-testid="`stage-comment-${ap.stage}`"
            />
            <button
              type="button"
              class="bank-btn is-sm is-primary"
              :disabled="isSelfRequester || stageActing === ap.stage"
              :data-testid="`stage-approve-${ap.stage}`"
              @click="handleStageDecide(ap.stage, 'approved')"
            >
              通过
            </button>
            <button
              type="button"
              class="bank-btn is-sm is-red"
              :disabled="isSelfRequester || stageActing === ap.stage"
              :data-testid="`stage-reject-${ap.stage}`"
              @click="handleStageDecide(ap.stage, 'rejected')"
            >
              驳回
            </button>
          </div>
        </li>
      </ul>
      <form
        v-if="canConfigureStages"
        class="wf-form bank-mt-8"
        data-testid="itsm-stage-config-form"
        @submit.prevent="handleConfigureStages"
      >
        <h5 class="bank-section-heading">配置多阶段审批链（管理员）</h5>
        <div v-if="stageConfigError" class="wf-note is-err" role="alert">{{ stageConfigError }}</div>
        <div v-if="stageConfigMsg" class="wf-note is-ok" role="status">{{ stageConfigMsg }}</div>
        <label class="wf-field">
          <span>审批阶段（每行格式：stage:operator 或 stage:admin）</span>
          <textarea v-model="stageConfigText" rows="2" class="bank-input bank-mono" data-testid="stage-config-input" />
        </label>
        <button type="submit" class="bank-btn is-sm" data-testid="stage-config-submit-btn">保存审批阶段</button>
      </form>
    </section>

    <section v-if="canWrite" class="wf-grid">
      <form class="wf-form" data-testid="itsm-execution-form" @submit.prevent="handleRecordExecution">
        <h4 class="bank-section-heading">执行登记</h4>
        <div v-if="execError" class="wf-note is-err" role="alert">{{ execError }}</div>
        <div v-if="execMsg" class="wf-note is-ok" role="status">{{ execMsg }}</div>
        <label class="wf-field">
          <span>执行来源</span>
          <select v-model="execForm.center" class="bank-input" data-testid="exec-center">
            <option value="release">发布中心 (release)</option>
            <option value="pipeline">流水线 (pipeline)</option>
            <option value="manual">人工执行 (manual)</option>
          </select>
        </label>
        <label class="wf-field">
          <span>外部运行引用 *</span>
          <input v-model="execForm.external_run_ref" class="bank-input" data-testid="exec-run-ref" />
        </label>
        <label class="wf-field">
          <span>执行结果</span>
          <select v-model="execForm.result" class="bank-input" data-testid="exec-result">
            <option value="succeeded">执行成功 (succeeded)</option>
            <option value="passed">校验通过 (passed)</option>
            <option value="failed">执行失败 (failed)</option>
            <option value="rolled_back">已回滚 (rolled_back)</option>
          </select>
        </label>
        <label class="wf-field">
          <span>证据摘要 (SHA-256 / ref)</span>
          <input v-model="execForm.evidence_digest" class="bank-input" data-testid="exec-digest" />
        </label>
        <button type="submit" class="bank-btn is-sm" data-testid="exec-submit-btn">登记执行</button>
      </form>

      <form class="wf-form" data-testid="itsm-post-review-form" @submit.prevent="handleSubmitReview">
        <h4 class="bank-section-heading">
          变更复盘
          <span v-if="needsPostReview" class="bank-badge is-bad">必填后方可关闭</span>
        </h4>
        <div v-if="needsPostReview" class="wf-note is-warn" data-testid="post-review-mandatory-banner">
          该变更处于失败或已回滚状态，必须完成复盘后方可关闭。
        </div>
        <div v-if="reviewError" class="wf-note is-err" role="alert" data-testid="review-error">{{ reviewError }}</div>
        <div v-if="reviewMsg" class="wf-note is-ok" role="status">{{ reviewMsg }}</div>
        <label class="wf-field">
          <span>复盘结论 *</span>
          <select v-model="reviewForm.outcome" class="bank-input" data-testid="review-outcome">
            <option value="succeeded">变更成功 (succeeded)</option>
            <option value="partial">部分达成 / 遗留问题 (partial)</option>
            <option value="failed">变更失败 (failed)</option>
            <option value="rolled_back">已回滚 (rolled_back)</option>
          </select>
        </label>
        <label class="wf-field">
          <span>关联事件单号</span>
          <input v-model="reviewForm.incident_ref" class="bank-input" data-testid="review-incident" />
        </label>
        <label class="wf-field">
          <span>经验教训 *</span>
          <textarea v-model="reviewForm.lesson" rows="2" class="bank-input" data-testid="review-lesson" />
        </label>
        <label class="wf-field">
          <span>改进项（每行一项）</span>
          <textarea v-model="reviewForm.action_items_text" rows="2" class="bank-input" data-testid="review-actions" />
        </label>
        <button type="submit" class="bank-btn is-sm" data-testid="review-submit-btn">提交复盘</button>
      </form>

      <form v-if="isAdmin" class="wf-form" data-testid="itsm-exemption-form" @submit.prevent="handleCreateExemption">
        <h4 class="bank-section-heading">正式紧急豁免录入（管理员）</h4>
        <div v-if="exemptionIneligibleNote" class="wf-note is-warn" data-testid="exemption-ineligible-note">
          {{ exemptionIneligibleNote }}
        </div>
        <div v-if="exemptionExpiringSoon" class="wf-note is-warn" data-testid="exemption-expiry-hint">
          {{ exemptionExpiringSoon }}
        </div>
        <div v-if="exemptionError" class="wf-note is-err" role="alert" data-testid="exemption-error">
          {{ exemptionError }}
        </div>
        <div v-if="exemptionMsg" class="wf-note is-ok" role="status">{{ exemptionMsg }}</div>
        <label class="wf-field">
          <span>关联变更单（自动绑定数字 ID）</span>
          <input
            :value="`${exemptionForm.ticket_id} (${selected.cr_number})`"
            readonly
            class="bank-input bank-mono"
            data-testid="exemption-ticket"
          />
        </label>
        <label class="wf-field">
          <span>豁免原因 *</span>
          <input v-model="exemptionForm.reason" class="bank-input" data-testid="exemption-reason" />
        </label>
        <label class="wf-field">
          <span>到期时间 *</span>
          <input
            v-model="exemptionForm.expires_at"
            type="datetime-local"
            class="bank-input"
            data-testid="exemption-expires"
          />
        </label>
        <label class="wf-field">
          <span>复核人 *</span>
          <input v-model="exemptionForm.reviewer" class="bank-input" data-testid="exemption-reviewer" />
        </label>
        <button type="submit" class="bank-btn is-sm is-red" data-testid="exemption-submit-btn">录入正式紧急豁免</button>
      </form>
    </section>
  </div>
</template>

<style scoped>
.wf-extras {
  padding: 0 14px 14px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.wf-block {
  border-top: 1px dashed #d1d5db;
  padding-top: 10px;
}

.stage-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.stage-card {
  border: 1px solid #d1d5db;
  padding: 8px 10px;
  background: #f9fafb;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.stage-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.stage-meta {
  display: flex;
  gap: 12px;
  flex-wrap: wrap;
  font-size: 12px;
  color: #4b5563;
}

.stage-actions {
  display: flex;
  gap: 8px;
  align-items: center;
  flex-wrap: wrap;
}

.wf-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 12px;
}

.wf-form {
  border: 1px solid #d1d5db;
  padding: 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  background: #ffffff;
}

.wf-field {
  display: flex;
  flex-direction: column;
  gap: 3px;
  font-size: 12px;
}

.wf-note {
  padding: 6px 8px;
  font-size: 12px;
  border-radius: 4px;
}

.wf-note.is-warn {
  background: #fffbeb;
  border: 1px solid #f59e0b;
  color: #92400e;
}

.wf-note.is-err {
  background: #fef2f2;
  border: 1px solid #dc4446;
  color: #991b1b;
}

.wf-note.is-ok {
  background: #ecfdf5;
  border: 1px solid #10b981;
  color: #065f46;
}
</style>
