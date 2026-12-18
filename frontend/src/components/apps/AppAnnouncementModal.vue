<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import BaseModal from '@/components/BaseModal.vue'
import {
  createAppAnnouncement,
  updateAppAnnouncement,
  type AppAnnouncementItem,
  type BankEnv,
} from '@/api/bankPlatform'
import { useUiStore } from '@/stores/ui'

const props = defineProps<{
  appId: number
  defaultEnv: BankEnv | 'all'
  editing?: AppAnnouncementItem | null
}>()

const emit = defineEmits<{
  (event: 'close'): void
  (event: 'created', item: AppAnnouncementItem): void
  (event: 'saved', item: AppAnnouncementItem): void
}>()

const ui = useUiStore()
const saving = ref(false)
const isEditing = computed(() => Boolean(props.editing))

function toDatetimeLocal(iso: string | null | undefined): string {
  if (!iso) return ''
  const dt = new Date(iso)
  if (Number.isNaN(dt.getTime())) return ''
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${dt.getFullYear()}-${pad(dt.getMonth() + 1)}-${pad(dt.getDate())}T${pad(dt.getHours())}:${pad(dt.getMinutes())}`
}

const form = reactive({
  title: props.editing?.title ?? '',
  content: props.editing?.content ?? '',
  planned_update_time: toDatetimeLocal(props.editing?.planned_update_time),
  env: (props.editing?.env ?? props.defaultEnv) as BankEnv | 'all',
  severity: (props.editing?.severity ?? 'info') as 'info' | 'warning' | 'critical',
  is_pinned: Boolean(props.editing?.is_pinned),
})

async function submitAnnouncement(): Promise<void> {
  if (saving.value) return
  if (!form.title.trim()) {
    ui.notify('请输入公告标题', 'warning')
    return
  }
  saving.value = true
  try {
    const payload = {
      title: form.title.trim(),
      content: form.content.trim(),
      planned_update_time: form.planned_update_time ? new Date(form.planned_update_time).toISOString() : null,
      env: form.env,
      severity: form.severity,
      is_pinned: form.is_pinned,
    }
    if (props.editing) {
      const updated = await updateAppAnnouncement(props.appId, props.editing.id, payload)
      ui.notify('应用维护公告已更新', 'success')
      emit('saved', updated)
    } else {
      const created = await createAppAnnouncement(props.appId, payload)
      ui.notify('应用维护公告已发布', 'success')
      emit('created', created)
    }
  } catch (err) {
    ui.notify((err as Error).message || (isEditing.value ? '更新公告失败' : '发布公告失败'), 'error')
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <BaseModal
    :title="isEditing ? '编辑应用维护排期与变更公告' : '发布应用维护排期与变更公告'"
    width-class="max-w-lg"
    :close-on-overlay="false"
    @close="emit('close')"
  >
    <form id="app-ann-form" class="space-y-3 text-ink" @submit.prevent="submitAnnouncement">
      <div>
        <label class="mb-1 block text-xs font-medium text-ink-muted">公告标题 *</label>
        <input
          v-model="form.title"
          type="text"
          class="cyber-input w-full px-3 py-1.5 text-xs"
          placeholder="例如：【投产窗口】v2.4.0 例行版本升级"
        />
      </div>
      <div class="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">适用环境</label>
          <select v-model="form.env" class="cyber-input w-full px-3 py-1.5 text-xs">
            <option value="prod">prod</option>
            <option value="preprod">preprod</option>
            <option value="dev">dev</option>
            <option value="all">全部环境</option>
          </select>
        </div>
        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">级别</label>
          <select v-model="form.severity" class="cyber-input w-full px-3 py-1.5 text-xs">
            <option value="info">维护通知</option>
            <option value="warning">变更预警</option>
            <option value="critical">紧急通告</option>
          </select>
        </div>
        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">预计更新窗口</label>
          <input
            v-model="form.planned_update_time"
            type="datetime-local"
            class="cyber-input w-full px-2.5 py-1.5 text-xs"
          />
        </div>
      </div>
      <div>
        <label class="mb-1 block text-xs font-medium text-ink-muted">公告详情与影响范围</label>
        <textarea
          v-model="form.content"
          rows="3"
          class="cyber-input w-full px-3 py-1.5 text-xs"
          placeholder="说明变更影响、预计耗时与值守联系方式..."
        ></textarea>
      </div>
      <label class="flex items-center gap-2 text-xs text-ink">
        <input v-model="form.is_pinned" type="checkbox" class="accent-brand-600" />
        <span>置顶展示在应用工作台</span>
      </label>
    </form>
    <template #footer>
      <button type="button" class="btn btn-secondary btn-sm" @click="emit('close')">取消</button>
      <button type="submit" form="app-ann-form" class="btn btn-primary btn-sm" :disabled="saving">
        {{ saving ? (isEditing ? '保存中...' : '发布中...') : isEditing ? '保存修改' : '确认发布' }}
      </button>
    </template>
  </BaseModal>
</template>
