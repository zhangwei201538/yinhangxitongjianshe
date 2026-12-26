<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { ExternalLink, RefreshCw, X } from '@lucide/vue'
import {
  fetchUnifiedInbox,
  loadLocalInboxReadIds,
  markInboxItemRead,
  type DataSourceStatus,
  type InboxCategory,
  type InboxItem,
} from '@/api/itsm'
import MobileActionBar, { type MobileActionItem } from '@/components/MobileActionBar.vue'
import { buildSubsystemUrlWithContext } from '@/config/subsystems'
import { useAuthStore } from '@/stores/auth'

const props = defineProps<{
  open: boolean
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'unread-change', count: number): void
  (e: 'p1-unclaimed-change', count: number): void
}>()

type FilterTab = 'all' | InboxCategory

const auth = useAuthStore()
const loading = ref(false)
const activeTab = ref<FilterTab>('all')
const items = ref<InboxItem[]>([])
const source = ref<DataSourceStatus>('live')
const statusMessage = ref('')
const selectedId = ref<string>('')
const readIds = ref<Set<string>>(new Set())

const currentUsername = computed(() => auth.user?.username || 'anonymous')

const tabOptions: Array<{ id: FilterTab; label: string }> = [
  { id: 'all', label: '全部' },
  { id: 'approval', label: '待我审批' },
  { id: 'dual_control', label: '待我复核' },
  { id: 'incident', label: '待我认领' },
]

const categoryLabel: Record<InboxCategory, string> = {
  approval: '待审批',
  dual_control: '待复核',
  incident: '待认领',
}

const unreadCount = computed(() => items.value.filter((i) => !i.read).length)
const p1UnclaimedCount = computed(
  () => items.value.filter((i) => !i.read && i.category === 'incident' && i.priority === 'P1').length,
)
const filteredItems = computed(() =>
  activeTab.value === 'all' ? items.value : items.value.filter((i) => i.category === activeTab.value),
)
const activeItem = computed(() => filteredItems.value.find((i) => i.id === selectedId.value) ?? filteredItems.value[0])

const mobileActions = computed<MobileActionItem[]>(() => {
  const item = activeItem.value
  if (!item) return [{ id: 'refresh', label: '刷新待办' }]
  return [
    { id: 'refresh', label: '刷新' },
    { id: 'mark-read', label: item.read ? '已读' : '标为已读', disabled: Boolean(item.read) },
    {
      id: 'handle',
      label: item.category === 'incident' ? '立即认领' : '前往处理',
      tone: 'primary',
    },
  ]
})

function countByTab(id: FilterTab): number {
  if (id === 'all') return items.value.length
  return items.value.filter((i) => i.category === id).length
}

function buildItemHref(item: InboxItem): string {
  return buildSubsystemUrlWithContext(item.subsystem, {
    app: item.app_code,
    env: item.env,
    path: item.target_path,
  })
}

function emitCounts(): void {
  emit('unread-change', unreadCount.value)
  emit('p1-unclaimed-change', p1UnclaimedCount.value)
}

async function loadInbox(): Promise<void> {
  loading.value = true
  try {
    readIds.value = loadLocalInboxReadIds(currentUsername.value)
    const res = await fetchUnifiedInbox(currentUsername.value)
    items.value = res.items.map((item) => ({ ...item, read: Boolean(item.read || readIds.value.has(item.id)) }))
    source.value = res.source ?? 'live'
    statusMessage.value = res.message || ''
    if (!selectedId.value && items.value.length > 0) selectedId.value = items.value[0].id
    emitCounts()
  } finally {
    loading.value = false
  }
}

async function markItemRead(item: InboxItem): Promise<void> {
  if (item.read) return
  readIds.value = new Set(readIds.value).add(item.id)
  item.read = true
  emitCounts()
  await markInboxItemRead(item.id, currentUsername.value)
}

async function handleNavigate(item: InboxItem): Promise<void> {
  const href = buildItemHref(item)
  if (!href) return
  await markItemRead(item)
  emit('close')
  window.location.assign(href)
}

