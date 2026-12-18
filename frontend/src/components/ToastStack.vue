<script setup lang="ts">
import { useUiStore } from '@/stores/ui'

const ui = useUiStore()

function accent(type: string): string {
  if (type === 'error') return 'border-l-4 border-status-danger text-ink-strong'
  if (type === 'success') return 'border-l-4 border-status-success text-ink-strong'
  if (type === 'warning') return 'border-l-4 border-status-warning text-ink-strong'
  return 'border-l-4 border-line-strong text-ink-strong'
}

function dot(type: string): string {
  if (type === 'error') return 'bg-rose-600'
  if (type === 'success') return 'bg-emerald-600'
  if (type === 'warning') return 'bg-amber-600'
  return 'bg-ink-subtle'
}
</script>

<template>
  <!-- 窄屏时左右留边距（inset-x-4），≥sm 恢复右上限定，避免溢出视口。 -->
  <div
    class="toast-stack pointer-events-none fixed inset-x-4 bottom-5 z-[70] flex flex-col gap-2 sm:inset-x-auto sm:right-6 sm:max-w-md"
    aria-live="polite"
    aria-atomic="false"
  >
    <TransitionGroup name="toast">
      <div
        v-for="toast in ui.toasts"
        :key="toast.id"
        class="surface-card pointer-events-auto flex items-center gap-2.5 rounded-card border border-line px-4 py-2.5 text-sm shadow-overlay"
        :class="accent(toast.type)"
        :role="toast.type === 'error' ? 'alert' : 'status'"
      >
        <span class="h-2 w-2 shrink-0 rounded-full" :class="dot(toast.type)"></span>
        <span class="min-w-0 flex-1 break-words text-ink-strong">{{ toast.text }}</span>
        <button
          type="button"
          class="shrink-0 rounded-control px-1 text-xs text-ink-subtle hover:bg-surface-hover hover:text-ink-strong"
          aria-label="关闭提示"
          @click="ui.dismissToast(toast.id)"
        >
          ✕
        </button>
      </div>
    </TransitionGroup>
  </div>
</template>

<style scoped>
.toast-enter-active,
.toast-leave-active {
  transition:
    opacity 0.18s ease,
    transform 0.18s ease;
}
.toast-enter-from,
.toast-leave-to {
  opacity: 0;
  transform: translateY(6px);
}
</style>
