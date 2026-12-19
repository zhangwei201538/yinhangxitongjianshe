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

export function generateErrorTraceId(): string {
  const raw = Math.random().toString(36).slice(2, 8).toUpperCase().padEnd(6, '0')
  return `ERR-${raw}`
}

export function installGlobalErrorHandlers(
  app: ReturnType<typeof createApp>,
  ui: ReturnType<typeof useUiStore>,
): () => void {
  let lastErrorKey = ''
  let lastErrorAt = 0
  let fallbackEl: HTMLDivElement | null = null

  const removeFallback = () => {
    if (fallbackEl && fallbackEl.parentNode) {
      fallbackEl.parentNode.removeChild(fallbackEl)
    }
    fallbackEl = null
  }

  const renderFallback = (traceId: string, source: string, message: string) => {
    if (typeof document === 'undefined' || !document.body) return
    removeFallback()
    const box = document.createElement('div')
    box.setAttribute('role', 'alert')
    box.setAttribute('data-testid', 'global-error-fallback')
    box.className = 'global-error-fallback'

    const title = document.createElement('div')
    title.className = 'global-error-title'
    title.textContent = `页面异常（追踪号：${traceId}）`

    const desc = document.createElement('div')
    desc.className = 'global-error-desc'
    desc.textContent = message || '发生未知错误，请复制排障信息或返回首页。'

    const actions = document.createElement('div')
    actions.className = 'global-error-actions'

    const copyBtn = document.createElement('button')
    copyBtn.type = 'button'
    copyBtn.textContent = '复制排障信息'
    copyBtn.className = 'global-error-btn'
    copyBtn.addEventListener('click', () => {
      const payload = `[${traceId}] source=${source} path=${window.location.pathname} message=${message}`
      if (navigator.clipboard?.writeText) {
        void navigator.clipboard.writeText(payload).catch(() => {})
      }
      ui.notify(`已复制排障信息（${traceId}）`, 'info')
    })

    const homeBtn = document.createElement('button')
    homeBtn.type = 'button'
    homeBtn.textContent = '返回首页'
    homeBtn.className = 'global-error-btn is-primary'
    homeBtn.addEventListener('click', () => {
      window.location.assign('/')
    })

    const closeBtn = document.createElement('button')
    closeBtn.type = 'button'
    closeBtn.textContent = '关闭'
    closeBtn.className = 'global-error-btn is-close'
    closeBtn.addEventListener('click', removeFallback)

    actions.append(copyBtn, homeBtn, closeBtn)
    box.append(title, desc, actions)
    document.body.appendChild(box)
    fallbackEl = box
  }

  const reportError = (source: string, err: unknown) => {
    const message = err instanceof Error ? err.message : String(err ?? '未知错误')
    const key = message || 'unknown'
    const now = Date.now()
    const traceId = generateErrorTraceId()
    console.error(`[${source}] [${traceId}]`, err)
    if (key === lastErrorKey && now - lastErrorAt < 2000) {
      return
    }
    lastErrorKey = key
    lastErrorAt = now
    ui.notify(`页面发生错误（${traceId}）：${message || '请刷新重试'}`, 'error')
    renderFallback(traceId, source, message)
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
    removeFallback()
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
