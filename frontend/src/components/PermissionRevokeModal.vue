<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import BaseModal from '@/components/BaseModal.vue'

const props = withDefaults(
  defineProps<{
    mode: 'admin' | 'self'
    targetLabel: string
    busy?: boolean
    errorMessage?: string
  }>(),
  {
    busy: false,
    errorMessage: '',
  },
)

const emit = defineEmits<{
  (event: 'close'): void
  (event: 'confirm', reason: string): void
}>()

const reason = ref('')

const isAdminMode = computed(() => props.mode === 'admin')
const maxLen = computed(() => (isAdminMode.value ? 1000 : 500))
const trimmedReason = computed(() => reason.value.trim())
const isTooLong = computed(() => trimmedReason.value.length > maxLen.value)
const isMissingRequired = computed(() => isAdminMode.value && trimmedReason.value.length === 0)
const canConfirm = computed(() => !props.busy && !isMissingRequired.value && !isTooLong.value)

const modalTitle = computed(() => (isAdminMode.value ? '回收应用授权' : '撤销本人应用授权'))
const reasonLabel = computed(() =>
  isAdminMode.value ? '回收原因（必填，用于合规审计）*' : '撤销原因（可选，≤500 字）',
)
const placeholder = computed(() =>
  isAdminMode.value
    ? '请填写回收该应用授权的具体原因，如人员调岗、项目结项或风险处置...'
    : '可填写撤销原因（留空亦可直接撤销）...',
)
const confirmText = computed(() => {
  if (props.busy) return isAdminMode.value ? '回收中...' : '撤销中...'
  return isAdminMode.value ? '确认回收' : '确认撤销'
})

watch(
  () => props.targetLabel,
  () => {
    reason.value = ''
  },
)

function handleSubmit(): void {
  if (!canConfirm.value) return
  emit('confirm', trimmedReason.value)
}
</script>

<template>
  <BaseModal
    :title="modalTitle"
    :danger="isAdminMode"
    width-class="max-w-lg"
    :close-on-overlay="!busy"
    :closable="!busy"
    focus-selector="#perm-revoke-reason-input"
    @close="emit('close')"
  >
    <form class="space-y-3" data-testid="permission-revoke-modal" @submit.prevent="handleSubmit">
      <p class="text-xs leading-5 text-ink-muted">
        {{ isAdminMode ? '即将回收' : '即将撤销' }}
        <strong class="font-semibold text-ink-strong">{{ targetLabel }}</strong>
        {{
          isAdminMode ? '的已生效访问权限，操作将写入安全审计日志。' : '的本人访问权限，撤销后如需再次访问请重新申请。'
        }}
      </p>

      <div
        v-if="errorMessage"
        role="alert"
        data-testid="perm-revoke-error"
        class="rounded-control border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-status-danger"
      >
        {{ errorMessage }}
      </div>

      <div>
        <label for="perm-revoke-reason-input" class="mb-1 block text-xs font-medium text-ink-muted">
          {{ reasonLabel }}
        </label>
        <textarea
          id="perm-revoke-reason-input"
          v-model="reason"
          data-testid="perm-revoke-reason-input"
          rows="3"
          :maxlength="maxLen"
          :required="isAdminMode"
          :disabled="busy"
          :placeholder="placeholder"
          :aria-invalid="isTooLong"
          aria-describedby="perm-revoke-reason-hint"
          class="cyber-input w-full rounded-control px-3 py-2 text-xs"
        ></textarea>
        <p id="perm-revoke-reason-hint" class="mt-1 flex items-center justify-between text-[11px] text-ink-subtle">
          <span>{{
            isAdminMode ? '空或纯空白原因无法提交回收操作。' : '可选填说明；后端会记录本次自助撤销审计。'
          }}</span>
          <span class="tabular-mono">{{ trimmedReason.length }} / {{ maxLen }}</span>
        </p>
      </div>

      <div class="flex justify-end gap-2 border-t border-line pt-3">
        <button type="button" class="btn btn-secondary btn-sm" :disabled="busy" @click="emit('close')">取消</button>
        <button
          type="submit"
          data-testid="perm-revoke-confirm-btn"
          class="btn btn-danger btn-sm"
          :disabled="!canConfirm"
        >
          {{ confirmText }}
        </button>
      </div>
    </form>
  </BaseModal>
</template>
