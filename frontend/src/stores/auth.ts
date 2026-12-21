import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { api, refreshSession, setAccessToken, setSessionListener } from '@/api/client'
import { runExclusiveRefresh } from '@/api/refreshCoordinator'
import { useCmdbStore } from '@/stores/cmdb'
import { useAppContextStore } from '@/stores/appContext'
import { useCapabilitiesStore } from '@/stores/capabilities'
import { useSystemStore } from '@/stores/system'
import type { AuthConfig, LoginResponse, Role, User } from '@/api/types'

const ROLE_LEVEL: Record<Role, number> = { viewer: 1, operator: 2, admin: 3 }
const SESSION_HINT_KEY = 'aether-ops-had-session'

function readSessionHint(): boolean {
  try {
    return sessionStorage.getItem(SESSION_HINT_KEY) === '1'
  } catch {
    return false
  }
}

function clearSessionHint(): void {
  try {
    sessionStorage.removeItem(SESSION_HINT_KEY)
  } catch {
    // Storage may be unavailable (private mode); the hint is only cosmetic.
  }
}

export const useAuthStore = defineStore('auth', () => {
  const user = ref<User | null>(null)
  const passwordChangeRequired = ref(false)
  const passwordChangeReason = ref<string | null>(null)
  const demoMode = ref(false)
  const aamEnabled = ref(false)
  const aamRequired = ref(false)
  const aamProviderName = ref('AAM')
  const localLoginEnabled = ref(true)
  const initialized = ref(false)

  const isAuthenticated = computed(() => user.value !== null)
  const roleLevel = computed(() => (user.value ? (ROLE_LEVEL[user.value.role] ?? 0) : 0))
  const isOperator = computed(() => roleLevel.value >= ROLE_LEVEL.operator)
  const isAdmin = computed(() => roleLevel.value >= ROLE_LEVEL.admin)
  const triadRole = computed(() => {
    const explicit = user.value?.triad_role
    if (explicit) return explicit
    if (user.value?.role === 'admin') return 'sys_admin'
    if (user.value?.role === 'operator') return 'operator'
    return 'viewer'
  })
  const isAuditor = computed(() => triadRole.value === 'auditor')
  const isSecAdmin = computed(() => triadRole.value === 'sec_admin')
  const canAccessAuditWorkbench = computed(() => isAdmin.value || isAuditor.value || isSecAdmin.value)

  function can(minimum: Role): boolean {
    return roleLevel.value >= (ROLE_LEVEL[minimum] ?? 99)
  }

  function applySession(data: LoginResponse): void {
    setAccessToken(data.access_token)
    user.value = data.user
    passwordChangeRequired.value = Boolean(data.password_change_required)
    passwordChangeReason.value = data.password_change_reason ?? null
    try {
      sessionStorage.setItem(SESSION_HINT_KEY, '1')
    } catch {
      // Non-fatal: only used to explain an expiry on the next page load.
    }
  }

  setSessionListener((nextUser) => {
    user.value = nextUser
  })

  async function fetchDemoConfig(): Promise<void> {
    try {
      const config = await api.get<AuthConfig>('/auth/config', { autoRefresh: false })
      demoMode.value = Boolean(config.demo_mode)
      aamEnabled.value = Boolean(config.aam_enabled)
      aamRequired.value = Boolean(config.aam_required)
      aamProviderName.value = config.aam_provider_name || 'AAM'
      localLoginEnabled.value = config.local_login_enabled !== false
    } catch {
      demoMode.value = false
      aamEnabled.value = false
      aamRequired.value = false
      aamProviderName.value = 'AAM'
      localLoginEnabled.value = true
    }
  }

  async function login(username: string, password: string, otp?: string): Promise<User> {
    return runExclusiveRefresh(async () => {
      const payload: { username: string; password: string; otp?: string } = { username, password }
      if (otp && otp.trim()) payload.otp = otp.trim()
      const data = await api.post<LoginResponse>('/auth/login', payload, { autoRefresh: false })
      applySession(data)
      return data.user
    })
  }

  /** Restore the session from the HttpOnly refresh cookie (used on page load).
   *
   * Returns true when a previously valid session could not be restored (the
   * refresh cookie is gone/expired), so the caller can explain why it lands on
   * the login page instead of silently dropping the current page.
   */
  async function bootstrap(): Promise<boolean> {
    const hadSession = readSessionHint()
    const data = await refreshSession()
    if (data) {
      applySession(data)
      initialized.value = true
      return false
    }
    clearSession()
    initialized.value = true
    return hadSession
  }

  function clearSession(): void {
    setAccessToken('')
    user.value = null
    passwordChangeRequired.value = false
    passwordChangeReason.value = null
    clearSessionHint()
    // Drop per-user caches so switching accounts cannot leak the previous user's data.
    useAppContextStore().reset()
    useCapabilitiesStore().reset()
    useCmdbStore().reset()
    useSystemStore().reset()
  }

  async function logout(): Promise<void> {
    user.value = null
    try {
      await api.post('/auth/logout', {}, { autoRefresh: false })
    } catch {
      // Local logout must still succeed when the network/server is unavailable.
    } finally {
      clearSession()
    }
  }

  return {
    user,
    passwordChangeRequired,
    passwordChangeReason,
    demoMode,
    aamEnabled,
    aamRequired,
    aamProviderName,
    localLoginEnabled,
    initialized,
    isAuthenticated,
    roleLevel,
    isOperator,
    isAdmin,
    triadRole,
    isAuditor,
    isSecAdmin,
    canAccessAuditWorkbench,
    can,
    fetchDemoConfig,
    login,
    bootstrap,
    clearSession,
    logout,
  }
})