function handleMobileAction(id: string): void {
  if (id === 'refresh') {
    void loadInbox()
    return
  }
  const item = activeItem.value
  if (!item) return
  if (id === 'mark-read') void markItemRead(item)
  if (id === 'handle') void handleNavigate(item)
}

function onKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape' && props.open) {
    event.preventDefault()
    emit('close')
  }
}

watch(
  () => props.open,
  (isOpen) => {
    if (isOpen) {
      document.addEventListener('keydown', onKeydown)
      void loadInbox()
    } else {
      document.removeEventListener('keydown', onKeydown)
    }
  },
  { immediate: true },
)

onBeforeUnmount(() => {
  document.removeEventListener('keydown', onKeydown)
})
</script>

<template>
  <div
    v-if="open"
    class="inbox-backdrop"
    role="dialog"
    aria-modal="true"
    aria-labelledby="my-inbox-title"
    data-testid="my-inbox-drawer"
    @click.self="emit('close')"
  >
    <section class="inbox-panel">
      <header class="inbox-head">
        <div>
          <h2 id="my-inbox-title">统一待办中心（My Inbox）</h2>
          <p class="inbox-sub">未读 {{ unreadCount }} 项 · 聚合权限/变更审批、双人复核与待认领告警</p>
        </div>
        <div class="inbox-head-actions">
          <button type="button" class="bank-btn is-sm" :disabled="loading" aria-label="刷新待办" @click="loadInbox">
            <RefreshCw :size="13" />
          </button>
          <button type="button" class="bank-btn is-sm" aria-label="关闭待办抽屉" @click="emit('close')">
            <X :size="14" />
          </button>
        </div>
      </header>

      <div
        v-if="source === 'unavailable'"
        class="inbox-fallback-banner"
        role="status"
        data-testid="inbox-fallback-banner"
      >
        {{ statusMessage || '未接入：/api/v1/itsm/inbox 不可用。' }}
      </div>

      <div class="inbox-tabs" role="tablist" aria-label="待办分类">
        <button
          v-for="tab in tabOptions"
          :key="tab.id"
          type="button"
          role="tab"
          class="inbox-tab"
          :class="{ 'is-active': activeTab === tab.id }"
          :aria-selected="activeTab === tab.id"
          :data-testid="`inbox-tab-${tab.id}`"
          @click="activeTab = tab.id"
        >
          <span>{{ tab.label }}</span>
          <span class="inbox-tab-badge">{{ countByTab(tab.id) }}</span>
        </button>
      </div>

      <div class="inbox-body">
        <div v-if="loading" class="inbox-empty">正在加载跨子系统待办…</div>
        <div v-else-if="filteredItems.length === 0" class="inbox-empty">当前分类暂无待办事项。</div>
        <ul v-else class="inbox-list">
          <li
            v-for="item in filteredItems"
            :key="item.id"
            class="inbox-item"
            :class="{ 'is-unread': !item.read, 'is-selected': activeItem?.id === item.id }"
            @click="selectedId = item.id"
          >
            <div class="inbox-item-top">
              <span class="bank-badge" :class="item.priority === 'P1' ? 'is-bad' : 'is-warn'">
                {{ item.priority }}
              </span>
              <span class="bank-badge is-info">{{ categoryLabel[item.category] }}</span>
              <span v-if="item.app_code" class="bank-mono inbox-app">{{ item.app_code }}</span>
            </div>
            <div class="inbox-item-title">{{ item.title }}</div>
            <div class="inbox-item-sub">{{ item.subtitle }}</div>
            <div class="inbox-item-foot">
              <span class="bank-mono">{{ item.created_at }}</span>
              <div class="inbox-item-actions">
                <button
                  v-if="!item.read"
                  type="button"
                  class="inbox-mark-read-btn"
                  :data-testid="`inbox-read-${item.id}`"
                  @click.stop="markItemRead(item)"
                >
                  标为已读
                </button>
                <a
                  :href="buildItemHref(item)"
                  class="inbox-jump-link"
                  :data-testid="`inbox-jump-${item.id}`"
                  @click.prevent="handleNavigate(item)"
                >
                  <span>{{ item.category === 'incident' ? '立即认领' : '前往处理' }}</span>
                  <ExternalLink :size="12" />
                </a>
              </div>
            </div>
          </li>
        </ul>
      </div>

      <MobileActionBar
        aria-label="待办快捷操作栏"
        :summary="activeItem ? activeItem.title : '暂无选中待办'"
        :actions="mobileActions"
        @action="handleMobileAction"
      />
    </section>
  </div>
