<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ChevronDown, ExternalLink, Grid, Inbox, LogOut, Search, ShieldCheck } from '@lucide/vue'
import GlobalCommandPalette from '@/components/GlobalCommandPalette.vue'
import MyInboxDrawer from '@/components/MyInboxDrawer.vue'
import {
  buildSubsystemUrlWithContext,
  getSubsystemList,
  getSubsystemUrl,
  resolveSubsystemKey,
  type SubsystemKey,
} from '@/config/subsystems'
import { useInboxUnread } from '@/composables/useInboxUnread'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'

export interface BankTabItem {
  id: string
  label: string
  badge?: string | number
  alert?: boolean
}

export interface BankSidebarItem {
  id: string
  title: string
  code?: string
  meta?: string
  status?: string
}

const props = defineProps<{
  systemName: string
  systemCode: string
  brandMark: string
  tabs: BankTabItem[]
  activeTab: string
  sidebarTitle: string
  sidebarItems: BankSidebarItem[]
  activeSidebarId?: string
  currentSubsystem?: SubsystemKey
}>()

const emit = defineEmits<{
  (e: 'update:activeTab', id: string): void
  (e: 'selectSidebar', id: string): void
}>()

const router = useRouter()
const auth = useAuthStore()
const appContext = useAppContextStore()
const userMenuOpen = ref(false)
const switcherOpen = ref(false)
const inboxOpen = ref(false)
const {
  unreadCount: inboxUnread,
  p1UnclaimedCount: inboxP1Unclaimed,
  setUnreadCount: setInboxUnread,
  setP1UnclaimedCount: setInboxP1Unclaimed,
} = useInboxUnread()
const paletteOpen = ref(false)
const switcherWrap = ref<HTMLElement | null>(null)
const userWrap = ref<HTMLElement | null>(null)

const activeSubsystem = computed(() => resolveSubsystemKey(props.systemCode, props.currentSubsystem))
const subsystems = computed(() =>
  getSubsystemList().map((item) => ({
    ...item,
    contextUrl: buildSubsystemUrlWithContext(item.key, {
      app: appContext.selectedApp?.code,
      env: appContext.selectedEnv,
    }),
  })),
)

function onDocumentClick(event: MouseEvent) {
  const target = event.target as Node
  if (switcherWrap.value && !switcherWrap.value.contains(target)) switcherOpen.value = false
  if (userWrap.value && !userWrap.value.contains(target)) userMenuOpen.value = false
}
onMounted(() => {
  appContext.restoreContextFromQuery(router?.currentRoute?.value?.query as Record<string, unknown> | undefined)
  document.addEventListener('click', onDocumentClick)
})
onBeforeUnmount(() => document.removeEventListener('click', onDocumentClick))

const displayName = computed(() => auth.user?.full_name || auth.user?.username || '行员')
const userInitial = computed(() => displayName.value.slice(0, 1).toUpperCase())
const roleLabel = computed(() => {
  const r = auth.user?.role || 'viewer'
  if (r === 'admin') return '安全/平台管理员'
  if (r === 'operator') return '运维/质量岗'
  return '只读观察员'
})

async function handleLogout() {
  userMenuOpen.value = false
  await auth.logout()
  if (auth.aamEnabled || activeSubsystem.value === 'aam') {
    const aamBase = getSubsystemUrl('aam')
    const redirectUri = encodeURIComponent(`${window.location.origin}/`)
    window.location.assign(`${aamBase}/oauth/logout?post_logout_redirect_uri=${redirectUri}`)
    return
  }
  await router.push('/login')
}

function goAamSsoLogin() {
  const next = encodeURIComponent(`${window.location.pathname}${window.location.search}`)
  window.location.assign(`/api/v1/auth/aam/login?next=${next}`)
}
</script>

