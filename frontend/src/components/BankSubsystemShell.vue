<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { Inbox, Search, ShieldCheck } from '@lucide/vue'
import ChangePasswordModal from '@/components/ChangePasswordModal.vue'
import GlobalCommandPalette from '@/components/GlobalCommandPalette.vue'
import MyInboxDrawer from '@/components/MyInboxDrawer.vue'
import BankSubsystemSwitcher from '@/components/shell/BankSubsystemSwitcher.vue'
import BankUserMenu from '@/components/shell/BankUserMenu.vue'
import {
  buildSubsystemUrlWithContext,
  getSubsystemList,
  getSubsystemUrl,
  resolveSubsystemKey,
  type SubsystemKey,
} from '@/config/subsystems'
import { useInboxUnread } from '@/composables/useInboxUnread'
import { confirmLeaveIfActiveSsh } from '@/composables/useSshSessionGuard'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'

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
const ui = useUiStore()
const inboxOpen = ref(false)
const paletteOpen = ref(false)
const changePasswordOpen = ref(false)
const {
  unreadCount: inboxUnread,
  p1UnclaimedCount: inboxP1Unclaimed,
  setUnreadCount: setInboxUnread,
  setP1UnclaimedCount: setInboxP1Unclaimed,
} = useInboxUnread()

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

onMounted(() => {
  appContext.restoreContextFromQuery(router?.currentRoute?.value?.query as Record<string, unknown> | undefined)
})

const displayName = computed(() => auth.user?.full_name || auth.user?.username || '行员')
const userInitial = computed(() => displayName.value.slice(0, 1).toUpperCase())
const roleLabel = computed(() => {
  const r = auth.user?.role || 'viewer'
  if (r === 'admin') return '安全/平台管理员'
  if (r === 'operator') return '运维/质量岗'
  return '只读观察员'
})

async function handleSwitcherNavigate(item: { key: SubsystemKey; contextUrl: string }, event: MouseEvent) {
  if (activeSubsystem.value === item.key) return
  event.preventDefault()
  const ok = await confirmLeaveIfActiveSsh((opts) => ui.confirmDialog(opts))
  if (ok) {
    window.location.assign(item.contextUrl)
  }
}

async function handleLogout() {
  await auth.logout()
  appContext.reset()
  if (auth.aamEnabled || activeSubsystem.value === 'aam') {
    const aamBase = getSubsystemUrl('aam')
    const redirectUri = encodeURIComponent(`${window.location.origin}/`)
    window.location.assign(`${aamBase}/oauth/logout?post_logout_redirect_uri=${redirectUri}`)
    return
  }
  window.location.assign(getSubsystemUrl('aam', '/login'))
}

async function handlePasswordSaved() {
  changePasswordOpen.value = false
  await handleLogout()
}

function goAamSsoLogin() {
  const next = encodeURIComponent(`${window.location.pathname}${window.location.search}`)
  window.location.assign(`/api/v1/auth/aam/login?next=${next}`)
}
</script>

<template>
  <div class="bank-subsystem-shell">
    <div class="bank-corner-brand">
      <span class="bank-brand-mark" aria-hidden="true">{{ brandMark }}</span>
      <div class="bank-brand-copy">
        <span class="bank-brand-name">{{ systemName }}</span>
        <span class="bank-brand-sub">{{ systemCode }} · 行内受控域</span>
      </div>
    </div>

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

        <BankSubsystemSwitcher
          :subsystems="subsystems"
          :active-subsystem="activeSubsystem"
          @navigate="handleSwitcherNavigate"
        />

        <span class="bank-aam-pill">
          <ShieldCheck :size="14" />
          <span>AAM OIDC/PKCE</span>
        </span>

        <BankUserMenu
          :display-name="displayName"
          :user-initial="userInitial"
          :username="auth.user?.username || 'guest'"
          :role="auth.user?.role || 'viewer'"
          :role-label="roleLabel"
          :show-aam-login="auth.aamEnabled && activeSubsystem !== 'aam'"
          @aam-login="goAamSsoLogin"
          @change-password="changePasswordOpen = true"
          @logout="handleLogout"
        />
      </div>
    </header>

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
    <ChangePasswordModal v-if="changePasswordOpen" @close="changePasswordOpen = false" @saved="handlePasswordSaved" />
  </div>
</template>

<style scoped src="@/styles/bankSubsystemShell.css"></style>
