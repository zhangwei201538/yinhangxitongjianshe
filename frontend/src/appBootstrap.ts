import { createApp, type Component } from 'vue'
import { createPinia } from 'pinia'
import { isNavigationFailure, NavigationFailureType, type Router } from 'vue-router'
import { ApiError, setAuthExpiredHandler } from '@/api/client'
import type { RoleRequirement } from '@/api/types'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'
import { safeNextPath } from '@/utils/auth'
import '@/styles/main.css'
import '@/styles/bank-ops.css'

export function redirectToAamLogin(nextFullPath = '/'): void {
  const next = encodeURIComponent(nextFullPath || '/')
  window.location.assign(`/api/v1/auth/aam/login?next=${next}`)
}

export function installAamGuard(router: Router): void {
  router.beforeEach((to) => {
    const auth = useAuthStore()
    if (to.meta.public) {
      if (auth.isAuthenticated && to.name === 'login') {
        return { path: safeNextPath(to.query.next) }
      }
      return true
    }
    if (!auth.isAuthenticated) {
      return { path: '/login', query: { next: to.fullPath } }
    }
    const minimum = to.meta.minRole as RoleRequirement | undefined
    if (minimum && !auth.can(minimum)) {
      return { path: '/' }
    }
    return true
  })
}

export function installBusinessSsoGuard(router: Router): void {
  router.beforeEach((to) => {
    const auth = useAuthStore()
    if (!auth.isAuthenticated) {
      redirectToAamLogin(to.fullPath || '/')
      return false
    }
    const minimum = to.meta.minRole as RoleRequirement | undefined
    if (minimum && !auth.can(minimum)) {
      return { path: '/' }
    }
    return true
  })
}

export interface MountSubsystemAppOptions {
  rootComponent: Component
  router: Router
  isAam?: boolean
  mountTarget?: string
}

const BENIGN_ERROR_PATTERNS = [
  /ResizeObserver loop limit exceeded/i,
  /ResizeObserver loop completed with undelivered notifications/i,
  /ResizeObserver loop/i,
]

export function isBenignBrowserError(err: unknown): boolean {
  const message = err instanceof Error ? err.message : typeof err === 'string' ? err : ''
  if (!message) return false
  return BENIGN_ERROR_PATTERNS.some((pattern) => pattern.test(message))
}

export function generateErrorTraceId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `LOC-${crypto.randomUUID().slice(0, 8).toUpperCase()}`
  }
  const bytes = new Uint8Array(4)
  if (typeof crypto !== 'undefined' && typeof crypto.getRandomValues === 'function') {
    crypto.getRandomValues(bytes)
    return `LOC-${Array.from(bytes, (b) => b.toString(16).padStart(2, '0'))
      .join('')
      .toUpperCase()}`
  }
  return `LOC-${Date.now().toString(36).slice(-6).toUpperCase()}`
}

export function installGlobalErrorHandlers(
  app: ReturnType<typeof createApp>,
  ui: ReturnType<typeof useUiStore>,
): () => void {
  let lastErrorKey = ''
  let lastErrorAt = 0

  const reportError = (source: string, err: unknown) => {
    if (isBenignBrowserError(err)) {
      return
    }
    const message = err instanceof Error ? err.message : String(err ?? '未知错误')
    const backendCorrelationId = err instanceof ApiError && err.correlationId ? err.correlationId : ''
    const isBackendId = Boolean(backendCorrelationId)
    const key = `${message || 'unknown'}:${backendCorrelationId}`
    const now = Date.now()
    if (key === lastErrorKey && now - lastErrorAt < 2000) {
      return
    }
    const traceId = backendCorrelationId || generateErrorTraceId()
    console.error(`[${source}] [${traceId}]`, err)
    lastErrorKey = key
    lastErrorAt = now
    const idLabel = isBackendId ? `追踪号：${traceId}` : `本地追踪号：${traceId}`
    ui.notify(`页面发生错误（${idLabel}）：${message || '请刷新重试'}`, 'error')
    ui.showErrorFallback({
      traceId,
      isBackendId,
      source,
      message,
      path: typeof window !== 'undefined' ? window.location.pathname : '/',
    })
  }

  app.config.errorHandler = (err, _instance, info) => {
    reportError(`vue:${info || 'render'}`, err)
  }

  const onWindowError = (event: ErrorEvent) => {
    const candidate = event.error ?? event.message
    if (isBenignBrowserError(candidate) || isBenignBrowserError(event.message)) {
      return
    }
    reportError('window:error', candidate)
  }

  const onUnhandledRejection = (event: PromiseRejectionEvent) => {
    if (isBenignBrowserError(event.reason)) {
      return
    }
    reportError('window:unhandledrejection', event.reason)
  }

  window.addEventListener('error', onWindowError)
  window.addEventListener('unhandledrejection', onUnhandledRejection)

  return () => {
    window.removeEventListener('error', onWindowError)
    window.removeEventListener('unhandledrejection', onUnhandledRejection)
    ui.dismissErrorFallback()
  }
}

export async function mountSubsystemApp(options: MountSubsystemAppOptions): Promise<ReturnType<typeof createApp>> {
  const app = createApp(options.rootComponent)
  app.use(createPinia())

  const auth = useAuthStore()
  const ui = useUiStore()
  installGlobalErrorHandlers(app, ui)

  setAuthExpiredHandler(() => {
    if (!auth.isAuthenticated) return
    auth.clearSession()
    ui.notify('登录状态已失效，请重新登录', 'error')
    const current = options.router.currentRoute.value
    if (options.isAam) {
      if (current.path !== '/login') {
        void options.router.push({ path: '/login', query: { next: current.fullPath } })
      }
    } else {
      redirectToAamLogin(current.fullPath || '/')
    }
  })

  const [, sessionExpired] = await Promise.all([auth.fetchDemoConfig(), auth.bootstrap()])
  if (sessionExpired) {
    ui.notify('登录状态已过期，请重新登录', 'error')
  }
  app.use(options.router)
  try {
    await options.router.isReady()
  } catch (err) {
    // Expected when installBusinessSsoGuard aborts initial navigation to hand off to AAM OIDC login.
    if (!isNavigationFailure(err, NavigationFailureType.aborted)) {
      throw err
    }
    return app
  }
  app.mount(options.mountTarget ?? '#app')
  return app
}
