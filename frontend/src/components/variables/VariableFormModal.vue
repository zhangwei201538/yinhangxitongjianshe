<script setup lang="ts">
import { reactive, ref } from 'vue'
import BaseModal from '@/components/BaseModal.vue'
import ErrorBanner from '@/components/shared/ErrorBanner.vue'
import {
  createVariable,
  updateVariable,
  type AppVariableItem,
  type BoundServerItem,
  type VariableLevel,
  type VariableScopeType,
  type VariableType,
} from '@/api/bankPlatform'
import { useUiStore } from '@/stores/ui'

const props = defineProps<{
  appId: number
  scopeType: VariableScopeType
  scopeRef: string
  editingVar: AppVariableItem | null
  boundServers: BoundServerItem[]
  defaultVarType: VariableType
  defaultLevel: VariableLevel
  defaultNodeId: number | ''
}>()

const emit = defineEmits<{
  (event: 'close'): void
  (event: 'saved'): void
}>()

const ui = useUiStore()
const saving = ref(false)
const errorMessage = ref('')

const form = reactive<{
  key: string
  value: string
  var_type: VariableType
  level: VariableLevel
  target_node_id: number | ''
  paas_group: string
  is_secret: boolean
  description: string
  change_reason: string
}>({
  key: props.editingVar?.key ?? '',
  value: props.editingVar?.value ?? '',
  var_type: props.editingVar?.var_type ?? props.defaultVarType,
  level: props.editingVar?.level ?? props.defaultLevel,
  target_node_id: props.editingVar ? (props.editingVar.target_node_id ?? '') : props.defaultNodeId,
  paas_group: props.editingVar?.paas_group ?? '',
  is_secret: props.editingVar?.is_secret ?? false,
  description: props.editingVar?.description ?? '',
  change_reason: '',
})

