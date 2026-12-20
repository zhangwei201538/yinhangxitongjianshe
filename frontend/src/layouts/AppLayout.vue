<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  Activity,
  Bell,
  BookOpen,
  Boxes,
  CheckCheck,
  ChevronDown,
  ClipboardList,
  GitBranch,
  Globe,
  Grid,
  Inbox,
  KeyRound,
  Layers,
  LayoutDashboard,
  Lock,
  LogOut,
  Menu,
  Moon,
  Package,
  Search,
  Server,
  ShieldCheck,
  Sun,
  X,
} from '@lucide/vue'
import ChangePasswordModal from '@/components/ChangePasswordModal.vue'
import GlobalCommandPalette from '@/components/GlobalCommandPalette.vue'
import MyInboxDrawer from '@/components/MyInboxDrawer.vue'
import PermissionRequestModal from '@/components/PermissionRequestModal.vue'
import AppPicker from '@/components/shared/AppPicker.vue'
import EnvSwitch from '@/components/shared/EnvSwitch.vue'
import { buildSubsystemUrlWithContext, getSubsystemList } from '@/config/subsystems'
import { useCapabilities } from '@/composables/useCapabilities'
import { usePolling } from '@/composables/usePolling'
import type { Role } from '@/api/types'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import { useSystemStore } from '@/stores/system'
import { useUiStore } from '@/stores/ui'
import type { Component } from 'vue'
import type { NotificationItem } from '@/api/bankPlatform'

interface TopDomainItem {
  id: string
  label: string
  to: string
  icon: Component
  matchPrefixes: string[]
  minRole?: Role
}

const TOP_DOMAINS: TopDomainItem[] = [
  { id: 'dashboard', label: '总览', to: '/dashboard', icon: LayoutDashboard, matchPrefixes: ['/dashboard'] },
  { id: 'apps', label: '应用中心', to: '/apps', icon: Boxes, matchPrefixes: ['/apps'] },
  {
    id: 'dev-release',
    label: '研发发布',
    to: '/dev-release',
    icon: GitBranch,
    matchPrefixes: ['/dev-release', '/release-audit'],
  },
  { id: 'registries', label: '镜像仓库', to: '/registries', icon: Layers, matchPrefixes: ['/registries'] },
  {
    id: 'monitor-collab',
    label: '监控协同',
    to: '/monitor-collab',
    icon: Activity,
    matchPrefixes: ['/monitor-collab', '/observability', '/alerts'],
  },
  { id: 'infra', label: '基础设施', to: '/cmdb', icon: Server, matchPrefixes: ['/cmdb', '/ssh', '/batch'] },
  { id: 'wiki', label: '业务 Wiki', to: '/wiki', icon: BookOpen, matchPrefixes: ['/wiki'] },
  { id: 'packages', label: '软件制品库', to: '/packages', icon: Package, matchPrefixes: ['/packages'] },
]

const GOVERNANCE_NAV: TopDomainItem = {
  id: 'governance',
  label: '安全与治理',
  to: '/governance',
  icon: ShieldCheck,
  matchPrefixes: ['/governance', '/users', '/audit'],
  minRole: 'operator',
}

const INFRA_SUBTABS: Array<{ id: string; label: string; to: string; minRole: Role }> = [
  { id: 'cmdb', label: '基础设施 · CMDB', to: '/cmdb', minRole: 'viewer' },
  { id: 'batch', label: '批量自动化运维', to: '/batch', minRole: 'viewer' },
  { id: 'ssh', label: 'Web SSH 终端', to: '/ssh', minRole: 'operator' },
]

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const system = useSystemStore()
const ui = useUiStore()
const appContext = useAppContextStore()
useCapabilities()

