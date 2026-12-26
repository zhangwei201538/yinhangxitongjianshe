<script setup lang="ts">
import type { ObsAlertRule } from '@/api/obsCollab'
import BaseModal from '@/components/BaseModal.vue'

defineProps<{
  open: boolean
  rules: ObsAlertRule[]
  error: string
}>()

const incidentForm = defineModel<{
  title: string
  severity: string
  summary: string
  commander: string
  owner: string
  impactText: string
  systemsText: string
  alert_rule_id: number | null
}>('incidentForm', { required: true })

const emit = defineEmits<{
  close: []
  save: []
}>()
</script>

<template>
  <BaseModal v-if="open" title="发起应急事件" width-class="max-w-3xl" @close="emit('close')">
    <div class="bank-form-grid">
      <label class="bank-field span-2"
        ><span>事件标题 *</span><input v-model="incidentForm.title" class="bank-input" type="text" maxlength="200"
      /></label>
      <label class="bank-field"
        ><span>事件级别</span
        ><select v-model="incidentForm.severity" class="bank-select">
          <option v-for="s in ['P1', 'P2', 'P3', 'P4']" :key="s" :value="s">{{ s }}</option>
        </select></label
      >
      <label class="bank-field"
        ><span>处置指挥</span><input v-model="incidentForm.commander" class="bank-input" type="text" maxlength="64"
      /></label>
      <label class="bank-field"
        ><span>责任人</span><input v-model="incidentForm.owner" class="bank-input" type="text" maxlength="64"
      /></label>
      <label class="bank-field"
        ><span>关联告警规则</span
        ><select v-model="incidentForm.alert_rule_id" class="bank-select">
          <option :value="null">不关联规则</option>
          <option v-for="r in rules" :key="r.id" :value="r.id">{{ r.code }} · {{ r.name }}</option>
        </select></label
      >
      <label class="bank-field"
        ><span>影响系统（逗号分隔）</span
        ><input v-model="incidentForm.systemsText" class="bank-input" type="text" placeholder="CBS, PCC, MB"
      /></label>
      <label class="bank-field span-2"
        ><span>影响业务（逗号分隔）</span
        ><input v-model="incidentForm.impactText" class="bank-input" type="text" placeholder="手机银行转账, 柜面开户"
      /></label>
      <label class="bank-field span-3"
        ><span>事件摘要</span
        ><textarea v-model="incidentForm.summary" class="bank-textarea" rows="3" maxlength="8000"></textarea>
      </label>
    </div>
    <p v-if="error" class="bank-error-box" role="alert">{{ error }}</p>
    <template #footer>
      <button type="button" class="bank-btn" @click="emit('close')">取消</button>
      <button type="button" class="bank-btn is-primary" @click="emit('save')">发起事件</button>
    </template>
  </BaseModal>
</template>
