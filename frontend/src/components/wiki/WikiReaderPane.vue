<script setup lang="ts">
import { Edit3, FilePlus2, History, Trash2 } from '@lucide/vue'
import SafeMarkdownView from '@/components/SafeMarkdownView.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import type { WikiPageItem } from '@/api/bankPlatform'
import { fmtTime } from '@/utils/time'

defineProps<{
  page: WikiPageItem
  loading: boolean
  canWrite: boolean
  categoryLabel: string
  categoryTone: 'info' | 'success' | 'warning' | 'danger' | 'neutral'
}>()

const emit = defineEmits<{
  (e: 'openHistory'): void
  (e: 'newChild', parentId: number): void
  (e: 'edit'): void
  (e: 'delete'): void
}>()
</script>

<template>
  <div class="flex flex-wrap items-start justify-between gap-3 border-b border-line pb-3">
    <div>
      <div class="flex flex-wrap items-center gap-2">
        <StatusBadge :tone="categoryTone" :label="categoryLabel" />
        <span class="tabular-mono rounded bg-surface-raised px-1.5 py-0.5 text-[11px] font-semibold text-ink-brand">
          v{{ page.version }}
        </span>
        <span class="tabular-mono text-[11px] text-ink-subtle">{{ page.slug }}</span>
      </div>
      <h2 class="mt-2 text-lg font-bold text-ink-strong">{{ page.title }}</h2>
      <div class="mt-1 text-[11px] text-ink-muted">
        最近更新人：<span class="font-semibold text-ink-strong">{{ page.updated_by || 'system' }}</span> ·
        更新时间：<span class="tabular-mono">{{ fmtTime(page.updated_at) }}</span>
      </div>
    </div>

    <div class="flex flex-wrap items-center gap-1.5">
      <button
        type="button"
        data-testid="wiki-history-btn"
        class="btn btn-secondary btn-sm"
        @click="emit('openHistory')"
      >
        <History class="h-3.5 w-3.5" />
        <span>版本历史</span>
      </button>
      <template v-if="canWrite">
        <button
          type="button"
          data-testid="wiki-new-child-btn"
          class="btn btn-secondary btn-sm"
          @click="emit('newChild', page.id)"
        >
          <FilePlus2 class="h-3.5 w-3.5" />
          <span>新建子页</span>
        </button>
        <button type="button" data-testid="wiki-edit-btn" class="btn btn-primary btn-sm" @click="emit('edit')">
          <Edit3 class="h-3.5 w-3.5" />
          <span>编辑</span>
        </button>
        <button type="button" data-testid="wiki-delete-btn" class="btn btn-danger btn-sm" @click="emit('delete')">
          <Trash2 class="h-3.5 w-3.5" />
          <span>删除</span>
        </button>
      </template>
    </div>
  </div>

  <div v-if="loading" class="py-10 text-center text-xs text-ink-subtle">加载文档内容中...</div>
  <div v-else class="rounded-card border border-line bg-surface-raised p-5">
    <SafeMarkdownView :content="page.content_md || ''" />
  </div>
</template>
