<script setup lang="ts">
import type { ObsAlertRule } from '@/api/obsCollab'
import BaseModal from '@/components/BaseModal.vue'

defineProps<{
  open: boolean
  evalRule: ObsAlertRule | null
  evalResult: string
  error: string
}>()

const evalForm = defineModel<{ value: number; create_incident: boolean }>('evalForm', { required: true })

const emit = defineEmits<{
  close: []
  submit: []
}>()
</script>

<template>
  <BaseModal
    v-if="open && evalRule"
    :title="`阈值模拟评估 · ${evalRule.name}`"
    width-class="max-w-2xl"
    @close="emit('close')"
  >
    <p class="bank-desc bank-mb-12">
      规则条件：<span class="bank-mono"
        >{{ evalRule.metric }} {{ evalRule.operator }} {{ evalRule.threshold }}{{ evalRule.unit }}</span
      >（目标 {{ evalRule.target }}，级别 {{ evalRule.severity }}）。输入一个指标采样值以评估是否触发并匹配路由规则。
    </p>
    <div class="bank-form-grid bank-grid-2">
      <label class="bank-field"
        ><span>指标当前值（{{ evalRule.unit || '数值' }}）</span
        ><input v-model.number="evalForm.value" class="bank-input" type="number" step="any"
      /></label>
      <label class="bank-check bank-check-end"
        ><input v-model="evalForm.create_incident" type="checkbox" /> 触发时自动创建应急事件</label
      >
    </div>
    <div v-if="evalResult" class="bank-info-box bank-mt-12" role="status">{{ evalResult }}</div>
    <p v-if="error" class="bank-error-box" role="alert">{{ error }}</p>
    <template #footer>
      <button type="button" class="bank-btn" @click="emit('close')">关闭</button>
      <button type="button" class="bank-btn is-primary" @click="emit('submit')">执行评估</button>
    </template>
  </BaseModal>
</template>
