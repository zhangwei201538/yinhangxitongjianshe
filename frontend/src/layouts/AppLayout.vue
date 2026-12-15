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
import PermissionRequestModal from '@/components/PermissionRequestModal.vue'
import { usePolling } from '@/composables/usePolling'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import { useSystemStore } from '@/stores/system'
import { useUiStore } from '@/stores/ui'
import type { BankEnv, NotificationItem } from '@/api/bankPlatform'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const system = useSystemStore()
const ui = useUiStore()
const appContext = useAppContextStore()

const mobileRailOpen = ref(false)
const notificationDrawerOpen = ref(false)
const avatarMenuOpen = ref(false)
const changePwOpen = ref(false)
const permModalOpen = ref(false)
const permModalTab = ref<'apply' | 'mine'>('apply')
const appSearchKeyword = ref('')
const avatarMenuRef = ref<HTMLElement | null>(null)

interface TopDomainItem {
  id: string
  label: string
  to: string
  icon: unknown
  matchPrefixes: string[]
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
    matchPrefixes: ['/monitor-collab', '/observability', '/alerts', '/collaborations'],
  },
  {
    id: 'infra',
    label: '基础设施',
    to: '/cmdb',
    icon: Server,
    matchPrefixes: ['/cmdb', '/ssh', '/batch'],
  },
  { id: 'wiki', label: '业务 Wiki', to: '/wiki', icon: BookOpen, matchPrefixes: ['/wiki'] },
  { id: 'packages', label: '软件制品库', to: '/packages', icon: Package, matchPrefixes: ['/packages'] },
]

const INFRA_SUBTABS = [
  { label: 'CMDB 资产', to: '/cmdb' },
  { label: 'Web SSH 终端', to: '/ssh' },
  { label: '批量自动化运维', to: '/batch' },
]

const ENV_SWITCH_ITEMS: Array<{ value: BankEnv; label: string; activeClass: string }> = [
  { value: 'dev', label: 'DEV', activeClass: 'env-pill-dev' },
  { value: 'preprod', label: 'PREPROD', activeClass: 'env-pill-preprod' },
  { value: 'prod', label: 'PROD', activeClass: 'env-pill-prod' },
]

const canSeeGovernance = computed(() => auth.isAdmin || auth.isOperator)

const isInfraSection = computed(() =>
  ['/cmdb', '/ssh', '/batch'].some((prefix) => route.path.startsWith(prefix)),
)

const filteredApps = computed(() => {
  const kw = appSearchKeyword.value.trim().toLowerCase()
  if (!kw) return appContext.authorizedApps
  return appContext.authorizedApps.filter(
    (app) =>
      app.name.toLowerCase().includes(kw) ||
      app.code.toLowerCase().includes(kw) ||
      (app.department || '').toLowerCase().includes(kw),
  )
})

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
  if (item.link_path) {
    const target = item.link_path.startsWith('/collaborations') ? '/monitor-collab' : item.link_path
    void router.push(target)
  }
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
  if (!avatarMenuOpen.value) return
  const target = event.target as Node | null
  if (avatarMenuRef.value && target && !avatarMenuRef.value.contains(target)) {
    avatarMenuOpen.value = false
  }
}

// Keep global KPIs and notifications fresh while visible.
usePolling(() => system.loadOverview(), 5000)
usePolling(() => appContext.refreshNotifications(), 15000)

onMounted(() => {
  void appContext.refreshApps()
  document.addEventListener('click', handleDocumentClick)
})

onBeforeUnmount(() => {
  document.removeEventListener('click', handleDocumentClick)
})

