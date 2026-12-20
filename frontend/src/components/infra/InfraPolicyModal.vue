<script setup lang="ts">
import type { InfraCluster } from '@/api/infraOps'

defineProps<{
  open: boolean
  editingPolicyId: number | null
  clusters: InfraCluster[]
  error: string
}>()

const policyForm = defineModel<{
  cluster_id: number
  name: string
  kind: string
  source: string
  destination: string
  port: number | null
  protocol: string
  action: string
  priority: number
  tls_mode: string
  enabled: boolean
  description: string
}>('policyForm', { required: true })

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
    aria-label="网络与网关策略"
    @click.self="emit('close')"
  >
    <div class="bank-modal">
      <div class="bank-modal-head">
        <h3>{{ editingPolicyId !== null ? '编辑网络与网关策略' : '新增网络与网关策略' }}</h3>
        <button type="button" class="bank-modal-close" aria-label="关闭" @click="emit('close')">×</button>
      </div>
      <div class="bank-modal-body">
        <div class="bank-form-grid">
          <label class="bank-field"
            ><span>所属集群 *</span
            ><select v-model.number="policyForm.cluster_id" class="bank-select" :disabled="editingPolicyId !== null">
              <option v-for="c in clusters" :key="c.id" :value="c.id">{{ c.name }}</option>
            </select></label
          >
          <label class="bank-field span-2"
            ><span>策略名称 *</span
            ><input
              v-model="policyForm.name"
              class="bank-input"
              type="text"
              maxlength="128"
              placeholder="核心应用访问数据库白名单"
          /></label>
          <label class="bank-field"
            ><span>策略类型</span
            ><select v-model="policyForm.kind" class="bank-select">
              <option value="network">网络访问控制（network）</option>
              <option value="gateway">网关路由策略（gateway）</option>
            </select></label
          >
          <label class="bank-field"
            ><span>源地址 / CIDR {{ policyForm.kind === 'network' ? '*' : '（可选）' }}</span
            ><input v-model="policyForm.source" class="bank-input bank-mono" type="text" placeholder="10.20.32.0/24"
          /></label>
          <label class="bank-field"
            ><span>目标地址 / 上游服务 *</span
            ><input
              v-model="policyForm.destination"
              class="bank-input bank-mono"
              type="text"
              placeholder="10.20.33.5 或 batch-scheduler:8082"
          /></label>
          <label class="bank-field"
            ><span>端口</span
            ><input v-model.number="policyForm.port" class="bank-input" type="number" min="1" max="65535"
          /></label>
          <label class="bank-field"
            ><span>协议</span
            ><select v-model="policyForm.protocol" class="bank-select">
              <option v-for="p in ['TCP', 'UDP', 'ICMP', 'HTTP', 'HTTPS']" :key="p" :value="p">{{ p }}</option>
            </select></label
          >
          <label class="bank-field"
            ><span>动作</span
            ><select v-model="policyForm.action" class="bank-select">
              <option value="allow">允许（allow）</option>
              <option value="deny">拒绝（deny）</option>
            </select></label
          >
          <label class="bank-field"
            ><span>优先级（越小越先匹配）</span
            ><input v-model.number="policyForm.priority" class="bank-input" type="number" min="0" max="10000"
          /></label>
          <label class="bank-field span-2"
            ><span>TLS / 证书策略</span
            ><input v-model="policyForm.tls_mode" class="bank-input" type="text" placeholder="内部 CA · 自动续期"
          /></label>
          <label class="bank-field span-3"
            ><span>策略说明</span
            ><textarea v-model="policyForm.description" class="bank-textarea" rows="2" maxlength="512"></textarea>
          </label>
          <label class="bank-check span-3"><input v-model="policyForm.enabled" type="checkbox" /> 启用该策略</label>
        </div>
        <p v-if="error" class="bank-error-box" role="alert">{{ error }}</p>
      </div>
      <div class="bank-modal-foot">
        <button type="button" class="bank-btn" @click="emit('close')">取消</button
        ><button type="button" class="bank-btn is-primary" @click="emit('save')">保存策略</button>
      </div>
    </div>
  </div>
</template>
