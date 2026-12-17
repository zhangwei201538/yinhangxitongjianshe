<script setup lang="ts">
import { reactive, ref } from 'vue'
import BaseModal from '@/components/BaseModal.vue'
import ErrorBanner from '@/components/shared/ErrorBanner.vue'
import { updateApp, type BankApplication } from '@/api/bankPlatform'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'

const props = defineProps<{
  app: BankApplication
}>()

const emit = defineEmits<{
  (event: 'close'): void
  (event: 'updated', app: BankApplication): void
}>()

const appContext = useAppContextStore()
const auth = useAuthStore()
const ui = useUiStore()

const saving = ref(false)
const errorMessage = ref('')
const form = reactive({
  name: props.app.name,
  department: props.app.department || '',
  tier: props.app.tier || 'tier2',
  dev_owner: props.app.dev_owner || '',
  qa_owner: props.app.qa_owner || '',
  ops_owner: props.app.ops_owner || props.app.owner_username || '',
  description: props.app.description || '',
  dev_registry: props.app.dev_registry || '',
  preprod_registry: props.app.preprod_registry || '',
  prod_registry: props.app.prod_registry || '',
  status: props.app.status || 'active',
})

async function submitEditApp(): Promise<void> {
  if (saving.value) return
  errorMessage.value = ''
  if (!form.name.trim()) {
    errorMessage.value = '应用名称不能为空'
    return
  }
  saving.value = true
  try {
    const payload = auth.isAdmin
      ? {
          name: form.name.trim(),
          department: form.department.trim(),
          tier: form.tier,
          dev_owner: form.dev_owner.trim(),
          qa_owner: form.qa_owner.trim(),
          ops_owner: form.ops_owner.trim(),
          description: form.description.trim(),
          dev_registry: form.dev_registry.trim(),
          preprod_registry: form.preprod_registry.trim(),
          prod_registry: form.prod_registry.trim(),
          status: form.status,
        }
      : {
          name: form.name.trim(),
          department: form.department.trim(),
          description: form.description.trim(),
        }
    const updated = await updateApp(props.app.id, payload)
    ui.notify('应用档案与镜像库地址已更新', 'success')
    void appContext.refreshApps()
    emit('updated', updated)
  } catch (err) {
    errorMessage.value = (err as Error).message || '更新应用档案失败'
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <BaseModal
    title="编辑业务系统档案"
    width-class="max-w-2xl"
    :close-on-overlay="false"
    @close="emit('close')"
  >
    <form id="app-edit-form" class="space-y-3 text-ink" @submit.prevent="submitEditApp">
      <ErrorBanner :message="errorMessage" />
      <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">应用名称 *</label>
          <input v-model="form.name" type="text" class="cyber-input w-full px-3 py-1.5 text-xs" />
        </div>
        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">所属部门 / 条线</label>
          <input v-model="form.department" type="text" class="cyber-input w-full px-3 py-1.5 text-xs" />
        </div>
        <div v-if="auth.isAdmin">
          <label class="mb-1 block text-xs font-medium text-ink-muted">系统等级</label>
          <select
            v-model="form.tier"
            data-testid="app-edit-tier"
            :disabled="!auth.isAdmin"
            class="cyber-input w-full px-3 py-1.5 text-xs"
          >
            <option value="tier1">核心系统 (Tier-1)</option>
            <option value="tier2">重要系统 (Tier-2)</option>
            <option value="tier3">一般系统 (Tier-3)</option>
          </select>
        </div>
        <div v-if="auth.isAdmin">
          <label class="mb-1 block text-xs font-medium text-ink-muted">应用状态</label>
          <select
            v-model="form.status"
            data-testid="app-edit-status"
            :disabled="!auth.isAdmin"
            class="cyber-input w-full px-3 py-1.5 text-xs"
          >
            <option value="active">在役运行 (active)</option>
            <option value="archived">已归档 (archived)</option>
          </select>
        </div>
      </div>
      <div v-if="auth.isAdmin" class="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">开发负责人 (Dev)</label>
          <input
            v-model="form.dev_owner"
            type="text"
            data-testid="app-edit-dev-owner"
            :disabled="!auth.isAdmin"
            class="cyber-input w-full px-3 py-1.5 text-xs"
          />
        </div>
        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">测试负责人 (QA)</label>
          <input
            v-model="form.qa_owner"
            type="text"
            data-testid="app-edit-qa-owner"
            :disabled="!auth.isAdmin"
            class="cyber-input w-full px-3 py-1.5 text-xs"
          />
        </div>
        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">运维负责人 (Ops)</label>
          <input
            v-model="form.ops_owner"
            type="text"
            data-testid="app-edit-ops-owner"
            :disabled="!auth.isAdmin"
            class="cyber-input w-full px-3 py-1.5 text-xs"
          />
        </div>
      </div>
      <div>
        <label class="mb-1 block text-xs font-medium text-ink-muted">系统职责描述</label>
        <textarea v-model="form.description" rows="2" class="cyber-input w-full px-3 py-1.5 text-xs"></textarea>
      </div>
      <div v-if="auth.isAdmin" class="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
        <div>
          <label class="mb-1 block text-[11px] font-medium text-ink-muted">DEV 镜像库</label>
          <input
            v-model="form.dev_registry"
            type="text"
            data-testid="app-edit-dev-registry"
            :disabled="!auth.isAdmin"
            class="cyber-input w-full px-2.5 py-1.5 text-xs tabular-mono"
          />
        </div>
        <div>
          <label class="mb-1 block text-[11px] font-medium text-ink-muted">PREPROD 镜像库</label>
          <input
            v-model="form.preprod_registry"
            type="text"
            data-testid="app-edit-preprod-registry"
            :disabled="!auth.isAdmin"
            class="cyber-input w-full px-2.5 py-1.5 text-xs tabular-mono"
          />
        </div>
        <div>
          <label class="mb-1 block text-[11px] font-medium text-ink-muted">PROD 镜像库</label>
          <input
            v-model="form.prod_registry"
            type="text"
            data-testid="app-edit-prod-registry"
            :disabled="!auth.isAdmin"
            class="cyber-input w-full px-2.5 py-1.5 text-xs tabular-mono"
          />
        </div>
      </div>
      <div
        v-if="!auth.isAdmin"
        data-testid="app-edit-admin-only-notice"
        class="rounded-control border border-line bg-surface-raised px-3 py-2 text-[11px] text-ink-subtle"
      >
        系统等级、三负责人、归档状态及三环境镜像仓库地址仅全局管理员可修改。
      </div>
    </form>
    <template #footer>
      <button type="button" class="btn btn-secondary btn-sm" @click="emit('close')">取消</button>
      <button type="submit" form="app-edit-form" class="btn btn-primary btn-sm" :disabled="saving">
        {{ saving ? '保存中...' : '保存档案' }}
      </button>
    </template>
  </BaseModal>
</template>
