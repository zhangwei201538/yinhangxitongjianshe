<script setup lang="ts">
import { RotateCcw } from '@lucide/vue'
import BaseModal from '@/components/BaseModal.vue'
import SafeMarkdownView from '@/components/SafeMarkdownView.vue'
import type { WikiPageVersionItem } from '@/api/bankPlatform'
import { fmtTime } from '@/utils/time'

defineProps<{
  loadingVersions: boolean
  versions: WikiPageVersionItem[]
  previewVersion: WikiPageVersionItem | null
  currentVersion: number | undefined
  canWrite: boolean
  rollingBack: boolean
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'selectVersion', version: WikiPageVersionItem): void
  (e: 'rollback', version: WikiPageVersionItem): void
}>()
</script>

<template>
  <BaseModal title="Wiki 文档版本历史与回滚" width-class="max-w-3xl" @close="emit('close')">
    <div v-if="loadingVersions" class="py-8 text-center text-xs text-ink-muted">正在加载历史版本...</div>
    <div v-else-if="versions.length === 0" class="py-8 text-center text-xs text-ink-subtle">暂无版本快照</div>
    <div v-else class="grid grid-cols-1 gap-4 md:grid-cols-12">
      <div class="max-h-80 space-y-1.5 overflow-y-auto md:col-span-4">
        <button
          v-for="ver in versions"
          :key="ver.version"
          type="button"
          class="flex w-full flex-col rounded-control border p-2.5 text-left text-xs"
          :class="
            previewVersion?.version === ver.version
              ? 'border-brand-600 bg-brand-600/10'
              : 'border-line bg-surface-raised hover:bg-surface-hover'
          "
          @click="emit('selectVersion', ver)"
        >
          <div class="flex items-center justify-between">
            <span class="tabular-mono font-bold text-ink-strong">v{{ ver.version }}</span>
            <span class="text-[11px] text-ink-muted">{{ ver.updated_by || 'system' }}</span>
          </div>
          <div class="mt-0.5 truncate text-[11px] text-ink">{{ ver.title }}</div>
          <div class="tabular-mono mt-0.5 text-[10px] text-ink-subtle">{{ fmtTime(ver.created_at) }}</div>
        </button>
      </div>
      <div class="flex flex-col gap-2 md:col-span-8">
        <template v-if="previewVersion">
          <div class="flex items-center justify-between gap-2 border-b border-line pb-2">
            <span class="text-xs font-semibold text-ink-strong"
              >v{{ previewVersion.version }} · {{ previewVersion.title }}</span
            >
            <button
              v-if="canWrite && previewVersion.version !== currentVersion"
              type="button"
              data-testid="wiki-rollback-version-btn"
              class="btn btn-primary btn-sm"
              :disabled="rollingBack"
              @click="emit('rollback', previewVersion)"
            >
              <RotateCcw class="h-3.5 w-3.5" />
              <span>{{ rollingBack ? '恢复中...' : '恢复此版本' }}</span>
            </button>
          </div>
          <div class="max-h-72 overflow-y-auto rounded-control border border-line bg-surface-raised p-3">
            <SafeMarkdownView :content="previewVersion.content_md" />
          </div>
        </template>
      </div>
    </div>
    <template #footer>
      <button type="button" class="btn btn-secondary btn-sm" @click="emit('close')">关闭</button>
    </template>
  </BaseModal>
</template>
