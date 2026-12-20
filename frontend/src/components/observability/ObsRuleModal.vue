<script setup lang="ts">
import { CHANNEL_OPTIONS } from '@/utils/obsFormat'

defineProps<{
  open: boolean
  editingRuleId: number | null
  error: string
}>()

const ruleForm = defineModel<{
  name: string
  target: string
  metric: string
  operator: string
  threshold: number
  unit: string
  duration_seconds: number
  severity: string
  enabled: boolean
  channels: string[]
}>('ruleForm', { required: true })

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
    aria-label="告警阈值规则"
    @click.self="emit('close')"
  >
    <div class="bank-modal">
      <div class="bank-modal-head">
        <h3>{{ editingRuleId !== null ? '编辑告警阈值规则' : '新增告警阈值规则' }}</h3>
        <button type="button" class="bank-modal-close" aria-label="关闭" @click="emit('close')">×</button>
      </div>
      <div class="bank-modal-body">
        <div class="bank-form-grid">
          <label class="bank-field span-2"
            ><span>规则名称 *</span
            ><input
              v-model="ruleForm.name"
              class="bank-input"
              type="text"
              maxlength="160"
              placeholder="核心账务 P99 延迟"
          /></label>
          <label class="bank-field"
            ><span>告警级别</span
            ><select v-model="ruleForm.severity" class="bank-select">
              <option v-for="s in ['P1', 'P2', 'P3', 'P4']" :key="s" :value="s">{{ s }}</option>
            </select></label
          >
          <label class="bank-field"
            ><span>监控目标 *</span
            ><input
              v-model.trim="ruleForm.target"
              class="bank-input bank-mono"
              type="text"
              maxlength="64"
              placeholder="CBS"
          /></label>
          <label class="bank-field span-2"
            ><span>指标名称 *</span
            ><input
              v-model.trim="ruleForm.metric"
              class="bank-input bank-mono"
              type="text"
              maxlength="128"
              placeholder="http_request_duration_seconds_p99"
          /></label>
          <label class="bank-field"
            ><span>比较运算符</span
            ><select v-model="ruleForm.operator" class="bank-select">
              <option v-for="op in ['>', '>=', '<', '<=', '==', '!=']" :key="op" :value="op">{{ op }}</option>
            </select></label
          >
          <label class="bank-field"
            ><span>阈值 *</span><input v-model.number="ruleForm.threshold" class="bank-input" type="number" step="any"
          /></label>
          <label class="bank-field"
            ><span>单位</span
            ><input v-model="ruleForm.unit" class="bank-input" type="text" maxlength="32" placeholder="ms / % / 条"
          /></label>
          <label class="bank-field"
            ><span>持续窗口（秒）</span
            ><input v-model.number="ruleForm.duration_seconds" class="bank-input" type="number" min="0" max="86400"
          /></label>
          <div class="bank-field span-3">
            <span>通知渠道</span>
            <div class="bank-check-row">
              <label v-for="ch in CHANNEL_OPTIONS" :key="ch" class="bank-check"
                ><input v-model="ruleForm.channels" type="checkbox" :value="ch" /> {{ ch }}</label
              >
            </div>
          </div>
          <label class="bank-check span-3"><input v-model="ruleForm.enabled" type="checkbox" /> 启用该阈值规则</label>
        </div>
        <p v-if="error" class="bank-error-box" role="alert">{{ error }}</p>
      </div>
      <div class="bank-modal-foot">
        <button type="button" class="bank-btn" @click="emit('close')">取消</button
        ><button type="button" class="bank-btn is-primary" @click="emit('save')">保存规则</button>
      </div>
    </div>
  </div>
</template>
