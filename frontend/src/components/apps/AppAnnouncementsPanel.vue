<script setup lang="ts">
import { CalendarClock, Megaphone, Pin, Plus, Trash2 } from '@lucide/vue'
import StatusBadge from '@/components/StatusBadge.vue'
import type { AppAnnouncementItem } from '@/api/bankPlatform'
import { fmtTime } from '@/utils/time'

defineProps<{
  announcements: AppAnnouncementItem[]
  canEditAppContent: boolean
}>()

const emit = defineEmits<{
  (event: 'create'): void
  (event: 'edit', ann: AppAnnouncementItem): void
  (event: 'remove', ann: AppAnnouncementItem): void
}>()

function severityMeta(severity: string): { label: string; tone: 'info' | 'warning' | 'danger' } {
  if (severity === 'critical') return { label: '重要/高危', tone: 'danger' }
  if (severity === 'warning') return { label: '变更预警', tone: 'warning' }
  return { label: '维护通知', tone: 'info' }
}
</script>

<template>
  <div class="surface-card flex flex-col gap-3 p-4 xl:col-span-5">
    <div class="flex items-center justify-between gap-2 border-b border-line pb-2.5">
      <div class="flex items-center gap-2">
        <Megaphone class="h-4 w-4 text-ink-brand" />
        <h3 class="text-sm font-semibold text-ink-strong">应用公告与维护排期</h3>
      </div>
      <button
        v-if="canEditAppContent"
        type="button"
        class="btn btn-primary btn-sm"
        @click="emit('create')"
      >
        <Plus class="h-3.5 w-3.5" />
        <span>发布维护公告</span>
      </button>
    </div>

    <div class="max-h-80 space-y-2.5 overflow-y-auto">
      <div
        v-if="announcements.length === 0"
        class="rounded-control border border-dashed border-line py-8 text-center text-xs text-ink-subtle"
      >
        暂无维护窗口或变更公告
      </div>
      <div
        v-for="ann in announcements"
        :key="ann.id"
        class="rounded-card border border-line bg-surface-raised p-3"
      >
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-center gap-1.5">
            <Pin v-if="ann.is_pinned" class="h-3.5 w-3.5 text-ink-brand" />
            <StatusBadge :tone="severityMeta(ann.severity).tone" :label="severityMeta(ann.severity).label" />
            <span
              class="env-pill"
              :class="ann.env === 'all' ? 'border-line bg-surface text-ink-muted' : `env-pill-${ann.env}`"
            >
              {{ ann.env.toUpperCase() }}
            </span>
          </div>
          <span class="tabular-mono text-[10px] text-ink-subtle">{{ fmtTime(ann.created_at) }}</span>
        </div>
        <div class="mt-1.5 text-xs font-semibold text-ink-strong">{{ ann.title }}</div>
        <p v-if="ann.content" class="mt-1 whitespace-pre-wrap text-[11px] leading-relaxed text-ink-muted">
          {{ ann.content }}
        </p>
        <div class="mt-2 flex flex-wrap items-center justify-between gap-2 text-[11px] text-ink-subtle">
          <span v-if="ann.planned_update_time" class="flex items-center gap-1 text-ink-brand">
            <CalendarClock class="h-3.5 w-3.5" />
            <span>预计更新窗口：{{ fmtTime(ann.planned_update_time) }}</span>
          </span>
          <div class="flex items-center gap-2">
            <span>发布人: {{ ann.created_by || 'system' }}</span>
            <template v-if="canEditAppContent">
              <button
                type="button"
                :data-testid="`edit-announcement-btn-${ann.id}`"
                class="rounded border border-line bg-surface px-1.5 py-0.5 text-[11px] text-ink hover:bg-surface-hover"
                @click="emit('edit', ann)"
              >
                编辑
              </button>
              <button
                type="button"
                :data-testid="`delete-announcement-btn-${ann.id}`"
                class="inline-flex items-center gap-0.5 rounded border border-status-danger/30 bg-surface px-1.5 py-0.5 text-[11px] text-status-danger hover:bg-status-danger/10"
                @click="emit('remove', ann)"
              >
                <Trash2 class="h-3 w-3" />
                <span>删除</span>
              </button>
            </template>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
