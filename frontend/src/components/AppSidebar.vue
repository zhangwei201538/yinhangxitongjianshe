<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { KeyRound, LogOut, Radar, Activity } from '@lucide/vue'
import { NAV_ITEMS } from '@/navigation'
import { useAuthStore } from '@/stores/auth'
import { useSystemStore } from '@/stores/system'

const props = defineProps<{ open: boolean }>()
const emit = defineEmits<{
  (event: 'close'): void
  (event: 'logout'): void
  (event: 'change-password'): void
  (event: 'metrics'): void
}>()

const route = useRoute()
const auth = useAuthStore()
const system = useSystemStore()

const visibleNavItems = computed(() => NAV_ITEMS.filter((item) => auth.can(item.minRole)))
const navGroups = computed(() =>
  [
    { id: 'ops', label: '运维管控', items: visibleNavItems.value.filter((item) => item.group === 'ops') },
    { id: 'release', label: '发布审核', items: visibleNavItems.value.filter((item) => item.group === 'release') },
  ].filter((group) => group.items.length > 0),
)
const firingCount = computed(() => system.overview?.kpis.firing_alerts_count ?? 0)

function roleBadgeClass(role?: string): string {
  if (role === 'admin') return 'bg-brand-500/20 text-brand-300 border border-brand-400/30'
  if (role === 'operator') return 'bg-brand-500/20 text-brand-300 border border-brand-400/30'
  return 'bg-slate-600/20 text-slate-300 border border-slate-500/30'
}

function isActive(path: string): boolean {
  return route.path === path
}

// 移动端抽屉关闭时对键盘/读屏用户完全隐藏（inert 屏蔽焦点与事件）。
// 桌面端（Tailwind lg=1024px）侧栏常驻可见，不能被移动端开关锁死交互。
const isDesktop = ref(false)
const desktopQuery = ref<MediaQueryList | null>(null)

const drawerHidden = computed(() => !props.open && !isDesktop.value)

function syncDesktop(event: { matches: boolean }): void {
  isDesktop.value = event.matches
}

function onKeydown(e: KeyboardEvent): void {
  if (e.key === 'Escape' && props.open) emit('close')
}

/** Escape only belongs to the mobile overlay; a closed/desktop sidebar ignores keys. */
function syncEscapeListener(): void {
  window.removeEventListener('keydown', onKeydown)
  if (props.open && !isDesktop.value) window.addEventListener('keydown', onKeydown)
}

watch(() => props.open, syncEscapeListener)
watch(isDesktop, syncEscapeListener)

onMounted(() => {
  if (typeof window.matchMedia === 'function') {
    desktopQuery.value = window.matchMedia('(min-width: 1024px)')
    isDesktop.value = desktopQuery.value.matches
    desktopQuery.value.addEventListener('change', syncDesktop)
  } else {
    // 极旧环境无 matchMedia 时退化为宽度判断，避免桌面端侧栏被永久 inert。
    isDesktop.value = window.innerWidth >= 1024
  }
  syncEscapeListener()
})
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown)
  desktopQuery.value?.removeEventListener('change', syncDesktop)
  desktopQuery.value = null
})
</script>

<template>
  <aside
    class="app-sidebar fixed top-0 z-40 flex h-screen w-60 shrink-0 flex-col justify-between transition-transform duration-200 lg:sticky"
    :class="open ? 'translate-x-0' : '-translate-x-full lg:translate-x-0'"
    :aria-hidden="drawerHidden || undefined"
    :inert="drawerHidden || undefined"
    aria-label="主导航"
  >
    <div class="overflow-y-auto">
      <div class="flex items-center justify-between border-b border-brand-500/20 px-5 py-5">
        <div class="flex items-center gap-2.5">
          <div class="brand-mark flex h-9 w-9 items-center justify-center rounded-lg">
            <Radar class="h-5 w-5 text-brand-300" aria-hidden="true" />
          </div>
          <div>
            <div class="text-base font-bold tracking-wide text-slate-50">AETHER-OPS</div>
            <div class="mt-0.5 text-[11px] text-slate-500">统一运维与发布审核</div>
          </div>
        </div>
        <button type="button" class="text-xs text-slate-400 hover:text-white lg:hidden" aria-label="关闭菜单" @click="emit('close')">
          ✕
        </button>
      </div>

      <nav class="space-y-3 p-3" aria-label="功能导航">
        <div v-for="group in navGroups" :key="group.id" class="space-y-1">
          <div class="px-2 pb-1 text-[11px] font-semibold uppercase tracking-[0.16em] text-slate-500">
            {{ group.label }}
          </div>
          <RouterLink
            v-for="item in group.items"
            :key="item.id"
            :to="item.to"
            class="flex w-full items-center gap-3 rounded-lg px-3.5 py-2.5 text-left text-sm transition"
            :class="
              isActive(item.to)
                ? 'nav-item-active font-medium'
                : 'text-slate-300 hover:bg-slate-800/50 hover:text-slate-50'
            "
            :aria-current="isActive(item.to) ? 'page' : undefined"
            @click="emit('close')"
          >
            <component :is="item.icon" class="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{{ item.label }}</span>
            <span
              v-if="item.id === 'alerts' && firingCount > 0"
              class="ml-auto rounded-full bg-rose-500 px-1.5 py-0.5 text-[10px] font-bold text-white"
            >
              {{ firingCount }}
            </span>
          </RouterLink>
        </div>
      </nav>
    </div>

    <div class="border-t border-slate-800/80 p-4 text-xs">
      <div class="mb-2 flex items-center justify-between gap-2">
        <div class="flex min-w-0 items-center gap-2">
          <span class="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-slate-700 bg-slate-800/80 text-[11px] font-semibold text-slate-200">
            {{ (auth.user?.username || '?').slice(0, 1).toUpperCase() }}
          </span>
          <div class="min-w-0">
            <div class="truncate font-medium text-slate-200">{{ auth.user?.username }}</div>
            <div class="mt-0.5 flex items-center gap-1 text-[11px] text-slate-500">
              <span class="pulse-dot scale-75 bg-emerald-400 text-emerald-400"></span>
              已登录
            </div>
          </div>
        </div>
        <span class="shrink-0 rounded px-1.5 py-0.5 text-[11px] uppercase" :class="roleBadgeClass(auth.user?.role)">
          {{ auth.user?.role }}
        </span>
      </div>
      <div class="mt-2 flex flex-wrap items-center justify-between gap-2 text-slate-400">
        <button type="button" class="inline-flex items-center gap-1 hover:text-brand-300" @click="emit('change-password')">
          <KeyRound class="h-3.5 w-3.5" aria-hidden="true" /> 修改密码
        </button>
        <button type="button" class="inline-flex items-center gap-1 hover:text-brand-300" @click="emit('metrics')">
          <Activity class="h-3.5 w-3.5" aria-hidden="true" /> 指标
        </button>
        <a href="/docs" target="_blank" rel="noopener" class="underline hover:text-brand-300">API</a>
        <button type="button" class="inline-flex items-center gap-1 text-rose-400 hover:text-rose-300" @click="emit('logout')">
          <LogOut class="h-3.5 w-3.5" aria-hidden="true" /> 退出
        </button>
      </div>
    </div>
  </aside>
</template>
