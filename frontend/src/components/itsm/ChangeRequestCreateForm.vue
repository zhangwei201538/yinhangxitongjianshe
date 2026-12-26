<script setup lang="ts">
import type { ChangeLevel } from '@/api/itsm'

export interface ChangeRequestFormState {
  title: string
  app_code: string
  app_tier: 'A' | 'B' | 'C'
  change_level: ChangeLevel
  impact_summary: string
  rollback_plan: string
  planned_window_start: string
  planned_window_end: string
  freeze_exemption_ref: string
  cab_approvers_text: string
}

const props = defineProps<{
  form: ChangeRequestFormState
  formError: string
  hasDraftRestored?: boolean
}>()

const emit = defineEmits<{
  (e: 'submit'): void
  (e: 'cancel'): void
  (e: 'clearDraft'): void
  (e: 'update:form', value: ChangeRequestFormState): void
}>()

function patch<K extends keyof ChangeRequestFormState>(key: K, value: ChangeRequestFormState[K]) {
  emit('update:form', { ...props.form, [key]: value })
}
</script>

<template>
  <form class="cr-form" data-testid="cr-create-form" @submit.prevent="emit('submit')">
    <div v-if="hasDraftRestored" class="cr-draft-banner" role="status" data-testid="cr-draft-banner">
      <span>已恢复上次未提交草稿（按当前账号与页面自动暂存）</span>
      <button type="button" class="bank-btn is-sm" data-testid="cr-draft-clear-btn" @click="emit('clearDraft')">
        一键清空草稿
      </button>
    </div>
    <div class="bank-form-grid">
      <label class="bank-field span-2">
        <span>变更标题 *</span>
        <input
          :value="form.title"
          class="bank-input"
          placeholder="例如：核心账务 v3.2.0 生产配置升级"
          @input="patch('title', ($event.target as HTMLInputElement).value)"
        />
      </label>
      <label class="bank-field">
        <span>变更分级</span>
        <select
          :value="form.change_level"
          class="bank-select"
          aria-label="变更分级"
          @change="patch('change_level', ($event.target as HTMLSelectElement).value as ChangeLevel)"
        >
          <option value="standard">常规变更</option>
          <option value="major">重大变更</option>
          <option value="emergency">紧急变更</option>
        </select>
      </label>
      <label class="bank-field">
        <span>应用编号</span>
        <input
          :value="form.app_code"
          class="bank-input bank-mono"
          @input="patch('app_code', ($event.target as HTMLInputElement).value)"
        />
      </label>
      <label class="bank-field">
        <span>系统等级</span>
        <select
          :value="form.app_tier"
          class="bank-select"
          @change="patch('app_tier', ($event.target as HTMLSelectElement).value as 'A' | 'B' | 'C')"
        >
          <option value="A">A 类（核心）</option>
          <option value="B">B 类（重要）</option>
          <option value="C">C 类（一般）</option>
        </select>
      </label>
      <div class="bank-field">
        <span>封网豁免状态（C3 正式流程）</span>
        <p class="cr-exemption-hint" data-testid="cr-exemption-policy-note">
          {{
            form.change_level === 'emergency'
              ? '封网期紧急变更须先创建草稿，再由管理员在工单详情「正式紧急豁免录入」登记有效豁免（不可凭手工文本放行）。'
              : '常规/重大变更在封网期一律阻断，仅带正式有效豁免的紧急变更允许提交。'
          }}
        </p>
      </div>
      <label class="bank-field span-2">
        <span>CAB 会签人（逗号分隔，重大/A 级至少 2 名非申请人） *</span>
        <input
          :value="form.cab_approvers_text"
          class="bank-input bank-mono"
          aria-label="CAB 会签人"
          placeholder="例如：approver_a, approver_b"
          @input="patch('cab_approvers_text', ($event.target as HTMLInputElement).value)"
        />
      </label>
      <label class="bank-field">
        <span>计划开始时间</span>
        <input
          :value="form.planned_window_start"
          type="datetime-local"
          class="bank-input bank-mono"
          @input="patch('planned_window_start', ($event.target as HTMLInputElement).value)"
        />
      </label>
      <label class="bank-field">
        <span>计划结束时间</span>
        <input
          :value="form.planned_window_end"
          type="datetime-local"
          class="bank-input bank-mono"
          @input="patch('planned_window_end', ($event.target as HTMLInputElement).value)"
        />
      </label>
      <label class="bank-field span-3">
        <span>影响面说明 *</span>
        <textarea
          :value="form.impact_summary"
          class="bank-textarea"
          rows="2"
          aria-label="影响面说明"
          @input="patch('impact_summary', ($event.target as HTMLTextAreaElement).value)"
        />
      </label>
      <label class="bank-field span-3">
        <span>回退方案 *</span>
        <textarea
          :value="form.rollback_plan"
          class="bank-textarea"
          rows="2"
          aria-label="回退方案"
          @input="patch('rollback_plan', ($event.target as HTMLTextAreaElement).value)"
        />
      </label>
    </div>
    <p v-if="formError" class="bank-error-box" role="alert" data-testid="cr-form-error">{{ formError }}</p>
    <div class="bank-form-actions">
      <button type="submit" class="bank-btn is-primary" data-testid="cr-submit-btn">提交变更单</button>
      <button type="button" class="bank-btn" @click="emit('cancel')">取消</button>
    </div>
  </form>
</template>

<style scoped>
.cr-form {
  padding: 14px;
  border-bottom: 1px solid #e5e7eb;
  background: #fafafa;
}

.cr-draft-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 10px;
  padding: 8px 10px;
  border: 1px solid #f59e0b;
  background: #fffbeb;
  color: #92400e;
  font-size: 12px;
  font-weight: 600;
}

.cr-exemption-hint {
  margin: 0;
  padding: 6px 8px;
  border: 1px solid #d1d5db;
  background: #f9fafb;
  color: #374151;
  font-size: 12px;
  line-height: 1.45;
}
</style>
