<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import ChangePasswordModal from '@/components/ChangePasswordModal.vue'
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
import { confirmLeaveIfActiveSsh } from '@/composables/useSshSessionGuard'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'

export interface BankTabItem {
  id: string
  label: string
  badge?: string | number
}

export interface BankSidebarItem {
  id: string | number
  name: string
  code?: string
  meta?: string
  count?: string | number
}

const props = defineProps<{
  systemCode: string
  systemName: string
  systemEn: string
  systemTag: string
  tabs: BankTabItem[]
  activeTab: string
  sidebarLabel: string
  sidebarItems: BankSidebarItem[]
  activeSidebarId?: string | number
  sideNoteTitle?: string
  sideNote?: string
  sideFootLines?: string[]
  currentSubsystem?: SubsystemKey
}>()

const emit = defineEmits<{
  (e: 'update:activeTab', id: string): void
  (e: 'select-sidebar', id: string | number): void
}>()

const router = useRouter()
const auth = useAuthStore()
const appContext = useAppContextStore()
const ui = useUiStore()
const menuOpen = ref(false)
const switcherOpen = ref(false)
const inboxOpen = ref(false)
const {
  unreadCount: inboxUnread,
  p1UnclaimedCount: inboxP1Unclaimed,
  setUnreadCount: setInboxUnread,
  setP1UnclaimedCount: setInboxP1Unclaimed,
} = useInboxUnread()
const paletteOpen = ref(false)
const changePasswordOpen = ref(false)
const accountWrap = ref<HTMLElement | null>(null)
const switcherWrap = ref<HTMLElement | null>(null)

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

const displayName = computed(() => auth.user?.full_name || auth.user?.username || '行员')
const userInitial = computed(() => displayName.value.slice(0, 1).toUpperCase())
const roleLabel = computed(() => {
  const role = auth.user?.role
  if (role === 'admin') return '安全管理员'
  if (role === 'operator') return '运维操作员'
  return '只读观察员'
})
const aamHref = computed(() => {
  const next = router.currentRoute.value.fullPath || '/'
  return `/api/v1/auth/aam/login?next=${encodeURIComponent(next)}`
})

function onDocumentClick(event: MouseEvent) {
  const target = event.target as Node
  if (accountWrap.value && !accountWrap.value.contains(target)) menuOpen.value = false
  if (switcherWrap.value && !switcherWrap.value.contains(target)) switcherOpen.value = false
}
onMounted(() => {
  appContext.restoreContextFromQuery(router?.currentRoute?.value?.query as Record<string, unknown> | undefined)
  document.addEventListener('click', onDocumentClick)
})
onBeforeUnmount(() => document.removeEventListener('click', onDocumentClick))

async function handleSwitcherNavigate(targetUrl: string, isCurrent: boolean, event: MouseEvent) {
  switcherOpen.value = false
  if (isCurrent) return
  event.preventDefault()
  const ok = await confirmLeaveIfActiveSsh((opts) => ui.confirmDialog(opts))
  if (ok) {
    window.location.assign(targetUrl)
  }
}

function openChangePassword() {
  menuOpen.value = false
  changePasswordOpen.value = true
}

async function handlePasswordSaved() {
  changePasswordOpen.value = false
  await handleLogout()
}

async function handleLogout() {
  menuOpen.value = false
  await auth.logout()
  appContext.reset()
  if (auth.aamEnabled) {
    const aamBase = getSubsystemUrl('aam')
    const redirectUri = encodeURIComponent(`${window.location.origin}/`)
    window.location.assign(`${aamBase}/oauth/logout?post_logout_redirect_uri=${redirectUri}`)
    return
  }
  window.location.assign(getSubsystemUrl('aam', '/login'))
}
</script>

