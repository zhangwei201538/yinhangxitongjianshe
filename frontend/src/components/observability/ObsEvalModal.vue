<script setup lang="ts">
import type { ObsAlertRule } from '@/api/obsCollab'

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
  <div
    v-if="open && evalRule"
    class="bank-modal-backdrop"
    role="dialog"
    aria-modal="true"
    aria-label="阈值模拟评估"
    @click.self="emit('close')"
  >
    <div class="bank-modal">
      <div class="bank-modal-head">
        <h3>阈值模拟评估 · {{ evalRule.name }}</h3>
        <button type="button" class="bank-modal-close" aria-label="关闭" @click="emit('close')">×</button>
      </div>
      <div class="bank-modal-body">
        <p class="bank-desc bank-mb-12">
          规则条件：<span class="bank-mono"
            >{{ evalRule.metric }} {{ evalRule.operator }} {{ evalRule.threshold }}{{ evalRule.unit }}</span
          >（目标 {{ evalRule.target }}，级别
          {{ evalRule.severity }}）。输入一个指标采样值以评估是否触发并匹配路由规则。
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
      </div>
      <div class="bank-modal-foot">
        <button type="button" class="bank-btn" @click="emit('close')">关闭</button
        ><button type="button" class="bank-btn is-primary" @click="emit('submit')">执行评估</button>
      </div>
    </div>
  </div>
</template>
