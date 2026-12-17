import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import router from './router'
import { setAuthExpiredHandler } from './api/client'
import { useAuthStore } from './stores/auth'
import { useUiStore } from './stores/ui'
import { prefetchBundles } from './utils/prefetch'
import './styles/main.css'
import './styles/bank-ops.css'

const app = createApp(App)
app.use(createPinia())

const auth = useAuthStore()
const ui = useUiStore()

setAuthExpiredHandler(() => {
  if (!auth.isAuthenticated) return
  auth.clearSession()
  ui.notify('登录状态已失效，请重新登录', 'error')
  const current = router.currentRoute.value
  if (current.path !== '/login') {
    void router.push({ path: '/login', query: { next: current.fullPath } })
  }
})

async function start(): Promise<void> {
  // Independent requests: parallelize so the first paint pays one round trip.
  const [, sessionExpired] = await Promise.all([auth.fetchDemoConfig(), auth.bootstrap()])
  if (sessionExpired) {
    // The router guard is about to send the user to /login; explain the loss
    // of their previous page instead of redirecting silently.
    ui.notify('登录状态已过期，请重新登录', 'error')
  }
  app.use(router)
  await router.isReady()
  app.mount('#app')

  // Logged-out visitors sit on the login page while the dashboard chunks are
  // idle; warm them after mount, off the critical path. Literal dynamic imports
  // let Vite preload the dashboard's static deps (including the chart chunk).
  prefetchBundles({
    shouldPrefetch: () => !auth.isAuthenticated && router.currentRoute.value.path === '/login',
    loaders: [() => import('@/layouts/AppLayout.vue'), () => import('@/views/DashboardView.vue')],
  })
}

void start()