</template>

<style scoped>
.inbox-backdrop {
  position: fixed;
  inset: 0;
  z-index: 180;
  background: rgb(17 18 20 / 45%);
  display: flex;
  justify-content: flex-end;
}

.inbox-panel {
  width: min(460px, 100vw);
  height: 100%;
  background: #ffffff;
  color: #111111;
  border-left: 2px solid #111111;
  display: flex;
  flex-direction: column;
  box-shadow: -12px 0 28px rgb(0 0 0 / 16%);
}

.inbox-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
  padding: 14px 16px;
  background: #dc4446;
  border-bottom: 1px solid #111111;
}

.inbox-head h2 {
  margin: 0;
  font-size: 16px;
  font-weight: 800;
  color: #111111;
}

.inbox-sub {
  margin: 2px 0 0;
  font-size: 11px;
  color: #1f1f1f;
}

.inbox-head-actions {
  display: flex;
  gap: 6px;
  flex: none;
}

.inbox-fallback-banner {
  padding: 8px 14px;
  background: #fffbeb;
  border-bottom: 1px solid #f59e0b;
  color: #92400e;
  font-size: 12px;
}

.inbox-tabs {
  display: flex;
  gap: 4px;
  padding: 8px 12px;
  border-bottom: 1px solid #d1d5db;
  background: #f9fafb;
  overflow-x: auto;
}

.inbox-tab {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 5px 10px;
  border: 1px solid #d1d5db;
  border-radius: 4px;
  background: #ffffff;
  color: #374151;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  white-space: nowrap;
}

.inbox-tab.is-active {
  background: #111111;
  border-color: #111111;
  color: #ffffff;
}

.inbox-tab-badge {
  font-size: 10px;
  padding: 0 5px;
  border-radius: 999px;
  background: #e5e7eb;
  color: #111111;
}

.inbox-tab.is-active .inbox-tab-badge {
  background: #dc4446;
  color: #ffffff;
}

.inbox-body {
  flex: 1;
  overflow-y: auto;
  padding: 12px;
}

.inbox-empty {
  padding: 40px 16px;
  text-align: center;
  color: #6b7280;
  font-size: 13px;
}

.inbox-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.inbox-item {
  border: 1px solid #d1d5db;
  border-left: 3px solid #9ca3af;
  border-radius: 4px;
  padding: 10px 12px;
  background: #ffffff;
  cursor: pointer;
}

.inbox-item.is-unread {
  border-left-color: #dc4446;
  background: #fef2f2;
}

.inbox-item.is-selected {
  border-color: #111111;
}

.inbox-item-top {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  margin-bottom: 4px;
}

.inbox-app {
  font-size: 11px;
  color: #4b5563;
}

.inbox-item-title {
  font-size: 13px;
  font-weight: 700;
  color: #111111;
}

.inbox-item-sub {
  margin-top: 3px;
  font-size: 12px;
  color: #4b5563;
}

.inbox-item-foot {
  margin-top: 8px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 11px;
  color: #6b7280;
}

.inbox-item-actions {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.inbox-mark-read-btn {
  border: 1px solid #d1d5db;
  background: #ffffff;
  color: #374151;
  border-radius: 3px;
  padding: 2px 6px;
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
}

.inbox-mark-read-btn:hover {
  border-color: #111111;
  color: #111111;
}

.inbox-jump-link {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: #8e1b1d;
  font-weight: 700;
  text-decoration: none;
}

.inbox-jump-link:hover {
  text-decoration: underline;
}

@media (max-width: 767px) {
  .inbox-body {
    padding-bottom: 92px;
  }
}
</style>