async function submitVariable(): Promise<void> {
  if (saving.value) return
  errorMessage.value = ''
  if (!form.key.trim()) {
    errorMessage.value = '请输入变量 Key'
    return
  }
  if (form.level === 'node' && !form.target_node_id) {
    errorMessage.value = '节点级变量必须选择或输入目标节点 ID'
    return
  }
  if (props.editingVar?.is_secret && !form.is_secret && (!form.value || form.value === '***MASKED***')) {
    errorMessage.value = '取消敏感变量标记时必须提供新的明文值，不可保留 ***MASKED***'
    return
  }
  if (props.scopeType === 'env' && props.scopeRef === 'prod') {
    if (!form.change_reason.trim()) {
      errorMessage.value = '修改生产环境 (prod) 变量必须填写变更原因'
      return
    }
    const oldDisplay = props.editingVar
      ? props.editingVar.is_secret
        ? '***MASKED***'
        : props.editingVar.value || '（空）'
      : '（新增变量，无旧值）'
    const newDisplay = form.is_secret ? '***MASKED***' : form.value || '（空）'
    const confirmed = await ui.confirmDialog({
      title: '生产环境 (PROD) 变量变更二次确认',
      message: `即将对生产环境 (PROD) 执行变量${props.editingVar ? '修改' : '新增'}：${form.key.trim()}\n旧值：${oldDisplay}\n新值：${newDisplay}\n变更原因：${form.change_reason.trim()}`,
      confirmText: '确认提交 PROD 变更',
      danger: true,
    })
    if (!confirmed) return
  }

  saving.value = true
  try {
    if (props.editingVar) {
      await updateVariable(props.editingVar.id, {
        var_type: form.var_type,
        paas_group: form.paas_group.trim(),
        value: form.value,
        is_secret: form.is_secret,
        description: form.description.trim(),
        change_reason: form.change_reason.trim(),
      })
      ui.notify(`变量 ${props.editingVar.key} 已更新`, 'success')
    } else {
      await createVariable({
        app_id: props.appId,
        var_type: form.var_type,
        level: form.level,
        target_node_id: form.level === 'node' ? Number(form.target_node_id) : null,
        paas_group: form.paas_group.trim(),
        scope_type: props.scopeType,
        scope_ref: props.scopeRef,
        key: form.key.trim(),
        value: form.value,
        is_secret: form.is_secret,
        description: form.description.trim(),
        change_reason: form.change_reason.trim(),
      })
      ui.notify(`变量 ${form.key.trim()} 已添加`, 'success')
    }
    emit('saved')
  } catch (err) {
    errorMessage.value = (err as Error).message || '保存变量失败'
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <BaseModal
    :title="editingVar ? `编辑变量 · ${editingVar.key}` : '新增分层变量'"
    width-class="max-w-lg"
    :close-on-overlay="false"
    @close="emit('close')"
  >
    <form id="var-edit-form" class="space-y-3 text-ink" @submit.prevent="submitVariable">
      <ErrorBanner :message="errorMessage" />

      <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">变量 Key *</label>
          <input
            v-model="form.key"
            data-testid="var-key-input"
            type="text"
            class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono"
            :disabled="Boolean(editingVar)"
            placeholder="如 JVM_XMX"
          />
        </div>
        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">变量分类 *</label>
          <select v-model="form.var_type" class="cyber-input w-full px-3 py-1.5 text-xs">
            <option value="dynamic">动态变量 (dynamic)</option>
            <option value="paas">PaaS 变量 (paas)</option>
            <option value="non_paas">非 PaaS 变量 (non_paas)</option>
          </select>
        </div>
      </div>

      <div v-if="form.var_type === 'dynamic'" class="info-callout text-[11px]">
        动态占位符支持：<code class="code-inline">&#123;&#123;DEPLOY_DATE&#125;&#125;</code>、
        <code class="code-inline">&#123;&#123;BUILD_ID&#125;&#125;</code>、
        <code class="code-inline">&#123;&#123;IMAGE_DIGEST&#125;&#125;</code>、
        <code class="code-inline">&#123;&#123;GIT_COMMIT&#125;&#125;</code>
      </div>

      <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">粒度层级 *</label>
          <select
            v-model="form.level"
            class="cyber-input w-full px-3 py-1.5 text-xs"
            :disabled="Boolean(editingVar)"
          >
            <option value="common">公共级 (common)</option>
            <option value="node">节点级 (node)</option>
          </select>
        </div>
        <div v-if="form.level === 'node'">
          <label class="mb-1 block text-xs font-medium text-ink-muted">目标节点 ID *</label>
          <select
            v-if="boundServers.length > 0"
            v-model="form.target_node_id"
            class="cyber-input w-full px-3 py-1.5 text-xs"
            :disabled="Boolean(editingVar)"
          >
            <option value="">请选择节点</option>
            <option v-for="srv in boundServers" :key="srv.server_id" :value="srv.server_id">
              #{{ srv.server_id }} {{ srv.hostname }} ({{ srv.ip }})
            </option>
          </select>
          <input
            v-else
            v-model.number="form.target_node_id"
            type="number"
            min="1"
            class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono"
            :disabled="Boolean(editingVar)"
            placeholder="CMDB 资产 ID"
          />
        </div>
        <div v-else>
          <label class="mb-1 block text-xs font-medium text-ink-muted">PaaS 分组标签</label>
          <input
            v-model="form.paas_group"
            type="text"
            class="cyber-input w-full px-3 py-1.5 text-xs"
            placeholder="如 jvm / db / redis"
          />
        </div>
      </div>

      <div>
        <label class="mb-1 block text-xs font-medium text-ink-muted">变量值</label>
        <input
          v-model="form.value"
          data-testid="var-value-input"
          type="text"
          class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono"
          placeholder="请输入变量值"
        />
        <p v-if="editingVar?.is_secret" class="mt-1 text-[11px] text-ink-subtle">
          保持 <code class="code-inline">***MASKED***</code> 不变则保留原加密值；若取消勾选敏感变量需填写新明文。
        </p>
      </div>

      <label class="flex items-center gap-2 text-xs text-ink">
        <input v-model="form.is_secret" type="checkbox" class="accent-brand-600" />
        <span>标记为敏感凭据变量（加密存储并以 ***MASKED*** 脱敏）</span>
      </label>

      <div>
        <label class="mb-1 block text-xs font-medium text-ink-muted">说明</label>
        <input v-model="form.description" type="text" class="cyber-input w-full px-3 py-1.5 text-xs" />
      </div>

      <div>
        <label class="mb-1 block text-xs font-medium text-ink-muted">
          变更原因 {{ scopeType === 'env' && scopeRef === 'prod' ? '*' : '(可选)' }}
        </label>
        <input
          v-model="form.change_reason"
          data-testid="var-reason-input"
          type="text"
          class="cyber-input w-full px-3 py-1.5 text-xs"
          placeholder="用于生产变更审计留痕"
        />
      </div>
    </form>
    <template #footer>
      <button type="button" class="btn btn-secondary btn-sm" @click="emit('close')">取消</button>
      <button type="submit" form="var-edit-form" class="btn btn-primary btn-sm" :disabled="saving">
        {{ saving ? '保存中...' : '保存变量' }}
      </button>
    </template>
  </BaseModal>
</template>
