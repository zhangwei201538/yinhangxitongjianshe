import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import {
  listMyApps,
  listNotifications,
  markAllNotificationsRead,
  markNotificationRead,
  type BankApplication,
  type BankEnv,
  type NotificationItem,
} from '@/api/bankPlatform'
import { parseContextFromQuery } from '@/config/subsystems'

export type BankTheme = 'light' | 'dark'
export type BankEnvScope = 'all' | BankEnv

const THEME_STORAGE_KEY = 'bank-ops-theme'
const ENV_STORAGE_KEY = 'bank-ops-selected-env'
const APP_STORAGE_KEY = 'bank-ops-selected-app-id'

function readStoredTheme(): BankTheme {
  try {
    const raw = localStorage.getItem(THEME_STORAGE_KEY)
    if (raw === 'dark' || raw === 'light') return raw
  } catch {
    // Storage may be unavailable in restricted/private mode.
  }
  return 'light'
}

function readStoredEnv(): BankEnvScope {
  try {
    const raw = localStorage.getItem(ENV_STORAGE_KEY)
    if (raw === 'all' || raw === 'dev' || raw === 'preprod' || raw === 'prod') return raw
  } catch {
    // Ignore storage read failure.
  }
  return 'all'
}

function readStoredAppId(): number | null {
  try {
    const raw = localStorage.getItem(APP_STORAGE_KEY)
    if (!raw || raw === 'null') return null
    const parsed = Number(raw)
    return Number.isInteger(parsed) && parsed > 0 ? parsed : null
  } catch {
    return null
  }
}

function applyThemeToDocument(next: BankTheme): void {
  if (typeof document === 'undefined') return
  const root = document.documentElement
  root.setAttribute('data-theme', next)
  if (next === 'dark') {
    root.classList.add('dark')
  } else {
    root.classList.remove('dark')
  }
}

export const useAppContextStore = defineStore('appContext', () => {
  const selectedAppId = ref<number | null>(readStoredAppId())
  const selectedEnv = ref<BankEnvScope>(readStoredEnv())
  const authorizedApps = ref<BankApplication[]>([])
  const unreadCount = ref(0)
  const notifications = ref<NotificationItem[]>([])
  const theme = ref<BankTheme>(readStoredTheme())
  const loadingApps = ref(false)
  const loadingNotifications = ref(false)
  const pendingAppCode = ref<string | null>(null)

  applyThemeToDocument(theme.value)

  const selectedApp = computed<BankApplication | null>(() => {
    if (selectedAppId.value === null) return null
    return authorizedApps.value.find((app) => app.id === selectedAppId.value) ?? null
  })

  function selectApp(id: number | null): void {
    selectedAppId.value = id
    try {
      localStorage.setItem(APP_STORAGE_KEY, id === null ? 'null' : String(id))
    } catch {
      // Non-fatal
    }
  }

  function setEnv(env: BankEnvScope): void {
    selectedEnv.value = env
    try {
      localStorage.setItem(ENV_STORAGE_KEY, env)
    } catch {
      // Non-fatal
    }
  }

  function setTheme(next: BankTheme): void {
    theme.value = next
    applyThemeToDocument(next)
    try {
      localStorage.setItem(THEME_STORAGE_KEY, next)
    } catch {
      // Non-fatal
    }
  }

  function toggleTheme(): void {
    setTheme(theme.value === 'light' ? 'dark' : 'light')
  }

  function applyPendingAppCode(): void {
    if (!pendingAppCode.value) return
    const needle = pendingAppCode.value.toLowerCase()
    const match = authorizedApps.value.find(
      (app) => app.code.toLowerCase() === needle || String(app.id) === pendingAppCode.value,
    )
    if (match) {
      selectApp(match.id)
      pendingAppCode.value = null
    }
  }

  function restoreContextFromQuery(query: Record<string, unknown> | undefined | null): void {
    const parsed = parseContextFromQuery(query)
    if (parsed.env) {
      setEnv(parsed.env)
    }
    if (parsed.appCode) {
      pendingAppCode.value = parsed.appCode
      if (authorizedApps.value.length > 0) {
        applyPendingAppCode()
      }
    }
  }

  async function refreshApps(): Promise<void> {
    loadingApps.value = true
    try {
      const list = await listMyApps()
      authorizedApps.value = Array.isArray(list) ? list : []
      if (pendingAppCode.value) {
        applyPendingAppCode()
      }
      if (selectedAppId.value !== null && !authorizedApps.value.some((app) => app.id === selectedAppId.value)) {
        selectApp(null)
      }
    } catch {
      // Keep previous list on transient network error
    } finally {
      loadingApps.value = false
    }
  }

  async function refreshNotifications(): Promise<void> {
    loadingNotifications.value = true
    try {
      const res = await listNotifications({ limit: 30 })
      unreadCount.value = Number(res.unread_count ?? 0)
      notifications.value = Array.isArray(res.items) ? res.items : []
    } catch {
      // Keep existing notification state on transient error
    } finally {
      loadingNotifications.value = false
    }
  }

  async function markRead(notifId: number): Promise<void> {
    try {
      await markNotificationRead(notifId)
      const target = notifications.value.find((item) => item.id === notifId)
      if (target && !target.is_read) {
        target.is_read = true
        unreadCount.value = Math.max(0, unreadCount.value - 1)
      }
    } catch {
      // Non-fatal
    }
  }

  async function markAllRead(): Promise<void> {
    try {
      await markAllNotificationsRead()
      notifications.value = notifications.value.map((item) => ({ ...item, is_read: true }))
      unreadCount.value = 0
    } catch {
      // Non-fatal
    }
  }

  function reset(): void {
    selectApp(null)
    setEnv('all')
    authorizedApps.value = []
    unreadCount.value = 0
    notifications.value = []
  }

  return {
    selectedAppId,
    selectedEnv,
    authorizedApps,
    unreadCount,
    notifications,
    theme,
    loadingApps,
    loadingNotifications,
    selectedApp,
    selectApp,
    setEnv,
    setTheme,
    toggleTheme,
    restoreContextFromQuery,
    refreshApps,
    refreshNotifications,
    markRead,
    markAllRead,
    reset,
  }
})