<template>
  <div class="bank-subsystem-shell">
    <!-- 左上角交界处：固定展示子系统名称与编号（银行红背景 + 黑色加粗字体） -->
    <div class="bank-corner-brand">
      <span class="bank-brand-mark" aria-hidden="true">{{ brandMark }}</span>
      <div class="bank-brand-copy">
        <span class="bank-brand-name">{{ systemName }}</span>
        <span class="bank-brand-sub">{{ systemCode }} · 行内受控域</span>
      </div>
    </div>

    <!-- 顶部导航栏：银行红 #DC4446 + 黑色加粗标签 + 右侧行员头像与账号菜单 -->
    <header class="bank-topbar">
      <nav class="bank-topnav" aria-label="子系统功能页签">
        <button
          v-for="tab in tabs"
          :key="tab.id"
          type="button"
          class="bank-topnav-tab"
          :class="{ 'is-active': activeTab === tab.id }"
          :aria-current="activeTab === tab.id ? 'page' : undefined"
          @click="emit('update:activeTab', tab.id)"
        >
          <span>{{ tab.label }}</span>
          <span
            v-if="tab.badge !== undefined && tab.badge !== ''"
            class="bank-tab-badge"
            :class="{ 'is-alert': tab.alert }"
          >
            {{ tab.badge }}
          </span>
        </button>
      </nav>

      <div class="bank-top-actions">
        <button
          type="button"
          class="bank-switcher-btn"
          aria-label="打开全局搜索 Ctrl+K"
          data-testid="global-search-btn"
          @click="paletteOpen = true"
        >
          <Search :size="14" />
          <span class="bank-btn-label-desktop">搜索</span>
          <kbd class="bank-kbd-hint">Ctrl+K</kbd>
        </button>

        <button
          type="button"
          class="bank-switcher-btn"
          :class="{ 'is-p1-alert': inboxP1Unclaimed > 0 }"
          aria-label="打开统一待办中心"
          data-testid="my-inbox-btn"
          @click="inboxOpen = true"
        >
          <Inbox :size="14" />
          <span class="bank-btn-label-desktop">待办</span>
          <span
            v-if="inboxP1Unclaimed > 0"
            class="bank-tab-badge is-alert"
            data-testid="my-inbox-p1-alert"
            :title="`有 ${inboxP1Unclaimed} 个 P1 故障待认领`"
          >
            P1×{{ inboxP1Unclaimed }}
          </span>
          <span v-if="inboxUnread > 0" class="bank-tab-badge is-alert" data-testid="my-inbox-badge">{{
            inboxUnread > 99 ? '99+' : inboxUnread
          }}</span>
        </button>

        <div ref="switcherWrap" class="bank-switcher-wrap">
          <button
            type="button"
            class="bank-switcher-btn"
            :aria-expanded="switcherOpen"
            data-testid="subsystem-switcher-btn"
            @click="switcherOpen = !switcherOpen"
          >
            <Grid :size="14" />
            <span>子系统切换</span>
            <ChevronDown :size="13" />
          </button>
          <div v-if="switcherOpen" class="bank-switcher-popover" data-testid="subsystem-switcher-menu">
            <a
              v-for="sub in subsystems"
              :key="sub.key"
              :href="sub.contextUrl"
              class="bank-switcher-link"
              :class="{ 'is-current': activeSubsystem === sub.key }"
              :aria-current="activeSubsystem === sub.key ? 'true' : undefined"
              @click="switcherOpen = false"
            >
              <span class="bank-switcher-main">
                <strong>{{ sub.name }}</strong>
                <small>{{ sub.code }}</small>
              </span>
              <span v-if="activeSubsystem === sub.key" class="bank-switcher-badge">当前</span>
              <ExternalLink v-else :size="13" />
            </a>
          </div>
        </div>

        <span class="bank-aam-pill">
          <ShieldCheck :size="14" />
          <span>AAM OIDC/PKCE</span>
        </span>

        <div ref="userWrap" class="bank-user-wrap">
          <button
            type="button"
            class="bank-user-btn"
            :aria-expanded="userMenuOpen"
            @click="userMenuOpen = !userMenuOpen"
          >
            <span class="bank-avatar">{{ userInitial }}</span>
            <span class="bank-user-meta">
              <strong>{{ displayName }}</strong>
              <span>{{ roleLabel }}</span>
            </span>
            <ChevronDown :size="14" />
          </button>

          <div v-if="userMenuOpen" class="bank-user-popover">
            <div class="bank-user-card">
              <strong>{{ displayName }}</strong>
              <span>账号：{{ auth.user?.username || 'guest' }}</span>
              <span>角色：{{ auth.user?.role || 'viewer' }}</span>
            </div>
            <button
              v-if="auth.aamEnabled && activeSubsystem !== 'aam'"
              type="button"
              class="bank-menu-item"
              data-testid="bank-aam-login"
              @click="goAamSsoLogin"
            >
              AAM 单点登录刷新
            </button>
            <button type="button" class="bank-menu-item is-danger" @click="handleLogout">
              <LogOut :size="14" />
              <span>退出登录</span>
            </button>
          </div>
        </div>
      </div>
    </header>

    <!-- 左侧边栏：银行红 #DC4446 + 黑色紧凑字体 (font-weight: 500) -->
    <aside class="bank-sidebar" aria-label="子系统对象列表">
      <div class="bank-sidebar-head">
        <span>{{ sidebarTitle }}</span>
        <span class="bank-sidebar-count">{{ sidebarItems.length }}</span>
      </div>
      <slot name="sidebar-tools" />
      <ul class="bank-sidebar-list">
        <li v-for="item in sidebarItems" :key="item.id">
          <button
            type="button"
            class="bank-sidebar-item"
            :class="{ 'is-active': activeSidebarId === item.id }"
            @click="emit('selectSidebar', item.id)"
          >
            <div class="bank-sidebar-item-top">
              <span class="bank-sidebar-item-title">{{ item.title }}</span>
              <span v-if="item.code" class="bank-sidebar-item-code">{{ item.code }}</span>
            </div>
            <div v-if="item.meta || item.status" class="bank-sidebar-item-sub">
              <span>{{ item.meta }}</span>
              <span v-if="item.status">{{ item.status }}</span>
            </div>
          </button>
        </li>
      </ul>
      <div class="bank-sidebar-foot">
        <span>制度基线 v2026.12</span>
        <span>离线内网安全模式</span>
      </div>
    </aside>

    <!-- 中间主工作区：纯白背景 #FFFFFF 参数配置表单与高密度数据表格 -->
    <main class="bank-workspace">
      <slot />
    </main>

    <MyInboxDrawer
      :open="inboxOpen"
      @close="inboxOpen = false"
      @unread-change="setInboxUnread"
      @p1-unclaimed-change="setInboxP1Unclaimed"
    />
    <GlobalCommandPalette v-model:open="paletteOpen" />
  </div>
