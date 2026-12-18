import { createApp, type Component } from 'vue'
import { createPinia } from 'pinia'
import type { Router } from 'vue-router'
import { setAuthExpiredHandler } from '@/api/client'
import type { Role } from '@/api/types'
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
    const minimum = to.meta.minRole as Role | undefined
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
    const minimum = to.meta.minRole as Role | undefined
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

export function installGlobalErrorHandlers(
  app: ReturnType<typeof createApp>,
  ui: ReturnType<typeof useUiStore>,
): () => void {
  let lastErrorKey = ''
  let lastErrorAt = 0

  const reportError = (source: string, err: unknown) => {
    const message = err instanceof Error ? err.message : String(err ?? '未知错误')
    const key = message || 'unknown'
    const now = Date.now()
    console.error(`[${source}]`, err)
    if (key === lastErrorKey && now - lastErrorAt < 2000) {
      return
    }
    lastErrorKey = key
    lastErrorAt = now
    ui.notify(`页面发生错误：${message || '请刷新重试'}`, 'error')
  }

  app.config.errorHandler = (err, _instance, info) => {
    reportError(`vue:${info || 'render'}`, err)
  }

  const onWindowError = (event: ErrorEvent) => {
    reportError('window:error', event.error ?? event.message)
  }

  const onUnhandledRejection = (event: PromiseRejectionEvent) => {
    reportError('window:unhandledrejection', event.reason)
  }

  window.addEventListener('error', onWindowError)
  window.addEventListener('unhandledrejection', onUnhandledRejection)

  return () => {
    window.removeEventListener('error', onWindowError)
    window.removeEventListener('unhandledrejection', onUnhandledRejection)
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
  await options.router.isReady()
  app.mount(options.mountTarget ?? '#app')
  return app
}
