<script setup lang="ts">
import { AlertCircle, AlertTriangle, Info, RefreshCw } from '@lucide/vue'
import { computed } from 'vue'

const props = withDefaults(
  defineProps<{
    message?: string
    tone?: 'danger' | 'warning' | 'info'
    retryLabel?: string
    showRetry?: boolean
  }>(),
  {
    message: '',
    tone: 'danger',
    retryLabel: '重试',
    showRetry: false,
  },
)

const emit = defineEmits<{
  (event: 'retry'): void
}>()

const toneClass = computed(() => {
  if (props.tone === 'warning') {
    return 'border-amber-500/35 bg-amber-500/10 text-status-warning'
  }
  if (props.tone === 'info') {
    return 'border-sky-500/35 bg-sky-500/10 text-ink-brand'
  }
  return 'border-rose-500/35 bg-rose-500/10 text-status-danger'
})

const iconComponent = computed(() => {
  if (props.tone === 'warning') return AlertTriangle
  if (props.tone === 'info') return Info
  return AlertCircle
})
</script>

<template>
  <div
    v-if="message"
    role="alert"
    class="flex flex-wrap items-center justify-between gap-2 rounded-control border px-3 py-2 text-xs"
    :class="toneClass"
  >
    <div class="flex min-w-0 items-center gap-2">
      <component :is="iconComponent" class="h-4 w-4 shrink-0" aria-hidden="true" />
      <span class="min-w-0 break-words">{{ message }}</span>
    </div>
    <div class="flex shrink-0 items-center gap-2">
      <slot name="actions" />
      <button
        v-if="showRetry"
        type="button"
        class="btn btn-secondary btn-xs inline-flex items-center gap-1"
        @click="emit('retry')"
      >
        <RefreshCw class="h-3 w-3" aria-hidden="true" />
        <span>{{ retryLabel }}</span>
      </button>
    </div>
  </div>
</template>