const mobileRailOpen = ref(false)
const notificationDrawerOpen = ref(false)
const inboxOpen = ref(false)
const inboxUnread = ref(0)
const paletteOpen = ref(false)
const switcherOpen = ref(false)
const switcherRef = ref<HTMLElement | null>(null)
const avatarMenuOpen = ref(false)
const changePwOpen = ref(false)
const permModalOpen = ref(false)
const permModalTab = ref<'apply' | 'mine'>('apply')
const avatarMenuRef = ref<HTMLElement | null>(null)

const subsystems = computed(() =>
  getSubsystemList().map((item) => ({
    ...item,
    contextUrl: buildSubsystemUrlWithContext(item.key, {
      app: appContext.selectedApp?.code,
      env: appContext.selectedEnv,
    }),
  })),
)

const canSeeGovernance = computed(() =>
  GOVERNANCE_NAV.minRole ? auth.can(GOVERNANCE_NAV.minRole) : auth.isAdmin || auth.isOperator,
)

const visibleInfraSubtabs = computed(() => INFRA_SUBTABS.filter((tab) => auth.can(tab.minRole)))

const isInfraSection = computed(() =>
  INFRA_SUBTABS.some((tab) => route.path === tab.to || route.path.startsWith(`${tab.to}/`)),
)

const userDisplayName = computed(() => auth.user?.full_name || auth.user?.username || '值班用户')
const userInitial = computed(() => userDisplayName.value.slice(0, 1).toUpperCase())
const userRoleLabel = computed(() => {
  const role = auth.user?.role
  if (role === 'admin') return '系统管理员'
  if (role === 'operator') return '运维/审批人'
  return '只读观察者'
})

function isDomainActive(item: TopDomainItem): boolean {
  return item.matchPrefixes.some((prefix) => route.path === prefix || route.path.startsWith(`${prefix}/`))
}

function tierLabel(tier: string): string {
  const norm = (tier || '').toLowerCase()
  if (norm === 'tier1' || norm === 't1') return 'T1 核心'
  if (norm === 'tier2' || norm === 't2') return 'T2 重要'
  if (norm === 'tier3' || norm === 't3') return 'T3 一般'
  return tier || 'T2'
}

function openPermissionModal(tab: 'apply' | 'mine'): void {
  avatarMenuOpen.value = false
  permModalTab.value = tab
  permModalOpen.value = true
}

function openNotificationDrawer(): void {
  avatarMenuOpen.value = false
  notificationDrawerOpen.value = !notificationDrawerOpen.value
  if (notificationDrawerOpen.value) {
    void appContext.refreshNotifications()
  }
}

async function handleNotificationClick(item: NotificationItem): Promise<void> {
  if (!item.is_read) {
    await appContext.markRead(item.id)
  }
  notificationDrawerOpen.value = false
  const raw = (item.link_path || '').trim()
  if (!raw) return
  if (raw.includes('panel=permission-requests')) {
    openPermissionModal('mine')
    void router.push(raw)
    return
  }
  const collabMatch = /^\/collaborations\/(\d+)/.exec(raw)
  if (collabMatch) {
    void router.push({ path: '/monitor-collab', query: { tab: 'collab', collab: collabMatch[1] } })
    return
  }
  if (raw.startsWith('/collaborations')) {
    void router.push({ path: '/monitor-collab', query: { tab: 'collab' } })
    return
  }
  const runMatch = /^\/pipelines\/(?:runs\/)?(\d+)/.exec(raw)
  if (runMatch) {
    void router.push({ path: '/dev-release', query: { tab: 'pipeline', run: runMatch[1] } })
    return
  }
  if (raw.startsWith('/permissions')) {
    void router.push({ path: '/governance', query: { tab: 'approve' } })
    return
  }
  void router.push(raw)
}

async function handleLogout(): Promise<void> {
  avatarMenuOpen.value = false
  appContext.reset()
  await auth.logout()
  ui.notify('已安全退出平台', 'info')
  void router.push('/login')
}

function handlePasswordSaved(): void {
  changePwOpen.value = false
  appContext.reset()
  auth.clearSession()
  void router.push('/login')
}

