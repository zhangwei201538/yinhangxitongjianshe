<script setup lang="ts">
import { CHANNEL_OPTIONS } from '@/utils/obsFormat'

defineProps<{
  open: boolean
  editingRoutingId: number | null
  error: string
}>()

const routingForm = defineModel<{
  name: string
  match_severity: string
  match_target: string
  channels: string[]
  dedup_window_seconds: number
  enabled: boolean
  description: string
}>('routingForm', { required: true })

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
    aria-label="告警路由规则"
    @click.self="emit('close')"
  >
    <div class="bank-modal">
      <div class="bank-modal-head">
        <h3>{{ editingRoutingId !== null ? '编辑告警路由规则' : '新增告警路由规则' }}</h3>
        <button type="button" class="bank-modal-close" aria-label="关闭" @click="emit('close')">×</button>
      </div>
      <div class="bank-modal-body">
        <div class="bank-form-grid">
          <label class="bank-field span-2"
            ><span>路由名称 *</span
            ><input
              v-model="routingForm.name"
              class="bank-input"
              type="text"
              maxlength="160"
              placeholder="P1 核心告警即时路由"
          /></label>
          <label class="bank-field"
            ><span>匹配级别</span
            ><select v-model="routingForm.match_severity" class="bank-select">
              <option value="">任意级别</option>
              <option v-for="s in ['P1', 'P2', 'P3', 'P4']" :key="s" :value="s">{{ s }}</option>
            </select></label
          >
          <label class="bank-field"
            ><span>匹配目标（留空为全部）</span
            ><input
              v-model.trim="routingForm.match_target"
              class="bank-input bank-mono"
              type="text"
              maxlength="64"
              placeholder="CBS / PCC"
          /></label>
          <label class="bank-field"
            ><span>去重窗口（秒）</span
            ><input
              v-model.number="routingForm.dedup_window_seconds"
              class="bank-input"
              type="number"
              min="0"
              max="86400"
          /></label>
          <div class="bank-field span-3">
            <span>通知渠道</span>
            <div class="bank-check-row">
              <label v-for="ch in CHANNEL_OPTIONS" :key="ch" class="bank-check"
                ><input v-model="routingForm.channels" type="checkbox" :value="ch" /> {{ ch }}</label
              >
            </div>
          </div>
          <label class="bank-field span-3"
            ><span>路由说明</span
            ><textarea v-model="routingForm.description" class="bank-textarea" rows="2" maxlength="512"></textarea>
          </label>
          <label class="bank-check span-3"
            ><input v-model="routingForm.enabled" type="checkbox" /> 启用该路由规则</label
          >
        </div>
        <p v-if="error" class="bank-error-box" role="alert">{{ error }}</p>
      </div>
      <div class="bank-modal-foot">
        <button type="button" class="bank-btn" @click="emit('close')">取消</button
        ><button type="button" class="bank-btn is-primary" @click="emit('save')">保存路由</button>
      </div>
    </div>
  </div>
</template>
