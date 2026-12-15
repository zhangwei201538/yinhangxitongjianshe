<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { Bell, Menu } from '@lucide/vue'
import { useAuthStore } from '@/stores/auth'
import { useSystemStore } from '@/stores/system'
import { fmtClock, timeZoneLabel } from '@/utils/time'

defineProps<{ alertsOpen: boolean }>()
const emit = defineEmits<{ (event: 'toggle-menu'): void; (event: 'toggle-alerts'): void }>()

const route = useRoute()
const auth = useAuthStore()
const system = useSystemStore()

const title = computed(() => String(route.meta.label ?? 'AETHER-OPS'))
const online = computed(() => system.overview?.kpis.online_nodes ?? 0)
const total = computed(() => system.overview?.kpis.total_nodes ?? 0)
const firing = computed(() => system.overview?.kpis.firing_alerts_count ?? 0)

const clockText = ref('')
const zoneLabel = timeZoneLabel()
let timer: number | null = null

function updateClock(): void {
  if (document.hidden) return
  clockText.value = fmtClock(new Date())
}

function stopClock(): void {
  if (timer !== null) {
    window.clearInterval(timer)
    timer = null
  }
}

function startClock(): void {
  stopClock()
  updateClock()
  timer = window.setInterval(updateClock, 1000)
}

function onVisibilityChange(): void {
  // No timer work while the tab is hidden; refresh immediately when visible.
  if (document.hidden) stopClock()
  else startClock()
}

onMounted(() => {
  // Starting a 1s interval while the tab is hidden is wasted work; the
  // visibility handler starts it as soon as the tab becomes visible.
  if (!document.hidden) startClock()
  document.addEventListener('visibilitychange', onVisibilityChange)
})

onUnmounted(() => {
  stopClock()
  document.removeEventListener('visibilitychange', onVisibilityChange)
})
</script>

<template>
  <header
    class="app-header sticky top-0 z-20 flex h-16 min-w-0 items-center justify-between gap-2 px-4 lg:px-8"
  >
    <div class="flex min-w-0 flex-1 items-center gap-3">
      <button
        type="button"
        class="rounded border border-brand-500/30 px-2 py-1 text-xs text-brand-300 lg:hidden"
        aria-label="打开菜单"
        @click="emit('toggle-menu')"
      >
        <Menu class="h-4 w-4" aria-hidden="true" />
      </button>
      <div class="min-w-0">
        <h2 class="min-w-0 truncate text-base font-semibold tracking-tight text-slate-100">{{ title }}</h2>
      </div>
      <span class="hidden rounded-lg border border-slate-700 bg-slate-900/50 px-2 py-1 text-xs text-slate-300 sm:inline">
        <span class="mr-1.5 inline-block h-1.5 w-1.5 rounded-full bg-emerald-400"></span>
        在线 {{ online }}/{{ total }}
      </span>
      <span
        v-if="!auth.isOperator"
        class="shrink-0 hidden rounded border border-slate-600 bg-slate-700/60 px-2 py-0.5 text-[11px] text-slate-300 sm:inline"
      >
        只读视图 (Viewer)
      </span>
    </div>

    <div class="flex shrink-0 items-center gap-3">
      <span class="hidden font-mono text-xs text-slate-400 md:inline" :title="`本地时区: ${zoneLabel}`">
        {{ clockText }} · {{ zoneLabel }}
      </span>
      <button
        type="button"
        class="relative flex items-center gap-2 rounded-lg border px-3 py-2 text-xs transition"
        :class="
          firing > 0
            ? 'border-rose-400/40 bg-rose-500/10 text-rose-200'
            : 'border-slate-700 bg-slate-900/50 text-slate-300 hover:border-slate-600'
        "
        :aria-expanded="alertsOpen ? 'true' : 'false'"
        @click="emit('toggle-alerts')"
      >
        <Bell class="h-3.5 w-3.5" aria-hidden="true" />
        <span>实时告警 ({{ firing }})</span>
      </button>
    </div>
  </header>
</template>