function handleDocumentClick(event: MouseEvent): void {
  const target = event.target as Node | null
  if (avatarMenuOpen.value && avatarMenuRef.value && target && !avatarMenuRef.value.contains(target)) {
    avatarMenuOpen.value = false
  }
  if (switcherOpen.value && switcherRef.value && target && !switcherRef.value.contains(target)) {
    switcherOpen.value = false
  }
}

// Keep global KPIs and notifications fresh while visible and authenticated.
usePolling(() => {
  if (auth.isAuthenticated) void system.loadOverview()
}, 5000)
usePolling(() => {
  if (auth.isAuthenticated) void appContext.refreshNotifications()
}, 15000)

onMounted(() => {
  appContext.restoreContextFromQuery(route.query as Record<string, unknown> | undefined)
  void appContext.refreshApps()
  document.addEventListener('click', handleDocumentClick)
})

onBeforeUnmount(() => {
  document.removeEventListener('click', handleDocumentClick)
})

watch(
  () => [route.fullPath, route.query?.panel],
  ([, panel]) => {
    mobileRailOpen.value = false
    avatarMenuOpen.value = false
    if (panel === 'permission-requests') {
      permModalTab.value = 'mine'
      permModalOpen.value = true
    }
  },
  { immediate: true },
)
</script>

