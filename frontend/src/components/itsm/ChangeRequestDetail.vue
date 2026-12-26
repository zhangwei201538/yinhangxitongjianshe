<script setup lang="ts">
import type { ChangeRequestItem, ChangeStatus } from '@/api/itsm'

const props = defineProps<{
  selected: ChangeRequestItem
  steps: ChangeStatus[]
  stepLabels: Record<ChangeStatus, string>
  canWrite: boolean
  canRollback: boolean
  acting: boolean
  rejectComment: string
  pvtNote: string
  rollbackReason: string
}>()

const emit = defineEmits<{
  (e: 'submitCab'): void
  (e: 'openDualApprove'): void
  (e: 'reject'): void
  (e: 'execute'): void
  (e: 'startPvt'): void
  (e: 'pvtClose', result: 'passed' | 'failed'): void
  (e: 'rollback'): void
  (e: 'update:rejectComment', value: string): void
  (e: 'update:pvtNote', value: string): void
  (e: 'update:rollbackReason', value: string): void
}>()

function stepIndex(status: ChangeStatus): number {
  return props.steps.indexOf(status)
}

function statusBadgeTone(status: ChangeStatus): string {
  if (status === 'failed' || status === 'rolled_back' || status === 'rejected') return 'is-bad'
  if (status === 'closed' || status === 'approved') return 'is-ok'
  return 'is-info'
}
</script>

