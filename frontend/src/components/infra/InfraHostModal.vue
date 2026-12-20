<script setup lang="ts">
import type { InfraCluster } from '@/api/infraOps'

defineProps<{
  open: boolean
  editingHostId: number | null
  clusters: InfraCluster[]
  error: string
}>()

const hostForm = defineModel<{
  cluster_id: number
  hostname: string
  role: string
  ip: string
  port: number
  ssh_user: string
  conn_timeout: number
  tofu_policy: string
  idc: string
  env: string
  spec: string
  os_info: string
  key_state: string
  fingerprint: string
  status: string
}>('hostForm', { required: true })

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
    aria-label="主机连接参数"
    @click.self="emit('close')"
  >
    <div class="bank-modal">
      <div class="bank-modal-head">
        <h3>{{ editingHostId !== null ? `编辑主机 · ${hostForm.hostname}` : '新增纳管主机' }}</h3>
        <button type="button" class="bank-modal-close" aria-label="关闭" @click="emit('close')">×</button>
      </div>
      <div class="bank-modal-body">
        <div class="bank-form-grid">
          <label class="bank-field"
            ><span>所属集群 *</span
            ><select v-model.number="hostForm.cluster_id" class="bank-select">
              <option v-for="c in clusters" :key="c.id" :value="c.id">{{ c.name }}</option>
            </select></label
          >
          <label class="bank-field"
            ><span>主机名 *</span
            ><input
              v-model.trim="hostForm.hostname"
              class="bank-input"
              type="text"
              :disabled="editingHostId !== null"
              placeholder="core-app-01"
          /></label>
          <label class="bank-field"
            ><span>角色</span><input v-model="hostForm.role" class="bank-input" type="text" maxlength="64"
          /></label>
          <label class="bank-field"
            ><span>IP 地址 *</span
            ><input v-model.trim="hostForm.ip" class="bank-input" type="text" placeholder="10.20.32.21"
          /></label>
          <label class="bank-field"
            ><span>SSH 端口</span
            ><input v-model.number="hostForm.port" class="bank-input" type="number" min="1" max="65535"
          /></label>
          <label class="bank-field"
            ><span>SSH 用户</span><input v-model.trim="hostForm.ssh_user" class="bank-input" type="text" maxlength="64"
          /></label>
          <label class="bank-field"
            ><span>环境</span
            ><select v-model="hostForm.env" class="bank-select">
              <option value="生产">生产</option>
              <option value="预发">预发</option>
              <option value="灾备">灾备</option>
              <option value="开发">开发</option>
            </select></label
          >
          <label class="bank-field"
            ><span>机房</span><input v-model="hostForm.idc" class="bank-input" type="text" maxlength="64"
          /></label>
          <label class="bank-field"
            ><span>状态</span
            ><select v-model="hostForm.status" class="bank-select">
              <option value="online">在线</option>
              <option value="degraded">降级</option>
              <option value="offline">离线</option>
            </select></label
          >
          <label class="bank-field"
            ><span>SSH 密钥状态</span
            ><select v-model="hostForm.key_state" class="bank-select">
              <option value="trusted">已信任</option>
              <option value="pending">待确认</option>
              <option value="expired">已过期</option>
            </select></label
          >
          <label class="bank-field"
            ><span>TOFU 策略</span
            ><select v-model="hostForm.tofu_policy" class="bank-select">
              <option value="record">记录并告警</option>
              <option value="auto">自动信任</option>
              <option value="reject">拒绝连接</option>
            </select></label
          >
          <label class="bank-field"
            ><span>连接超时（秒）</span
            ><input v-model.number="hostForm.conn_timeout" class="bank-input" type="number" min="1" max="120"
          /></label>
          <label class="bank-field"
            ><span>规格</span><input v-model="hostForm.spec" class="bank-input" type="text" placeholder="16C / 64G"
          /></label>
          <label class="bank-field span-2"
            ><span>操作系统</span
            ><input v-model="hostForm.os_info" class="bank-input" type="text" placeholder="Kylin V10"
          /></label>
          <label class="bank-field span-3"
            ><span>SSH 主机指纹（SHA256）</span
            ><input v-model="hostForm.fingerprint" class="bank-input bank-mono" type="text"
          /></label>
        </div>
        <p v-if="error" class="bank-error-box" role="alert">{{ error }}</p>
      </div>
      <div class="bank-modal-foot">
        <button type="button" class="bank-btn" @click="emit('close')">取消</button
        ><button type="button" class="bank-btn is-primary" @click="emit('save')">
          {{ editingHostId !== null ? '保存修改' : '确认纳管' }}
        </button>
      </div>
    </div>
  </div>
</template>