</template>

<style scoped>
.bank-subsystem-shell {
  display: grid;
  grid-template-columns: 248px minmax(0, 1fr);
  grid-template-rows: 58px minmax(0, 1fr);
  grid-template-areas:
    'corner topbar'
    'sidebar main';
  min-height: 100vh;
  min-height: 100dvh;
  padding-top: env(safe-area-inset-top);
  padding-bottom: env(safe-area-inset-bottom);
  background: #ffffff;
  color: #111111;
  font-family: 'Segoe UI Variable', 'Segoe UI', 'PingFang SC', 'Microsoft YaHei', sans-serif;
}

.bank-corner-brand {
  grid-area: corner;
  background: #dc4446;
  color: #111111;
  border-right: 1px solid #111111;
  border-bottom: 1px solid #111111;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 0 14px;
}

.bank-brand-mark {
  width: 30px;
  height: 30px;
  border-radius: 4px;
  background: #111111;
  color: #ffffff;
  font-weight: 800;
  font-size: 15px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: none;
}

.bank-brand-copy {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.bank-brand-name {
  font-size: 14px;
  font-weight: 800;
  color: #111111;
  line-height: 1.2;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.bank-brand-sub {
  font-size: 11px;
  font-weight: 600;
  color: #1f1f1f;
  line-height: 1.2;
}

.bank-topbar {
  grid-area: topbar;
  min-width: 0;
  background: #dc4446;
  color: #111111;
  border-bottom: 1px solid #111111;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 18px;
  gap: 12px;
}

.bank-topnav {
  display: flex;
  align-items: center;
  gap: 4px;
  min-width: 0;
  flex: 1 1 auto;
  overflow-x: auto;
}

.bank-topnav-tab {
  background: transparent;
  border: 1px solid transparent;
  border-radius: 4px;
  color: #111111;
  font-size: 14px;
  font-weight: 700;
  padding: 7px 12px;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  white-space: nowrap;
  cursor: pointer;
}

.bank-topnav-tab:hover {
  background: rgba(17, 17, 17, 0.08);
}

.bank-topnav-tab.is-active {
  background: #ffffff;
  color: #111111;
  border-color: #111111;
}

.bank-tab-badge {
  background: #111111;
  color: #ffffff;
  font-size: 11px;
  font-weight: 700;
  padding: 1px 6px;
  border-radius: 999px;
}

.bank-tab-badge.is-alert {
  background: #7f1d1d;
}

.bank-top-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: none;
  flex-wrap: wrap;
}

.bank-kbd-hint {
  font-size: 10px;
  padding: 0 4px;
  border: 1px solid #9ca3af;
  border-radius: 3px;
  background: #f3f4f6;
  color: #374151;
}

.bank-switcher-wrap {
  position: relative;
}

.bank-switcher-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  background: #ffffff;
  color: #111111;
  border: 1px solid #111111;
  border-radius: 4px;
  padding: 5px 10px;
  font-size: 12px;
  font-weight: 700;
  cursor: pointer;
}

