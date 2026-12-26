<script setup lang="ts">
import BaseModal from '@/components/BaseModal.vue'

defineProps<{
  open: boolean
  error: string
}>()

const shiftForm = defineModel<{
  shift_date: string
  primary_name: string
  secondary_name: string
  phone_masked: string
  change_note: string
}>('shiftForm', { required: true })

const emit = defineEmits<{
  close: []
  save: []
}>()
</script>

<template>
  <BaseModal v-if="open" title="调整值班安排" width-class="max-w-2xl" @close="emit('close')">
    <div class="bank-form-grid bank-grid-2">
      <label class="bank-field"
        ><span>值班日期 *</span><input v-model="shiftForm.shift_date" class="bank-input" type="date"
      /></label>
      <label class="bank-field"
        ><span>主值班人 *</span><input v-model="shiftForm.primary_name" class="bank-input" type="text" maxlength="64"
      /></label>
      <label class="bank-field"
        ><span>备值班人</span><input v-model="shiftForm.secondary_name" class="bank-input" type="text" maxlength="64"
      /></label>
      <label class="bank-field"
        ><span>值班手机（脱敏）</span
        ><input
          v-model="shiftForm.phone_masked"
          class="bank-input bank-mono"
          type="text"
          maxlength="32"
          placeholder="138****2210"
      /></label>
      <label class="bank-field span-2"
        ><span>换班备注</span
        ><textarea
          v-model="shiftForm.change_note"
          class="bank-textarea"
          rows="2"
          maxlength="512"
          placeholder="说明换班原因，将记录在值班变更日志中"
        ></textarea>
      </label>
    </div>
    <p v-if="error" class="bank-error-box" role="alert">{{ error }}</p>
    <template #footer>
      <button type="button" class="bank-btn" @click="emit('close')">取消</button>
      <button type="button" class="bank-btn is-primary" @click="emit('save')">确认换班</button>
    </template>
  </BaseModal>
</template>
