<script setup lang="ts">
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
  <div
    v-if="open"
    class="bank-modal-backdrop"
    role="dialog"
    aria-modal="true"
    aria-label="调整值班安排"
    @click.self="emit('close')"
  >
    <div class="bank-modal">
      <div class="bank-modal-head">
        <h3>调整值班安排</h3>
        <button type="button" class="bank-modal-close" aria-label="关闭" @click="emit('close')">×</button>
      </div>
      <div class="bank-modal-body">
        <div class="bank-form-grid bank-grid-2">
          <label class="bank-field"
            ><span>值班日期 *</span><input v-model="shiftForm.shift_date" class="bank-input" type="date"
          /></label>
          <label class="bank-field"
            ><span>主值班人 *</span
            ><input v-model="shiftForm.primary_name" class="bank-input" type="text" maxlength="64"
          /></label>
          <label class="bank-field"
            ><span>备值班人</span
            ><input v-model="shiftForm.secondary_name" class="bank-input" type="text" maxlength="64"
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
      </div>
      <div class="bank-modal-foot">
        <button type="button" class="bank-btn" @click="emit('close')">取消</button
        ><button type="button" class="bank-btn is-primary" @click="emit('save')">确认换班</button>
      </div>
    </div>
  </div>
</template>