<template>
  <div class="cr-detail">
    <div class="cr-detail-head">
      <div>
        <strong class="bank-mono">{{ selected.cr_number }}</strong>
        <h3>{{ selected.title }}</h3>
      </div>
      <span class="bank-badge" :class="statusBadgeTone(selected.status)" data-testid="cr-status-badge">{{
        stepLabels[selected.status]
      }}</span>
    </div>

    <ol class="cr-stepper" aria-label="变更状态机进度">
      <li
        v-for="(step, idx) in steps"
        :key="step"
        class="cr-step"
        :class="{
          'is-done': stepIndex(selected.status) > idx,
          'is-current': selected.status === step,
        }"
      >
        {{ stepLabels[step] }}
      </li>
    </ol>

    <dl class="bank-kv-grid bank-mt-10">
      <div class="bank-kv">
        <span>应用 / 等级 / 环境</span>
        <b
          >{{ selected.app_code || '未填写' }} · {{ selected.app_tier || '—' }} 类 ·
          {{ selected.env || '— / 未记录' }}</b
        >
      </div>
      <div class="bank-kv">
        <span>申请人</span>
        <b>{{ selected.requester }}</b>
      </div>
      <div class="bank-kv">
        <span>计划窗口</span>
        <b class="bank-mono"> {{ selected.planned_window_start || '—' }} ~ {{ selected.planned_window_end || '—' }} </b>
      </div>
      <div class="bank-kv">
        <span>正式封网豁免</span>
        <b class="bank-mono" data-testid="cr-exemption-status">{{
          selected.freeze_exemption_ref
            ? selected.freeze_exemption_ref
            : selected.change_level === 'emergency'
              ? '未绑定正式豁免（封网提交将被阻断）'
              : '—'
        }}</b>
      </div>
      <div class="bank-kv">
        <span>影响面说明</span>
        <b>{{ selected.impact_summary || '未填写' }}</b>
      </div>
      <div class="bank-kv">
        <span>回退方案</span>
        <b>{{ selected.rollback_plan || '未填写' }}</b>
      </div>
    </dl>

    <div class="bank-mt-12 cr-table-wrap">
      <h4 class="bank-section-heading">CAB 会签记录</h4>
      <table class="bank-table">
        <thead>
          <tr>
            <th>阶段</th>
            <th>审批人</th>
            <th>结论</th>
            <th>双人令牌</th>
            <th>意见</th>
          </tr>
        </thead>
        <tbody>
          <tr v-if="selected.cab_approvals.length === 0">
            <td colspan="5" class="bank-muted">暂无会签记录</td>
          </tr>
          <tr v-for="(ap, idx) in selected.cab_approvals" :key="ap.id ?? idx">
            <td>{{ ap.stage }}</td>
            <td>{{ ap.approver }}</td>
            <td>
              <span
                class="bank-badge"
                :class="ap.decision === 'approved' ? 'is-ok' : ap.decision === 'rejected' ? 'is-bad' : 'is-warn'"
              >
                {{ ap.decision === 'approved' ? '通过' : ap.decision === 'rejected' ? '驳回' : '待会签' }}
              </span>
            </td>
            <td class="bank-mono">{{ ap.approval_token_ref || '未绑定' }}</td>
            <td>{{ ap.comment || '—' }}</td>
          </tr>
        </tbody>
      </table>
    </div>

    <div v-if="canWrite" class="cr-actions bank-mt-12">
      <button
        v-if="selected.status === 'draft'"
        type="button"
        class="bank-btn is-primary"
        :disabled="acting"
        data-testid="cr-submit-cab-btn"
        @click="emit('submitCab')"
      >
        提交 CAB 会签
      </button>

      <template v-if="selected.status === 'pending_cab'">
        <button
          type="button"
          class="bank-btn is-primary"
          :disabled="acting"
          data-testid="cr-cab-approve-btn"
          @click="emit('openDualApprove')"
        >
          CAB 会签通过
        </button>
        <input
          :value="rejectComment"
          class="bank-input bank-flex-grow-sm"
          data-testid="cr-reject-comment-input"
          placeholder="驳回原因说明"
          @input="emit('update:rejectComment', ($event.target as HTMLInputElement).value)"
        />
        <button
          type="button"
          class="bank-btn is-red"
          :disabled="acting"
          data-testid="cr-cab-reject-btn"
          @click="emit('reject')"
        >
          驳回
        </button>
      </template>

      <button
        v-if="selected.status === 'approved'"
        type="button"
        class="bank-btn is-primary"
        :disabled="acting"
        data-testid="cr-execute-btn"
        @click="emit('execute')"
      >
        开始实施
      </button>

      <button
        v-if="selected.status === 'executing'"
        type="button"
        class="bank-btn is-primary"
        :disabled="acting"
        data-testid="cr-start-pvt-btn"
        @click="emit('startPvt')"
      >
        进入 PVT 验证
      </button>

      <template v-if="selected.status === 'pvt_pending'">
        <input
          :value="pvtNote"
          class="bank-input bank-flex-grow-sm"
          data-testid="cr-pvt-note-input"
          placeholder="PVT 生产验证结果说明"
          @input="emit('update:pvtNote', ($event.target as HTMLInputElement).value)"
        />
        <button
          type="button"
          class="bank-btn is-primary"
          :disabled="acting"
          data-testid="cr-pvt-pass-btn"
          @click="emit('pvtClose', 'passed')"
        >
          PVT 通过并关闭
        </button>
        <button
          type="button"
          class="bank-btn is-red"
          :disabled="acting"
          data-testid="cr-pvt-fail-btn"
          @click="emit('pvtClose', 'failed')"
        >
          PVT 不通过
        </button>
      </template>

      <template v-if="canRollback">
        <input
          :value="rollbackReason"
          class="bank-input bank-flex-grow-sm"
          data-testid="cr-rollback-reason-input"
          placeholder="回滚原因"
          @input="emit('update:rollbackReason', ($event.target as HTMLInputElement).value)"
        />
        <button
          type="button"
          class="bank-btn"
          :disabled="acting"
          data-testid="cr-rollback-btn"
          @click="emit('rollback')"
        >
          登记回滚
        </button>
      </template>
    </div>
  </div>
</template>

<style scoped>
.cr-detail {
  padding: 14px;
  min-width: 0;
  overflow-x: auto;
}

.cr-detail-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.cr-detail-head h3 {
  margin: 2px 0 0;
  font-size: 15px;
  font-weight: 700;
}

.cr-stepper {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  list-style: none;
  margin: 12px 0 0;
  padding: 0;
}

.cr-step {
  padding: 3px 8px;
  border: 1px solid #d1d5db;
  border-radius: 999px;
  font-size: 11px;
  color: #6b7280;
  background: #f9fafb;
}

.cr-step.is-done {
  border-color: #10b981;
  color: #065f46;
  background: #ecfdf5;
}

.cr-step.is-current {
  border-color: #111111;
  background: #111111;
  color: #ffffff;
  font-weight: 700;
}

.cr-table-wrap {
  overflow-x: auto;
}

.cr-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  align-items: center;
}
</style>
