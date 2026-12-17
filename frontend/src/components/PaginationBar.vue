<script setup lang="ts">
import { computed } from 'vue'
import { ChevronLeft, ChevronRight } from '@lucide/vue'

const props = defineProps<{ page: number; pageSize: number; total: number }>()
const emit = defineEmits<{
  (event: 'update:page', value: number): void
  (event: 'update:pageSize', value: number): void
}>()

const totalPages = computed(() => Math.max(1, Math.ceil(props.total / props.pageSize)))
const rangeStart = computed(() => (props.total === 0 ? 0 : (props.page - 1) * props.pageSize + 1))
const rangeEnd = computed(() => Math.min(props.total, props.page * props.pageSize))

function go(page: number): void {
  const target = Math.min(totalPages.value, Math.max(1, page))
  if (target !== props.page) emit('update:page', target)
}

function changeSize(event: Event): void {
  emit('update:pageSize', Number((event.target as HTMLSelectElement).value))
}
</script>

<template>
  <div class="flex flex-wrap items-center justify-between gap-2 border-t border-line px-4 py-3 text-xs text-ink-muted">
    <span>第 {{ rangeStart }}-{{ rangeEnd }} 条 / 共 {{ total }} 条</span>
    <div class="flex items-center gap-2">
      <label class="flex items-center gap-1">
        每页
        <select class="cyber-input rounded-control px-2 py-1 text-xs" :value="pageSize" @change="changeSize">
          <option :value="10">10</option>
          <option :value="20">20</option>
          <option :value="50">50</option>
          <option :value="100">100</option>
        </select>
      </label>
      <button
        type="button"
        class="rounded-control border border-line bg-surface px-2 py-1 text-ink hover:bg-surface-hover disabled:opacity-40"
        :disabled="page <= 1"
        aria-label="上一页"
        @click="go(page - 1)"
      >
        <ChevronLeft class="h-3.5 w-3.5" aria-hidden="true" />
      </button>
      <span class="font-mono text-ink-strong">{{ page }} / {{ totalPages }}</span>
      <button
        type="button"
        class="rounded-control border border-line bg-surface px-2 py-1 text-ink hover:bg-surface-hover disabled:opacity-40"
        :disabled="page >= totalPages"
        aria-label="下一页"
        @click="go(page + 1)"
      >
        <ChevronRight class="h-3.5 w-3.5" aria-hidden="true" />
      </button>
    </div>
  </div>
</template>
