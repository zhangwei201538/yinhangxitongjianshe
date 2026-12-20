<script setup lang="ts">
import type { InfraCluster } from '@/api/infraOps'

defineProps<{
  open: boolean
  editingParamId: number | null
  clusters: InfraCluster[]
  error: string
}>()

const paramForm = defineModel<{
  cluster_id: number
  component: string
  instance: string
  env: string
  param_key: string
  param_value: string
  unit: string
  risk_level: string
  description: string
}>('paramForm', { required: true })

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
    aria-label="中间件参数配置"
    @click.self="emit('close')"
  >
    <div class="bank-modal">
      <div class="bank-modal-head">
        <h3>{{ editingParamId !== null ? '修改中间件参数' : '新增中间件参数' }}</h3>
        <button type="button" class="bank-modal-close" aria-label="关闭" @click="emit('close')">×</button>
      </div>
      <div class="bank-modal-body">
        <div class="bank-form-grid">
          <label class="bank-field"
            ><span>所属集群 *</span
            ><select v-model.number="paramForm.cluster_id" class="bank-select" :disabled="editingParamId !== null">
              <option v-for="c in clusters" :key="c.id" :value="c.id">{{ c.name }}</option>
            </select></label
          >
          <label class="bank-field"
            ><span>中间件组件 *</span
            ><input
              v-model.trim="paramForm.component"
              class="bank-input"
              type="text"
              :disabled="editingParamId !== null"
              list="mw-components"
              placeholder="Nginx / Tomcat / Redis / Kafka / DM8" /><datalist id="mw-components">
              <option value="Nginx" />
              <option value="Tomcat" />
              <option value="Redis" />
              <option value="Kafka" />
              <option value="DM8" />
              <option value="KingbaseES" />
              <option value="TongWeb" /></datalist
          ></label>
          <label class="bank-field"
            ><span>实例名称</span
            ><input v-model="paramForm.instance" class="bank-input" type="text" placeholder="core-gw-01"
          /></label>
          <label class="bank-field"
            ><span>环境</span
            ><select v-model="paramForm.env" class="bank-select">
              <option value="生产">生产</option>
              <option value="预发">预发</option>
              <option value="灾备">灾备</option>
              <option value="开发">开发</option>
            </select></label
          >
          <label class="bank-field"
            ><span>参数键 *</span
            ><input
              v-model.trim="paramForm.param_key"
              class="bank-input bank-mono"
              type="text"
              :disabled="editingParamId !== null"
              placeholder="worker_connections"
          /></label>
          <label class="bank-field"
            ><span>参数值 *</span
            ><input v-model="paramForm.param_value" class="bank-input bank-mono" type="text" placeholder="8192"
          /></label>
          <label class="bank-field"
            ><span>单位</span
            ><input v-model="paramForm.unit" class="bank-input" type="text" placeholder="连接 / 秒 / 个"
          /></label>
          <label class="bank-field"
            ><span>风险等级</span
            ><select v-model="paramForm.risk_level" class="bank-select">
              <option value="low">低风险</option>
              <option value="medium">中风险</option>
              <option value="high">高风险</option>
            </select></label
          >
          <label class="bank-field span-3"
            ><span>说明</span
            ><textarea v-model="paramForm.description" class="bank-textarea" rows="2" maxlength="512"></textarea>
          </label>
        </div>
        <p v-if="error" class="bank-error-box" role="alert">{{ error }}</p>
      </div>
      <div class="bank-modal-foot">
        <button type="button" class="bank-btn" @click="emit('close')">取消</button
        ><button type="button" class="bank-btn is-primary" @click="emit('save')">保存参数</button>
      </div>
    </div>
  </div>
</template>
