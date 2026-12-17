<script setup lang="ts">
import { reactive, ref } from 'vue'
import BaseModal from '@/components/BaseModal.vue'
import AppPicker from '@/components/shared/AppPicker.vue'
import ErrorBanner from '@/components/shared/ErrorBanner.vue'
import { createCollaboration, type AlertCollaborationItem } from '@/api/bankPlatform'
import { useAppContextStore } from '@/stores/appContext'
import { useUiStore } from '@/stores/ui'

const props = defineProps<{
  defaultAppId: number | ''
  alertEventId?: number | null
  initialTitle?: string
  initialSeverity?: 'critical' | 'warning' | 'info'
  initialSummary?: string
}>()

const emit = defineEmits<{
  (event: 'close'): void
  (event: 'created', collab: AlertCollaborationItem): void
}>()

const appContext = useAppContextStore()
const ui = useUiStore()

const creatingCollab = ref(false)
const createError = ref('')
const createForm = reactive({
  app_id: props.defaultAppId,
  alert_event_id: props.alertEventId ?? null,
  title: props.initialTitle ?? '',
  severity: props.initialSeverity ?? ('warning' as 'critical' | 'warning' | 'info'),
  summary: props.initialSummary ?? '',
})

async function submitCreateCollab(): Promise<void> {
  if (creatingCollab.value) return
  createError.value = ''
  if (!createForm.app_id) {
    createError.value = '请选择协同单所属业务系统'
    return
  }
  if (!createForm.title.trim()) {
    createError.value = '请输入告警协同标题'
    return
  }

  creatingCollab.value = true
  try {
    const created = await createCollaboration({
      app_id: Number(createForm.app_id),
      alert_event_id: createForm.alert_event_id ?? undefined,
      title: createForm.title.trim(),
      severity: createForm.severity,
      summary: createForm.summary.trim(),
    })
    ui.notify('告警协同处理贴已创建', 'success')
    void appContext.refreshNotifications()
    emit('created', created)
  } catch (err) {
    createError.value = (err as Error).message || '发起告警协同失败'
  } finally {
    creatingCollab.value = false
  }
}
</script>

<template>
  <BaseModal
    title="发起告警协同处理"
    width-class="max-w-lg"
    :close-on-overlay="false"
    @close="emit('close')"
  >
    <form
      id="create-collab-form"
      data-testid="create-collab-modal"
      class="space-y-3 text-ink"
      @submit.prevent="submitCreateCollab"
    >
      <ErrorBanner :message="createError" />

      <div>
        <label class="mb-1 block text-xs font-medium text-ink-muted">所属业务系统 *</label>
        <AppPicker v-model="createForm.app_id" mode="select" select-test-id="create-collab-app" />
      </div>

      <div class="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <div class="sm:col-span-2">
          <label class="mb-1 block text-xs font-medium text-ink-muted">协同主题 *</label>
          <input
            v-model="createForm.title"
            type="text"
            data-testid="create-collab-title"
            placeholder="简述故障现象"
            class="cyber-input w-full px-3 py-1.5 text-xs"
          />
        </div>
        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">级别</label>
          <select v-model="createForm.severity" class="cyber-input w-full px-3 py-1.5 text-xs">
            <option value="critical">严重 (critical)</option>
            <option value="warning">警告 (warning)</option>
            <option value="info">信息 (info)</option>
          </select>
        </div>
      </div>

      <div>
        <label class="mb-1 block text-xs font-medium text-ink-muted">排查上下文与 @ 提及人员</label>
        <textarea
          v-model="createForm.summary"
          rows="3"
          data-testid="create-collab-summary"
          placeholder="补充报错现象，输入 @用户名 可触发站内通知"
          class="cyber-input w-full px-3 py-2 text-xs"
        ></textarea>
      </div>
    </form>
    <template #footer>
      <button type="button" class="btn btn-secondary btn-sm" @click="emit('close')">取消</button>
      <button
        type="submit"
        form="create-collab-form"
        data-testid="create-collab-submit"
        class="btn btn-primary btn-sm"
        :disabled="creatingCollab"
      >
        {{ creatingCollab ? '创建中...' : '发起协同' }}
      </button>
    </template>
  </BaseModal>
</template>