watch(
  () => route.fullPath,
  () => {
    mobileRailOpen.value = false
    avatarMenuOpen.value = false
  },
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
      class="sticky top-0 z-30 flex h-[52px] items-center justify-between gap-2 border-b border-line bg-surface px-3 shadow-card"
    >
      <div class="flex min-w-0 items-center gap-2">
        <button
          type="button"
          class="inline-flex h-8 w-8 items-center justify-center rounded-control border border-line text-ink-muted hover:bg-surface-hover lg:hidden"
          aria-label="展开应用列表"
          @click="mobileRailOpen = !mobileRailOpen"
        >
          <Menu class="h-4 w-4" />
        </button>

        <!-- Brand Mark -->
        <RouterLink
          to="/dashboard"
          class="mr-2 flex shrink-0 items-center gap-2 rounded-control px-1.5 py-1 text-ink-strong"
        >
          <span
            class="flex h-7 w-7 items-center justify-center rounded-control bg-brand-600 font-mono text-xs font-bold text-white"
          >
            BL
          </span>
          <div class="hidden leading-tight xl:block">
            <div class="text-xs font-semibold tracking-tight text-ink-strong">银行研发运维平台</div>
            <div class="font-mono text-[10px] text-ink-subtle">BANK LEDGER PRO</div>
          </div>
        </RouterLink>

        <!-- 8 Core Functional Domains -->
        <nav aria-label="主功能导航" class="flex items-center gap-0.5 overflow-x-auto">
          <RouterLink
            v-for="item in TOP_DOMAINS"
            :key="item.id"
            :to="item.to"
            class="flex shrink-0 items-center gap-1.5 rounded-control px-2.5 py-1.5 text-xs font-medium transition-colors"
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
        <!-- Governance Entry (Admin / Approver) -->
        <RouterLink
          v-if="canSeeGovernance"
          to="/governance"
          data-testid="governance-link"
          class="hidden items-center gap-1 rounded-control border px-2.5 py-1.5 text-xs font-medium transition-colors md:inline-flex"
          :class="
            route.path.startsWith('/governance') || route.path.startsWith('/users') || route.path.startsWith('/audit')
              ? 'border-brand-600 bg-brand-50 text-brand-700 dark:bg-brand-950/60 dark:text-brand-300'
              : 'border-line bg-surface-raised text-ink-muted hover:bg-surface-hover hover:text-ink-strong'
          "
        >
          <ShieldCheck class="h-3.5 w-3.5" />
          <span>安全与治理</span>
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
            <span class="hidden max-w-[96px] truncate font-medium text-ink-strong sm:inline">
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
                <span
                  class="shrink-0 rounded bg-surface-raised px-1.5 py-0.5 text-[10px] font-medium text-ink-brand"
                >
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
                @click="avatarMenuOpen = false; changePwOpen = true"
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
      <div
        v-if="mobileRailOpen"
        class="fixed inset-0 z-20 bg-black/40 lg:hidden"
        @click="mobileRailOpen = false"
      ></div>

      <!-- Left App Rail: STRICTLY Global View + Authorized Apps ONLY (no Add App / Request Permission buttons) -->
      <aside
        data-testid="left-app-rail"
        aria-label="左侧应用菜单"
        class="fixed bottom-0 left-0 top-[52px] z-20 flex w-[240px] shrink-0 flex-col border-r border-line bg-surface-raised transition-transform lg:static lg:translate-x-0"
        :class="mobileRailOpen ? 'translate-x-0' : '-translate-x-full'"
      >
        <!-- App Filter Input -->
        <div class="border-b border-line p-2.5">
          <div class="relative">
            <Search class="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-subtle" />
            <input
              v-model="appSearchKeyword"
              type="search"
              data-testid="app-rail-search"
              placeholder="筛选应用名称 / 编码..."
              class="cyber-input w-full rounded-control py-1.5 pl-8 pr-2.5 text-xs"
            />
          </div>
        </div>

        <div class="flex-1 overflow-y-auto p-2">
          <!-- Fixed Top Item: Global View -->
          <button
            type="button"
            data-testid="app-rail-global"
            class="mb-2 flex w-full items-center gap-2 rounded-control border px-2.5 py-2 text-left text-xs font-medium transition-colors"
            :class="
              appContext.selectedAppId === null
                ? 'border-brand-600/30 bg-brand-600/10 text-ink-brand'
                : 'border-transparent text-ink hover:bg-surface-hover'
            "
            @click="appContext.selectApp(null)"
          >
            <Globe class="h-4 w-4 shrink-0" />
            <span class="truncate">全局视角</span>
            <span class="tabular-mono ml-auto text-[10px] text-ink-subtle">
              {{ appContext.authorizedApps.length }}
            </span>
          </button>

          <!-- Authorized Apps Section -->
          <div class="mb-1.5 flex items-center justify-between px-2 pt-1 text-[11px] font-medium text-ink-subtle">
            <span>我的授权应用</span>
            <span class="tabular-mono">{{ filteredApps.length }}</span>
          </div>

          <div v-if="appContext.loadingApps && appContext.authorizedApps.length === 0" class="px-2 py-4 text-center text-xs text-ink-subtle">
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
                @click="appContext.selectApp(app.id)"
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
      </aside>

      <!-- Main Workspace -->
      <div class="flex min-w-0 flex-1 flex-col">
        <!-- Context Bar (44px) -->
        <div
          data-testid="context-bar"
          class="flex min-h-[44px] flex-wrap items-center justify-between gap-2 border-b border-line bg-surface px-4 py-1.5 text-xs"
        >
          <div class="flex min-w-0 items-center gap-2">
            <template v-if="appContext.selectedApp">
              <span class="font-semibold text-ink-strong">{{ appContext.selectedApp.name }}</span>
              <span class="tabular-mono rounded bg-surface-raised px-1.5 py-0.5 text-[11px] text-ink-muted">
                {{ appContext.selectedApp.code }}
              </span>
              <span class="hidden text-ink-subtle sm:inline">
                负责人: {{ appContext.selectedApp.owner_username || '未指定' }}
              </span>
            </template>
            <template v-else>
              <Globe class="h-3.5 w-3.5 text-ink-brand" />
              <span class="font-semibold text-ink-strong">全局视角</span>
              <span class="hidden text-ink-subtle sm:inline">
                已聚合全部 {{ appContext.authorizedApps.length }} 个授权业务系统
              </span>
            </template>

            <!-- Sub-navigation for Infrastructure (CMDB / Web SSH / Batch Ops) -->
            <div v-if="isInfraSection" class="ml-2 flex items-center gap-1 border-l border-line pl-3">
              <RouterLink
                v-for="tab in INFRA_SUBTABS"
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
          <div class="flex items-center gap-1" role="group" aria-label="环境隔离切换">
            <span class="mr-1 hidden text-[11px] text-ink-subtle sm:inline">当前环境:</span>
            <button
              v-for="envItem in ENV_SWITCH_ITEMS"
              :key="envItem.value"
              type="button"
              :data-testid="`env-switch-${envItem.value}`"
              class="env-pill cursor-pointer transition-opacity"
              :class="
                appContext.selectedEnv === envItem.value
                  ? `${envItem.activeClass} font-semibold ring-1 ring-current`
                  : 'border-line bg-surface-raised text-ink-subtle opacity-75 hover:opacity-100'
              "
              @click="appContext.setEnv(envItem.value)"
            >
              {{ envItem.label }}
            </button>
          </div>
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
          <div
            v-if="appContext.notifications.length === 0"
            class="px-4 py-12 text-center text-xs text-ink-subtle"
          >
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
              <span
                v-if="!item.is_read"
                class="mt-1 h-2 w-2 shrink-0 rounded-full bg-status-danger"
              ></span>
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
  </div>
</template>
