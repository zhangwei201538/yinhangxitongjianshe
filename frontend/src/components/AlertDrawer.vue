<script setup lang="ts">
import { nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { useSystemStore } from '@/stores/system'
import { useUiStore } from '@/stores/ui'
import { statusBadgeClass, statusLabel } from '@/utils/display'
import { fmtTime } from '@/utils/time'
import type { AlertEvent } from '@/api/types'

const props = defineProps<{ open: boolean }>()
const emit = defineEmits<{ (event: 'close'): void }>()

const router = useRouter()
const auth = useAuthStore()
const system = useSystemStore()
const ui = useUiStore()
const busyIds = ref(new Set<number>())
const drawer = ref<HTMLElement | null>(null)

async function act(event: AlertEvent, action: 'ack' | 'resolve'): Promise<void> {
  if (busyIds.value.has(event.id)) return
  busyIds.value.add(event.id)
  try {
    await api.post(`/alerts/events/${event.id}/${action}`, {})
    ui.notify(action === 'ack' ? `告警 #${event.id} 已确认` : `告警 #${event.id} 已解决`, 'success')
    await system.loadOverview(true)
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  } finally {
    busyIds.value.delete(event.id)
  }
}

function viewAll(): void {
  emit('close')
  void router.push('/alerts')
}

function onKeydown(e: KeyboardEvent): void {
  if (e.key === 'Escape' && props.open) emit('close')
}

function syncEscapeListener(open: boolean): void {
  // A closed drawer must not react to Escape (and close itself over a modal).
  window.removeEventListener('keydown', onKeydown)
  if (open) window.addEventListener('keydown', onKeydown)
}

watch(() => props.open, syncEscapeListener, { immediate: true })
watch(
  () => props.open,
  async (open) => {
    if (!open) return
    await nextTick()
    // Move keyboard focus into the drawer so Escape/act buttons work immediately.
    drawer.value?.focus()
  },
  { immediate: true },
)
onBeforeUnmount(() => window.removeEventListener('keydown', onKeydown))
</script>

<template>
  <div v-if="open">
    <!-- Transparent outside-click layer: closes the drawer without covering modals (z-50). -->
    <div class="fixed inset-0 z-30" aria-hidden="true" @mousedown.self="emit('close')"></div>
    <div
      ref="drawer"
      tabindex="-1"
      class="glass-card fixed right-5 top-16 z-40 flex max-h-[75vh] w-96 max-w-[calc(100vw-2.5rem)] flex-col overflow-hidden rounded-xl border-rose-500/50 outline-none"
      role="region"
      aria-label="实时告警浮窗"
    >
    <div class="flex items-center justify-between border-b border-rose-500/30 bg-rose-500/10 px-4 py-3">
      <div class="flex items-center gap-2 text-xs font-semibold text-rose-200">
        <span class="pulse-dot bg-rose-500 text-rose-500"></span>
        <span>实时多级告警浮窗 ({{ system.overview?.firing_alerts.length ?? 0 }})</span>
      </div>
      <button type="button" aria-label="关闭告警浮窗" class="text-xs text-slate-400 hover:text-white" @click="emit('close')">关闭</button>
    </div>
    <div class="space-y-2.5 overflow-y-auto p-3">
      <div v-if="(system.overview?.firing_alerts.length ?? 0) === 0" class="py-6 text-center text-xs text-emerald-300">
        当前集群运行平稳，无活跃告警
      </div>
      <div
        v-for="event in system.overview?.firing_alerts ?? []"
        :key="event.id"
        class="space-y-1.5 rounded-lg border border-rose-500/30 bg-slate-950/75 p-3 text-xs"
      >
        <div class="flex items-center justify-between">
          <span class="font-semibold text-brand-200">{{ event.hostname }}</span>
          <span class="rounded px-1.5 py-0.5 text-[10px] uppercase" :class="statusBadgeClass(event.severity)">
            {{ statusLabel(event.severity) }}
          </span>
        </div>
        <div class="leading-relaxed text-slate-300">{{ event.message }}</div>
        <div class="flex items-center justify-between pt-1">
          <span class="font-mono text-[10px] text-slate-400">{{ fmtTime(event.fired_at) }}</span>
          <div v-if="auth.isOperator" class="space-x-1.5">
            <button
              type="button"
              class="rounded bg-amber-500/20 px-2 py-0.5 text-[11px] text-amber-200 disabled:opacity-50"
              :disabled="busyIds.has(event.id)"
              @click="act(event, 'ack')"
            >
              确认
            </button>
            <button
              type="button"
              class="rounded bg-emerald-500/20 px-2 py-0.5 text-[11px] text-emerald-200 disabled:opacity-50"
              :disabled="busyIds.has(event.id)"
              @click="act(event, 'resolve')"
            >
              解决
            </button>
          </div>
        </div>
      </div>
      <div v-if="(system.overview?.firing_alerts.length ?? 0) > 0" class="pt-1 text-center">
        <button type="button" class="text-[11px] text-brand-300 underline-offset-2 hover:text-brand-200 hover:underline" @click="viewAll">
          查看全部告警 →
        </button>
      </div>
    </div>
  </div>
  </div>
</template>