<template>
  <div class="flex min-h-screen flex-col bg-surface-canvas text-ink">
    <a
      href="#main-content"
      class="sr-only z-50 rounded-control bg-brand-600 px-3 py-2 text-xs font-medium text-white focus:not-sr-only focus:fixed focus:left-4 focus:top-4"
    >
      跳到主内容
    </a>

    <!-- Top Primary Navigation (52px) -->
    <header
      data-testid="top-primary-nav"
      class="sticky top-0 z-30 flex h-[var(--shell-header-height)] items-center justify-between gap-2 border-b border-line bg-surface px-3 shadow-card"
    >
      <div class="flex min-w-0 flex-1 items-center gap-1.5">
        <button
          type="button"
          class="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-control border border-line text-ink-muted hover:bg-surface-hover lg:hidden"
          aria-label="展开应用列表"
          @click="mobileRailOpen = !mobileRailOpen"
        >
          <Menu class="h-4 w-4" />
        </button>

        <!-- Brand Mark -->
        <RouterLink
          to="/dashboard"
          class="mr-1 flex shrink-0 items-center gap-2 rounded-control px-1 py-1 text-ink-strong"
        >
          <span
            class="flex h-7 w-7 items-center justify-center rounded-control bg-brand-600 font-mono text-xs font-bold text-white"
          >
            BL
          </span>
          <div class="hidden leading-tight 2xl:block">
            <div class="text-xs font-semibold tracking-tight text-ink-strong">银行研发运维平台</div>
            <div class="font-mono text-[10px] text-ink-subtle">BANK LEDGER PRO</div>
          </div>
        </RouterLink>

        <!-- 8 Core Functional Domains -->
        <nav aria-label="主功能导航" class="flex min-w-0 flex-1 items-center gap-0.5 overflow-x-auto">
          <RouterLink
            v-for="item in TOP_DOMAINS"
            :key="item.id"
            :to="item.to"
            class="flex shrink-0 items-center gap-1 rounded-control px-2 py-1.5 text-xs font-medium whitespace-nowrap transition-colors"
            :class="
              isDomainActive(item)
                ? 'bg-brand-600 text-white'
                : 'text-ink-muted hover:bg-surface-hover hover:text-ink-strong'
            "
          >
            <component :is="item.icon" class="h-3.5 w-3.5 shrink-0" />
            <span>{{ item.label }}</span>
          </RouterLink>
        </nav>
      </div>

      <!-- Top Right Controls -->
      <div class="flex shrink-0 items-center gap-1.5">
        <button
          type="button"
          data-testid="global-search-btn"
          class="inline-flex h-8 items-center gap-1 rounded-control border border-line bg-surface-raised px-2 text-xs text-ink-muted transition-colors hover:bg-surface-hover hover:text-ink-strong"
          aria-label="打开全局搜索 Ctrl+K"
          @click="paletteOpen = true"
        >
          <Search class="h-3.5 w-3.5" />
          <span class="hidden xl:inline">搜索</span>
          <kbd class="hidden rounded border border-line px-1 text-[10px] xl:inline">Ctrl+K</kbd>
        </button>

        <button
          type="button"
          data-testid="my-inbox-btn"
          class="inline-flex h-8 items-center gap-1 rounded-control border border-line bg-surface-raised px-2 text-xs text-ink-muted transition-colors hover:bg-surface-hover hover:text-ink-strong"
          aria-label="打开统一待办中心"
          @click="inboxOpen = true"
        >
          <Inbox class="h-3.5 w-3.5" />
          <span class="hidden lg:inline">待办</span>
          <span
            v-if="inboxUnread > 0"
            data-testid="my-inbox-badge"
            class="tabular-mono inline-flex min-w-[18px] items-center justify-center rounded-full bg-status-danger px-1 text-[10px] font-semibold text-white"
          >
            {{ inboxUnread > 99 ? '99+' : inboxUnread }}
          </span>
        </button>

        <div ref="switcherRef" class="relative hidden sm:block">
          <button
            type="button"
            data-testid="subsystem-switcher-btn"
            class="inline-flex h-8 items-center gap-1 rounded-control border border-line bg-surface-raised px-2 text-xs text-ink-muted transition-colors hover:bg-surface-hover hover:text-ink-strong"
            :aria-expanded="switcherOpen"
            @click.stop="switcherOpen = !switcherOpen"
          >
            <Grid class="h-3.5 w-3.5" />
            <span class="hidden lg:inline">子系统</span>
          </button>
          <div
            v-if="switcherOpen"
            data-testid="subsystem-switcher-menu"
            class="absolute right-0 mt-1.5 w-64 rounded-overlay border border-line bg-surface p-1.5 shadow-overlay"
          >
            <a
              v-for="sub in subsystems"
              :key="sub.key"
              :href="sub.contextUrl"
              class="flex items-center justify-between rounded-control px-2.5 py-2 text-xs text-ink hover:bg-surface-hover"
              @click="switcherOpen = false"
            >
              <span class="truncate font-medium">{{ sub.name }}</span>
              <span class="tabular-mono text-[10px] text-ink-subtle">{{ sub.code }}</span>
            </a>
          </div>
        </div>

        <!-- Governance Entry (Admin / Approver) -->
        <RouterLink
          v-if="canSeeGovernance"
          :to="GOVERNANCE_NAV.to"
          data-testid="governance-link"
          class="hidden items-center gap-1 rounded-control border px-2 py-1.5 text-xs font-medium whitespace-nowrap transition-colors md:inline-flex"
          :class="
            isDomainActive(GOVERNANCE_NAV)
              ? 'border-brand-600 bg-brand-50 text-brand-700 dark:bg-brand-950/60 dark:text-brand-300'
              : 'border-line bg-surface-raised text-ink-muted hover:bg-surface-hover hover:text-ink-strong'
          "
        >
          <component :is="GOVERNANCE_NAV.icon" class="h-3.5 w-3.5" />
          <span class="hidden xl:inline">{{ GOVERNANCE_NAV.label }}</span>
          <span class="xl:hidden">治理</span>
        </RouterLink>

        <!-- @ Notifications Badge -->
        <button
          type="button"
          data-testid="notification-trigger"
          class="relative inline-flex h-8 items-center gap-1 rounded-control border border-line bg-surface-raised px-2.5 text-xs text-ink-muted transition-colors hover:bg-surface-hover hover:text-ink-strong"
          aria-label="站内通知与 @ 提醒"
          @click="openNotificationDrawer"
        >
          <Bell class="h-3.5 w-3.5" />
          <span class="hidden sm:inline">@</span>
          <span
            v-if="appContext.unreadCount > 0"
            data-testid="notification-badge"
            class="tabular-mono inline-flex min-w-[18px] items-center justify-center rounded-full bg-status-danger px-1 text-[10px] font-semibold text-white"
          >
            {{ appContext.unreadCount > 99 ? '99+' : appContext.unreadCount }}
          </span>
        </button>

        <!-- Theme Switcher (Light / Dark) -->
        <button
          type="button"
          data-testid="theme-toggle"
          class="inline-flex h-8 w-8 items-center justify-center rounded-control border border-line bg-surface-raised text-ink-muted transition-colors hover:bg-surface-hover hover:text-ink-strong"
          :title="appContext.theme === 'light' ? '切换深色值班模式' : '切换金融浅色模式'"
          aria-label="切换浅色或深色主题"
          @click="appContext.toggleTheme()"
        >
          <Moon v-if="appContext.theme === 'light'" class="h-3.5 w-3.5" />
          <Sun v-else class="h-3.5 w-3.5" />
        </button>

        <!-- Top-right User Avatar Dropdown (ONLY entry for Permission Requests) -->
        <div ref="avatarMenuRef" class="relative">
          <button
            type="button"
            data-testid="user-avatar-trigger"
            class="flex h-8 items-center gap-1.5 rounded-control border border-line bg-surface-raised pl-1.5 pr-2 text-xs transition-colors hover:bg-surface-hover"
            :aria-expanded="avatarMenuOpen"
            aria-haspopup="menu"
            @click.stop="avatarMenuOpen = !avatarMenuOpen"
          >
            <span
              class="flex h-6 w-6 items-center justify-center rounded-full bg-brand-600 text-[11px] font-semibold text-white"
            >
              {{ userInitial }}
            </span>
            <span class="hidden max-w-[160px] truncate font-medium text-ink-strong sm:inline">
              {{ userDisplayName }}
            </span>
            <ChevronDown class="h-3.5 w-3.5 text-ink-subtle" />
          </button>

          <div
            v-if="avatarMenuOpen"
            data-testid="user-avatar-menu"
            role="menu"
            class="absolute right-0 mt-1.5 w-60 rounded-overlay border border-line bg-surface p-1.5 shadow-overlay"
          >
            <!-- User Identity Header -->
            <div class="border-b border-line px-2.5 py-2">
              <div class="flex items-center justify-between gap-2">
                <span class="truncate text-xs font-semibold text-ink-strong">{{ userDisplayName }}</span>
                <span class="shrink-0 rounded bg-surface-raised px-1.5 py-0.5 text-[10px] font-medium text-ink-brand">
                  {{ userRoleLabel }}
                </span>
              </div>
              <div class="tabular-mono mt-0.5 truncate text-[11px] text-ink-subtle">
                @{{ auth.user?.username || 'anonymous' }}
              </div>
            </div>

            <!-- Permission Request Entries -->
            <div class="py-1">
              <button
                type="button"
                role="menuitem"
                data-testid="menu-request-permission"
                class="flex w-full items-center gap-2 rounded-control px-2.5 py-2 text-left text-xs text-ink hover:bg-surface-hover"
                @click="openPermissionModal('apply')"
              >
                <KeyRound class="h-3.5 w-3.5 text-ink-brand" />
                <span>申请应用权限</span>
              </button>
              <button
                type="button"
                role="menuitem"
                data-testid="menu-my-requests"
                class="flex w-full items-center gap-2 rounded-control px-2.5 py-2 text-left text-xs text-ink hover:bg-surface-hover"
                @click="openPermissionModal('mine')"
              >
                <ClipboardList class="h-3.5 w-3.5 text-ink-brand" />
                <span>我的权限申请</span>
              </button>
            </div>

            <!-- Account Actions -->
            <div class="border-t border-line pt-1">
              <button
                type="button"
                role="menuitem"
                class="flex w-full items-center gap-2 rounded-control px-2.5 py-2 text-left text-xs text-ink-muted hover:bg-surface-hover hover:text-ink"
                @click="
                  () => {
                    avatarMenuOpen = false
                    changePwOpen = true
                  }
                "
              >
                <Lock class="h-3.5 w-3.5" />
                <span>修改密码</span>
              </button>
              <button
                type="button"
                role="menuitem"
                data-testid="menu-logout"
                class="flex w-full items-center gap-2 rounded-control px-2.5 py-2 text-left text-xs text-status-danger hover:bg-surface-hover"
                @click="handleLogout"
              >
                <LogOut class="h-3.5 w-3.5" />
                <span>退出登录</span>
              </button>
            </div>
          </div>
        </div>
      </div>
    </header>

    <!-- Body Shell: Left App Rail (240px) + Main Workspace -->
    <div class="relative flex min-h-0 flex-1">
      <div v-if="mobileRailOpen" class="fixed inset-0 z-20 bg-black/40 lg:hidden" @click="mobileRailOpen = false"></div>

      <!-- Left App Rail: STRICTLY Global View + Authorized Apps ONLY (no Add App / Request Permission buttons) -->
      <aside
        data-testid="left-app-rail"
        aria-label="左侧应用菜单"
        class="fixed bottom-0 left-0 top-[var(--shell-header-height)] z-20 flex w-[var(--shell-sidebar-width)] shrink-0 flex-col border-r border-line bg-surface-raised transition-transform lg:static lg:translate-x-0"
        :class="mobileRailOpen ? 'translate-x-0' : '-translate-x-full'"
      >
        <AppPicker mode="rail" />
      </aside>

      <!-- Main Workspace -->
      <div class="flex min-w-0 flex-1 flex-col">
        <!-- Context Bar (44px) -->
        <div
          data-testid="context-bar"
          class="flex min-h-[var(--shell-context-height)] flex-wrap items-center justify-between gap-2 border-b border-line bg-surface px-4 py-1.5 text-xs"
        >
          <div class="flex min-w-0 items-center gap-2">
            <template v-if="appContext.selectedApp">
              <span class="font-semibold text-ink-strong">{{ appContext.selectedApp.name }}</span>
              <span class="tabular-mono rounded bg-surface-raised px-1.5 py-0.5 text-[11px] text-ink-muted">
                {{ appContext.selectedApp.code }}
              </span>
              <span
                class="status-badge"
                :class="
                  appContext.selectedApp.tier === 'tier1'
                    ? 'status-badge-danger'
                    : appContext.selectedApp.tier === 'tier3'
                      ? 'status-badge-neutral'
                      : 'status-badge-info'
                "
              >
                {{ tierLabel(appContext.selectedApp.tier) }}
              </span>
              <span class="hidden items-center gap-2 text-ink-subtle lg:inline-flex">
                <span>Dev:{{ appContext.selectedApp.dev_owner || '未指派' }}</span>
                <span>QA:{{ appContext.selectedApp.qa_owner || '未指派' }}</span>
                <span
                  >Ops:{{ appContext.selectedApp.ops_owner || appContext.selectedApp.owner_username || '未指派' }}</span
                >
              </span>
            </template>
            <template v-else>
              <Globe class="h-3.5 w-3.5 text-ink-brand" />
              <span class="font-semibold text-ink-strong">全局视角</span>
              <span class="hidden text-ink-subtle sm:inline">
                已聚合全部 {{ appContext.authorizedApps.length }} 个授权业务系统
              </span>
            </template>

            <!-- Sub-navigation for Infrastructure (CMDB / Batch Ops / Web SSH) -->
            <div v-if="isInfraSection" class="ml-2 flex items-center gap-1 border-l border-line pl-3">
              <RouterLink
                v-for="tab in visibleInfraSubtabs"
                :key="tab.to"
                :to="tab.to"
                class="rounded-control px-2 py-1 text-[11px] font-medium transition-colors"
                :class="
                  route.path === tab.to
                    ? 'bg-brand-600 text-white'
                    : 'text-ink-muted hover:bg-surface-hover hover:text-ink-strong'
                "
              >
                {{ tab.label }}
              </RouterLink>
            </div>
          </div>

          <!-- Environment Quick Switcher -->
          <EnvSwitch :show-label="true" />
        </div>

        <!-- Page Content -->
        <main id="main-content" class="flex-1">
          <RouterView />
        </main>
      </div>
    </div>

    <!-- Notification Slide-over Drawer -->
    <div
      v-if="notificationDrawerOpen"
      class="fixed inset-0 z-40 flex justify-end bg-black/40"
      @click.self="notificationDrawerOpen = false"
    >
      <div
        data-testid="notification-drawer"
        class="flex h-full w-full max-w-md flex-col border-l border-line bg-surface shadow-overlay"
      >
        <div class="flex items-center justify-between border-b border-line px-4 py-3">
          <div class="flex items-center gap-2">
            <Bell class="h-4 w-4 text-ink-brand" />
            <h2 class="text-sm font-semibold text-ink-strong">站内消息与 @ 协同提醒</h2>
          </div>
          <div class="flex items-center gap-2">
            <button
              v-if="appContext.unreadCount > 0"
              type="button"
              class="inline-flex items-center gap-1 rounded-control border border-line px-2 py-1 text-[11px] text-ink-muted hover:bg-surface-hover"
              @click="appContext.markAllRead()"
            >
              <CheckCheck class="h-3 w-3" />
              <span>全部已读</span>
            </button>
            <button
              type="button"
              class="rounded-control p-1 text-ink-muted hover:bg-surface-hover"
              aria-label="关闭通知抽屉"
              @click="notificationDrawerOpen = false"
            >
              <X class="h-4 w-4" />
            </button>
          </div>
        </div>

        <div class="flex-1 overflow-y-auto divide-y divide-line">
          <div v-if="appContext.notifications.length === 0" class="px-4 py-12 text-center text-xs text-ink-subtle">
            暂无站内消息通知
          </div>
          <button
            v-for="item in appContext.notifications"
            :key="item.id"
            type="button"
            class="flex w-full flex-col gap-1 px-4 py-3 text-left transition-colors hover:bg-surface-hover"
            :class="item.is_read ? 'opacity-70' : 'bg-brand-50/40 dark:bg-brand-950/20'"
            @click="handleNotificationClick(item)"
          >
            <div class="flex items-start justify-between gap-2">
              <span class="text-xs font-medium text-ink-strong">{{ item.title }}</span>
              <span v-if="!item.is_read" class="mt-1 h-2 w-2 shrink-0 rounded-full bg-status-danger"></span>
            </div>
            <p class="line-clamp-2 text-[11px] text-ink-muted">{{ item.content }}</p>
            <span class="tabular-mono text-[10px] text-ink-subtle">{{ item.created_at }}</span>
          </button>
        </div>
      </div>
    </div>

    <!-- Modals -->
    <PermissionRequestModal
      v-if="permModalOpen"
      :initial-tab="permModalTab"
      @close="permModalOpen = false"
      @submitted="appContext.refreshApps()"
    />
    <ChangePasswordModal v-if="changePwOpen" @close="changePwOpen = false" @saved="handlePasswordSaved" />
    <MyInboxDrawer :open="inboxOpen" @close="inboxOpen = false" @unread-change="(c) => (inboxUnread = c)" />
    <GlobalCommandPalette v-model:open="paletteOpen" />
  </div>
</template>
