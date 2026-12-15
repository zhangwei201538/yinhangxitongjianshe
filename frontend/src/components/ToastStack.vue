<script setup lang="ts">
import { useUiStore } from '@/stores/ui'

const ui = useUiStore()

function accent(type: string): string {
  if (type === 'error') return 'border-rose-500/80 text-rose-200'
  if (type === 'success') return 'border-emerald-400/60 text-emerald-100'
  if (type === 'warning') return 'border-amber-400/70 text-amber-100'
  return 'border-slate-500/60 text-slate-200'
}

function dot(type: string): string {
  if (type === 'error') return 'bg-rose-400'
  if (type === 'success') return 'bg-emerald-400'
  if (type === 'warning') return 'bg-amber-400'
  return 'bg-slate-300'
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
        class="glass-card pointer-events-auto flex items-center gap-2 rounded-lg border px-4 py-2.5 text-sm"
        :class="accent(toast.type)"
        :role="toast.type === 'error' ? 'alert' : 'status'"
      >
        <span class="h-2 w-2 shrink-0 rounded-full" :class="dot(toast.type)"></span>
        <span class="min-w-0 flex-1 break-words">{{ toast.text }}</span>
        <button type="button" class="shrink-0 text-xs text-slate-400 hover:text-white" aria-label="关闭提示" @click="ui.dismissToast(toast.id)">
          ✕
        </button>
      </div>
    </TransitionGroup>
  </div>
</template>

<style scoped>
.toast-enter-active,
.toast-leave-active {
  transition: opacity 0.18s ease, transform 0.18s ease;
}
.toast-enter-from,
.toast-leave-to {
  opacity: 0;
  transform: translateY(6px);
}
</style>
