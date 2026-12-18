<script setup lang="ts">
import { computed, ref } from 'vue'
import { Boxes, Globe, Search } from '@lucide/vue'
import { useAppContextStore } from '@/stores/appContext'

withDefaults(
  defineProps<{
    mode?: 'rail' | 'grid' | 'select'
    modelValue?: number | ''
    emptyText?: string
    showSubtitle?: boolean
    selectTestId?: string
    placeholder?: string
  }>(),
  {
    mode: 'rail',
    modelValue: '',
    emptyText: '暂无已授权应用',
    showSubtitle: false,
    selectTestId: 'app-picker-select',
    placeholder: '请选择已授权应用',
  },
)

const emit = defineEmits<{
  (event: 'update:modelValue', value: number | ''): void
  (event: 'select', appId: number | null): void
}>()

const appContext = useAppContextStore()
const keyword = ref('')

const filteredApps = computed(() => {
  const kw = keyword.value.trim().toLowerCase()
  if (!kw) return appContext.authorizedApps
  return appContext.authorizedApps.filter(
    (app) =>
      app.name.toLowerCase().includes(kw) ||
      app.code.toLowerCase().includes(kw) ||
      (app.department || '').toLowerCase().includes(kw),
  )
})

function tierLabel(tier: string): string {
  const norm = (tier || '').toLowerCase()
  if (norm === 'tier1' || norm === 't1') return 'T1 核心'
  if (norm === 'tier2' || norm === 't2') return 'T2 重要'
  if (norm === 'tier3' || norm === 't3') return 'T3 一般'
  return tier || 'T2'
}

function handleSelectApp(id: number | null): void {
  appContext.selectApp(id)
  emit('select', id)
}

function handleSelectChange(event: Event): void {
  const raw = (event.target as HTMLSelectElement).value
  const parsed = raw ? Number(raw) : ''
  emit('update:modelValue', parsed)
}
</script>

<template>
  <!-- Mode: Left App Rail -->
  <div v-if="mode === 'rail'" class="flex min-h-0 flex-1 flex-col">
    <div class="border-b border-line p-2.5">
      <div class="relative">
        <Search class="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-ink-subtle" />
        <input
          v-model="keyword"
          type="search"
          data-testid="app-rail-search"
          placeholder="筛选应用名称 / 编码..."
          class="cyber-input w-full py-1.5 pl-8 pr-2.5 text-xs"
        />
      </div>
    </div>

    <div class="flex-1 overflow-y-auto p-2">
      <button
        type="button"
        data-testid="app-rail-global"
        class="mb-2 flex w-full items-center gap-2 rounded-control border px-2.5 py-2 text-left text-xs font-medium transition-colors"
        :class="
          appContext.selectedAppId === null
            ? 'border-brand-600/30 bg-brand-600/10 text-ink-brand'
            : 'border-transparent text-ink hover:bg-surface-hover'
        "
        @click="handleSelectApp(null)"
      >
        <Globe class="h-4 w-4 shrink-0" />
        <span class="truncate">全局视角</span>
        <span class="tabular-mono ml-auto text-[10px] text-ink-subtle">
          {{ appContext.authorizedApps.length }}
        </span>
      </button>

      <div class="mb-1.5 flex items-center justify-between px-2 pt-1 text-[11px] font-medium text-ink-subtle">
        <span>我的授权应用</span>
        <span class="tabular-mono">{{ filteredApps.length }}</span>
      </div>

      <div
        v-if="appContext.loadingApps && appContext.authorizedApps.length === 0"
        class="px-2 py-4 text-center text-xs text-ink-subtle"
      >
        正在加载应用列表...
      </div>

      <div
        v-else-if="filteredApps.length === 0"
        class="rounded-control border border-dashed border-line px-3 py-5 text-center text-[11px] text-ink-subtle"
      >
        暂无匹配的已授权应用
      </div>

      <ul v-else class="space-y-1">
        <li v-for="app in filteredApps" :key="app.id">
          <button
            type="button"
            :data-testid="`app-rail-item-${app.id}`"
            class="flex w-full flex-col gap-1 rounded-control border px-2.5 py-2 text-left transition-colors"
            :class="
              appContext.selectedAppId === app.id
                ? 'border-brand-600/30 bg-brand-600/10 text-ink-strong'
                : 'border-transparent text-ink hover:bg-surface-hover'
            "
            @click="handleSelectApp(app.id)"
          >
            <div class="flex items-center justify-between gap-1.5">
              <span class="truncate text-xs font-medium">{{ app.name }}</span>
              <span class="shrink-0 rounded bg-surface px-1 py-0.5 font-mono text-[10px] text-ink-muted">
                {{ tierLabel(app.tier) }}
              </span>
            </div>
            <div class="flex items-center justify-between gap-1">
              <span class="tabular-mono truncate text-[11px] text-ink-subtle">{{ app.code }}</span>
              <div v-if="app.my_roles && app.my_roles.length > 0" class="flex shrink-0 gap-1">
                <span
                  v-for="role in app.my_roles"
                  :key="role"
                  class="rounded bg-brand-600/10 px-1 py-0.5 font-mono text-[10px] uppercase text-ink-brand"
                >
                  {{ role }}
                </span>
              </div>
            </div>
          </button>
        </li>
      </ul>
    </div>
  </div>

  <!-- Mode: Global View Authorized Apps Grid -->
  <div v-else-if="mode === 'grid'">
    <div v-if="appContext.authorizedApps.length === 0" class="surface-card p-10 text-center text-xs text-ink-muted">
      {{ emptyText }}
    </div>
    <div v-else class="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
      <button
        v-for="app in appContext.authorizedApps"
        :key="app.id"
        type="button"
        class="surface-card flex flex-col gap-2 p-4 text-left hover:border-brand-600/50 hover:bg-surface-hover"
        @click="handleSelectApp(app.id)"
      >
        <div class="flex items-center justify-between gap-2">
          <span class="flex items-center gap-1.5 text-sm font-semibold text-ink-strong">
            <Boxes class="h-4 w-4 text-ink-brand" />
            {{ app.name }}
          </span>
          <span class="tabular-mono text-[11px] text-ink-subtle">{{ app.code }}</span>
        </div>
        <slot name="card-meta" :app="app">
          <div class="text-xs text-ink-muted">{{ app.department || '未设置部门' }}</div>
        </slot>
      </button>
    </div>
  </div>

  <!-- Mode: Inline Select Dropdown -->
  <select
    v-else
    :value="modelValue"
    :data-testid="selectTestId"
    class="cyber-input w-full px-3 py-1.5 text-xs"
    @change="handleSelectChange"
  >
    <option value="">{{ placeholder }}</option>
    <option v-for="app in appContext.authorizedApps" :key="app.id" :value="app.id">
      {{ app.name }} ({{ app.code }})
    </option>
  </select>
</template>