.bank-switcher-btn:hover {
  background: #f9fafb;
}

.bank-switcher-popover {
  position: absolute;
  right: 0;
  top: calc(100% + 6px);
  width: 268px;
  background: #ffffff;
  border: 1px solid #111111;
  border-radius: 6px;
  box-shadow: 0 12px 28px rgba(0, 0, 0, 0.16);
  padding: 6px;
  z-index: 45;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.bank-switcher-link {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px;
  border-radius: 4px;
  text-decoration: none;
  color: #111111;
  border: 1px solid transparent;
}

.bank-switcher-link:hover {
  background: #fef2f2;
  border-color: #fca5a5;
}

.bank-switcher-link.is-current {
  background: #fef2f2;
  border-color: #dc4446;
}

.bank-switcher-main {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.bank-switcher-main strong {
  font-size: 12px;
  font-weight: 700;
  color: #111111;
}

.bank-switcher-main small {
  font-size: 10px;
  color: #4b5563;
}

.bank-switcher-badge {
  background: #dc4446;
  color: #ffffff;
  font-size: 10px;
  font-weight: 700;
  padding: 2px 6px;
  border-radius: 999px;
}

.bank-aam-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  background: rgba(255, 255, 255, 0.88);
  color: #111111;
  border: 1px solid #111111;
  border-radius: 4px;
  padding: 3px 8px;
  font-size: 12px;
  font-weight: 700;
}

.bank-user-wrap {
  position: relative;
}

.bank-user-btn {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  background: rgba(255, 255, 255, 0.92);
  color: #111111;
  border: 1px solid #111111;
  border-radius: 4px;
  padding: 4px 10px;
  cursor: pointer;
}

.bank-avatar {
  width: 26px;
  height: 26px;
  border-radius: 50%;
  background: #111111;
  color: #ffffff;
  font-size: 12px;
  font-weight: 700;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.bank-user-meta {
  display: flex;
  flex-direction: column;
  text-align: left;
  line-height: 1.15;
}

.bank-user-meta strong {
  font-size: 12px;
  font-weight: 700;
}

.bank-user-meta span {
  font-size: 11px;
  color: #374151;
}

.bank-user-popover {
  position: absolute;
  right: 0;
  top: calc(100% + 6px);
  width: 220px;
  background: #ffffff;
  border: 1px solid #111111;
  border-radius: 6px;
  box-shadow: 0 12px 28px rgba(0, 0, 0, 0.16);
  padding: 8px;
  z-index: 40;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.bank-user-card {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 6px 8px;
  border-bottom: 1px solid #e5e7eb;
  font-size: 12px;
  color: #374151;
}

.bank-user-card strong {
  color: #111111;
  font-size: 13px;
}

.bank-menu-item {
  background: transparent;
  border: none;
  text-align: left;
  padding: 7px 8px;
  font-size: 13px;
  color: #111111;
  border-radius: 4px;
  cursor: pointer;
  display: flex;
  align-items: center;
  gap: 6px;
}

.bank-menu-item:hover {
  background: #f3f4f6;
}

.bank-menu-item.is-danger {
  color: #b91c1c;
}

.bank-sidebar {
  grid-area: sidebar;
  background: #dc4446;
  color: #111111;
  border-right: 1px solid #111111;
  display: flex;
  flex-direction: column;
  padding: 12px 10px;
  gap: 10px;
}

.bank-sidebar-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 12px;
  font-weight: 700;
  color: #111111;
  padding: 0 6px;
  text-transform: uppercase;
}

.bank-sidebar-count {
  background: #111111;
  color: #ffffff;
  border-radius: 999px;
  padding: 1px 7px;
  font-size: 11px;
}

.bank-sidebar-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
  flex: 1;
  overflow-y: auto;
}

.bank-sidebar-item {
  width: 100%;
  text-align: left;
  background: rgba(255, 255, 255, 0.16);
  border: 1px solid rgba(17, 17, 17, 0.22);
  border-radius: 4px;
  padding: 8px 10px;
  color: #111111;
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
}

.bank-sidebar-item:hover {
  background: rgba(255, 255, 255, 0.35);
}

.bank-sidebar-item.is-active {
  background: #ffffff;
  border-color: #111111;
  font-weight: 700;
}

.bank-sidebar-item-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.bank-sidebar-item-code {
  font-family: 'Cascadia Code', Consolas, monospace;
  font-size: 11px;
  color: #1f2937;
}

.bank-sidebar-item-sub {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 11px;
  color: #1f2937;
  margin-top: 2px;
}

.bank-sidebar-foot {
  border-top: 1px solid rgba(17, 17, 17, 0.25);
  padding-top: 8px;
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 11px;
  font-weight: 500;
  color: #111111;
}

.bank-workspace {
  grid-area: main;
  min-width: 0;
  background: #ffffff;
  color: #111111;
  padding: 20px 24px;
  overflow-y: auto;
  overflow-x: auto;
}

@media (max-width: 960px) {
  .bank-subsystem-shell {
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: auto auto auto minmax(0, 1fr);
    grid-template-areas:
      'corner'
      'topbar'
      'sidebar'
      'main';
    max-width: 100%;
    overflow-x: hidden;
  }
  .bank-corner-brand {
    border-right: 0;
    padding: 8px 12px;
  }
  .bank-topbar {
    flex-wrap: wrap;
    padding: 6px 12px;
    gap: 8px;
  }
  .bank-sidebar {
    border-right: 0;
    border-bottom: 1px solid #111111;
    min-width: 0;
  }
  .bank-workspace {
    padding: 14px 12px;
    overflow-x: hidden;
  }
  .bank-top-actions {
    max-width: 100%;
    gap: 6px;
  }
  .bank-aam-pill,
  .bank-kbd-hint {
    display: none;
  }
}
</style>
