<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Search, X } from '@lucide/vue'
import { buildSubsystemUrlWithContext, getSubsystemList, type SubsystemKey } from '@/config/subsystems'
import { useAppContextStore } from '@/stores/appContext'

export type CommandItemKind = 'subsystem' | 'app' | 'host' | 'cr' | 'alert' | 'wiki'

export interface CommandPaletteItem {
  id: string
  kind: CommandItemKind
  title: string
  subtitle: string
  keywords: string
  subsystem: SubsystemKey
  appCode?: string
  env?: string
  path?: string
  badge?: string
}

const props = defineProps<{
  open: boolean
  extraItems?: CommandPaletteItem[]
}>()

const emit = defineEmits<{
  (e: 'update:open', value: boolean): void
  (e: 'select', item: CommandPaletteItem): void
}>()

const appContext = useAppContextStore()
const query = ref('')
const activeIndex = ref(0)
const inputRef = ref<HTMLInputElement | null>(null)
let previouslyFocused: HTMLElement | null = null

const kindLabels: Record<CommandItemKind, string> = {
  subsystem: '子系统',
  app: '应用',
  host: '主机 IP',
  cr: '变更单 CR',
  alert: '告警',
  wiki: 'Wiki',
}

const catalogItems = computed<CommandPaletteItem[]>(() => {
  const subs: CommandPaletteItem[] = getSubsystemList().map((s) => ({
    id: `sub-${s.key}`,
    kind: 'subsystem',
    title: s.name,
    subtitle: `${s.code} · 跨子系统跳转`,
    keywords: `${s.name} ${s.shortName} ${s.code} ${s.key}`,
    subsystem: s.key,
    appCode: appContext.selectedApp?.code,
    env: appContext.selectedEnv,
    badge: s.code,
  }))

  const apps: CommandPaletteItem[] = appContext.authorizedApps.map((a) => ({
    id: `app-${a.id}`,
    kind: 'app',
    title: `${a.name} (${a.code})`,
    subtitle: `${a.department || '金融科技部'} · ${a.tier}`,
    keywords: `${a.name} ${a.code} ${a.department || ''} ${a.tier}`,
    subsystem: 'dev-release',
    appCode: a.code,
    env: appContext.selectedEnv,
    path: '/?tab=apps',
    badge: a.code,
  }))

  return [...subs, ...apps, ...(props.extraItems || [])]
})

const filteredItems = computed<CommandPaletteItem[]>(() => {
  const q = query.value.trim().toLowerCase()
  if (!q) return catalogItems.value.slice(0, 20)
  return catalogItems.value
    .filter((item) =>
      `${item.title} ${item.subtitle} ${item.keywords} ${kindLabels[item.kind]}`.toLowerCase().includes(q),
    )
    .slice(0, 25)
})

const activeItemId = computed(() => filteredItems.value[activeIndex.value]?.id ?? '')

function close(): void {
  emit('update:open', false)
}

function selectItem(item: CommandPaletteItem): void {
  emit('select', item)
  emit('update:open', false)
  const href = buildSubsystemUrlWithContext(item.subsystem, {
    app: item.appCode ?? appContext.selectedApp?.code,
    env: item.env ?? appContext.selectedEnv,
    path: item.path,
  })
  window.location.assign(href)
}

function handleInputKeydown(event: KeyboardEvent): void {
  if (event.key === 'ArrowDown') {
    event.preventDefault()
    if (filteredItems.value.length > 0) {
      activeIndex.value = (activeIndex.value + 1) % filteredItems.value.length
    }
    return
  }
  if (event.key === 'ArrowUp') {
    event.preventDefault()
    if (filteredItems.value.length > 0) {
      activeIndex.value = (activeIndex.value - 1 + filteredItems.value.length) % filteredItems.value.length
    }
    return
  }
  if (event.key === 'Enter') {
    const target = filteredItems.value[activeIndex.value]
    if (target) {
      event.preventDefault()
      selectItem(target)
    }
    return
  }
  if (event.key === 'Escape') {
    event.preventDefault()
    close()
  }
}

function handleGlobalShortcut(event: KeyboardEvent): void {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
    event.preventDefault()
    emit('update:open', !props.open)
  }
}

watch(filteredItems, () => {
  if (activeIndex.value >= filteredItems.value.length) {
    activeIndex.value = 0
  }
})

watch(
  () => props.open,
  async (isOpen) => {
    if (isOpen) {
      previouslyFocused = document.activeElement instanceof HTMLElement ? document.activeElement : null
      query.value = ''
      activeIndex.value = 0
      await nextTick()
      inputRef.value?.focus()
    } else {
      previouslyFocused?.focus()
      previouslyFocused = null
    }
  },
)

onMounted(() => {
  window.addEventListener('keydown', handleGlobalShortcut)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleGlobalShortcut)
})
</script>