<template>
  <div class="bank-ops" :data-system="props.systemCode">
    <header class="bank-top">
      <div class="bank-brand">
        <strong>{{ props.systemName }}</strong>
        <small>{{ props.systemEn }}</small>
        <span>{{ props.systemTag }}</span>
      </div>
      <nav class="bank-tabs" aria-label="一级功能导航">
        <button
          v-for="tab in props.tabs"
          :key="tab.id"
          type="button"
          class="bank-tab"
          :class="{ 'is-active': props.activeTab === tab.id }"
          :aria-current="props.activeTab === tab.id ? 'page' : undefined"
          @click="emit('update:activeTab', tab.id)"
        >
          <span>{{ tab.label }}</span>
          <span v-if="tab.badge !== undefined && tab.badge !== ''" class="bank-tab-count">{{ tab.badge }}</span>
        </button>
      </nav>
      <div class="bank-top-actions-ops">
        <button
          type="button"
          class="bank-switcher-btn"
          aria-label="打开全局搜索 Ctrl+K"
          data-testid="global-search-btn"
          @click="paletteOpen = true"
        >
          <span>搜索</span>
          <kbd class="bank-kbd-hint-ops">Ctrl+K</kbd>
        </button>
        <button
          type="button"
          class="bank-switcher-btn"
          :class="{ 'is-p1-alert': inboxP1Unclaimed > 0 }"
          aria-label="打开统一待办中心"
          data-testid="my-inbox-btn"
          @click="inboxOpen = true"
        >
          <span>待办</span>
          <span
            v-if="inboxP1Unclaimed > 0"
            class="bank-p1-pill"
            data-testid="my-inbox-p1-alert"
            :title="`有 ${inboxP1Unclaimed} 个 P1 故障待认领`"
          >
            P1×{{ inboxP1Unclaimed }}
          </span>
          <span v-if="inboxUnread > 0" class="bank-tab-count" data-testid="my-inbox-badge">{{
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
            <span>子系统切换</span>
            <span class="bank-caret" aria-hidden="true">▼</span>
          </button>
          <div v-if="switcherOpen" class="bank-switcher-popover" data-testid="subsystem-switcher-menu">
            <a
              v-for="sub in subsystems"
              :key="sub.key"
              :href="sub.contextUrl"
              class="bank-switcher-link"
              :class="{ 'is-current': activeSubsystem === sub.key }"
              :aria-current="activeSubsystem === sub.key ? 'true' : undefined"
              @click="handleSwitcherNavigate(sub.contextUrl, activeSubsystem === sub.key, $event)"
            >
              <span class="bank-switcher-main">
                <strong>{{ sub.name }}</strong>
                <small>{{ sub.code }}</small>
              </span>
              <span v-if="activeSubsystem === sub.key" class="bank-switcher-badge">当前</span>
            </a>
          </div>
        </div>

        <div ref="accountWrap" class="bank-account">
          <button
            type="button"
            class="bank-account-btn"
            :aria-expanded="menuOpen"
            aria-haspopup="menu"
            data-testid="bank-account-btn"
            @click="menuOpen = !menuOpen"
          >
            <span class="bank-avatar" aria-hidden="true">{{ userInitial }}</span>
            <span class="bank-acct-text">
              <span class="bank-acct-name">{{ displayName }}</span>
              <span class="bank-acct-role">{{ roleLabel }} · {{ auth.user?.username || '—' }}</span>
            </span>
            <span class="bank-caret" aria-hidden="true">▼</span>
          </button>
          <div v-if="menuOpen" class="bank-account-menu" role="menu" aria-label="行员账号菜单">
            <div class="bank-menu-head">
              <b>{{ displayName }} · {{ auth.user?.username || '—' }}</b>
              {{ auth.user?.email || '行内统一身份账号' }} · {{ roleLabel }}
            </div>
            <a
              v-if="auth.aamEnabled"
              class="bank-menu-item"
              :href="aamHref"
              role="menuitem"
              data-testid="bank-aam-login"
              >AAM 统一身份重新认证</a
            >
            <button
              type="button"
              class="bank-menu-item"
              role="menuitem"
              data-testid="bank-account-change-password"
              @click="openChangePassword"
            >
              修改密码
            </button>
            <button type="button" class="bank-menu-item" role="menuitem" @click="handleLogout">退出登录</button>
          </div>
        </div>
      </div>
    </header>

    <aside class="bank-side" aria-label="业务切换">
      <div class="bank-side-label">[ {{ props.sidebarLabel }} ]</div>
      <div class="bank-side-list">
        <button
          v-for="item in props.sidebarItems"
          :key="item.id"
          type="button"
          class="bank-side-item"
          :class="{ 'is-active': String(props.activeSidebarId) === String(item.id) }"
          :aria-pressed="String(props.activeSidebarId) === String(item.id)"
          @click="emit('select-sidebar', item.id)"
        >
          <span>
            <span class="bank-side-name">{{ item.name }}</span>
            <span class="bank-side-code">{{ item.code || item.meta || '' }}</span>
          </span>
          <span v-if="item.count !== undefined" class="bank-side-count">{{ item.count }}</span>
        </button>
      </div>
      <div v-if="props.sideNote" class="bank-side-note">
        <b>{{ props.sideNoteTitle || '操作须知' }}</b>
        {{ props.sideNote }}
      </div>
      <div v-if="props.sideFootLines?.length" class="bank-side-foot">
        <strong>{{ props.sideFootLines[0] }}</strong>
        <span v-for="line in props.sideFootLines.slice(1)" :key="line" class="bank-sf-line">{{ line }}</span>
      </div>
    </aside>

    <main class="bank-work">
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

<style scoped>
.bank-top-actions-ops {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: none;
  flex-wrap: wrap;
}

.bank-kbd-hint-ops {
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

.bank-switcher-btn.is-p1-alert {
  border-color: #b91c1c;
  background: #fef2f2;
  color: #991b1b;
}

.bank-p1-pill {
  background: #b91c1c;
  color: #ffffff;
  border-radius: 999px;
  padding: 0 5px;
  font-size: 10px;
  font-weight: 800;
  line-height: 16px;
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
}

.bank-switcher-main strong {
  font-size: 12px;
  font-weight: 700;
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

@media (max-width: 767px) {
  .bank-top-actions-ops {
    max-width: 100%;
    gap: 4px;
  }
  .bank-kbd-hint-ops {
    display: none;
  }
}
</style>