<template>
  <div
    v-if="open"
    class="cmdk-backdrop"
    role="dialog"
    aria-modal="true"
    aria-label="全局快捷搜索"
    data-testid="global-command-palette"
    @click.self="close"
  >
    <div class="cmdk-card">
      <div class="cmdk-input-row">
        <Search :size="16" class="cmdk-icon" aria-hidden="true" />
        <input
          ref="inputRef"
          v-model="query"
          type="text"
          class="cmdk-input"
          role="combobox"
          aria-expanded="true"
          aria-controls="cmdk-listbox"
          :aria-activedescendant="activeItemId ? `cmdk-opt-${activeItemId}` : undefined"
          placeholder="搜索应用名、主机 IP、变更单 CR、告警 ID、Wiki 或子系统…"
          data-testid="cmdk-input"
          @keydown="handleInputKeydown"
        />
        <kbd class="cmdk-kbd">Esc</kbd>
        <button type="button" class="cmdk-close" aria-label="关闭搜索" @click="close">
          <X :size="14" />
        </button>
      </div>

      <ul id="cmdk-listbox" role="listbox" class="cmdk-list" data-testid="cmdk-results">
        <li v-if="filteredItems.length === 0" class="cmdk-empty">未找到匹配结果，请尝试应用编号、IP 或 CR 单号。</li>
        <li
          v-for="(item, idx) in filteredItems"
          :id="`cmdk-opt-${item.id}`"
          :key="item.id"
          role="option"
          :aria-selected="idx === activeIndex"
          class="cmdk-item"
          :class="{ 'is-active': idx === activeIndex }"
          :data-testid="`cmdk-option-${item.id}`"
          @mouseenter="activeIndex = idx"
          @click="selectItem(item)"
        >
          <div class="cmdk-item-main">
            <span class="cmdk-kind">{{ kindLabels[item.kind] }}</span>
            <span class="cmdk-title">{{ item.title }}</span>
          </div>
          <span class="cmdk-sub">{{ item.subtitle }}</span>
        </li>
      </ul>

      <footer class="cmdk-foot">
        <span>↑ / ↓ 选择</span>
        <span>Enter 直达</span>
        <span>Ctrl+K / Cmd+K 开关</span>
      </footer>
    </div>
  </div>
</template>

<style scoped>
.cmdk-backdrop {
  position: fixed;
  inset: 0;
  z-index: 220;
  background: rgb(17 18 20 / 50%);
  display: flex;
  align-items: flex-start;
  justify-content: center;
  padding: min(14vh, 96px) 16px 16px;
}

.cmdk-card {
  width: min(640px, 100%);
  background: #ffffff;
  color: #111111;
  border: 2px solid #111111;
  border-radius: 6px;
  box-shadow: 0 20px 48px rgb(0 0 0 / 28%);
  overflow: hidden;
}

.cmdk-input-row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 14px;
  border-bottom: 1px solid #d1d5db;
}

.cmdk-icon {
  color: #4b5563;
  flex: none;
}

.cmdk-input {
  flex: 1;
  min-width: 0;
  border: 0;
  outline: none;
  font-size: 14px;
  color: #111111;
  background: transparent;
}

.cmdk-kbd {
  font-size: 11px;
  padding: 2px 6px;
  border: 1px solid #d1d5db;
  border-radius: 4px;
  background: #f9fafb;
  color: #4b5563;
}

.cmdk-close {
  border: 0;
  background: transparent;
  color: #4b5563;
  cursor: pointer;
  padding: 4px;
}

.cmdk-list {
  list-style: none;
  margin: 0;
  padding: 6px;
  max-height: 55vh;
  overflow-y: auto;
}

.cmdk-empty {
  padding: 24px 12px;
  text-align: center;
  font-size: 13px;
  color: #6b7280;
}

.cmdk-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 9px 10px;
  border-radius: 4px;
  cursor: pointer;
}

.cmdk-item.is-active {
  background: #fef2f2;
  outline: 1px solid #dc4446;
}

.cmdk-item-main {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.cmdk-kind {
  font-size: 10px;
  font-weight: 700;
  padding: 2px 6px;
  border-radius: 3px;
  background: #111111;
  color: #ffffff;
  flex: none;
}

.cmdk-title {
  font-size: 13px;
  font-weight: 700;
  color: #111111;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.cmdk-sub {
  font-size: 11px;
  color: #6b7280;
  white-space: nowrap;
  flex: none;
}

.cmdk-foot {
  display: flex;
  gap: 14px;
  padding: 8px 14px;
  background: #f9fafb;
  border-top: 1px solid #e5e7eb;
  font-size: 11px;
  color: #6b7280;
}

@media (max-width: 640px) {
  .cmdk-sub {
    display: none;
  }
}
</style>
