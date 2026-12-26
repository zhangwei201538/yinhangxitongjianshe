import { createRouter, createWebHistory, type RouteRecordRaw, type RouterHistory } from 'vue-router'
import { installBusinessSsoGuard } from '@/appBootstrap'

export const routes: RouteRecordRaw[] = [
  {
    path: '/',
    name: 'itsm-home',
    component: () => import('@/views/subsystems/ItsmServiceHubView.vue'),
    meta: { label: 'ITSM 服务管理中心' },
  },
  { path: '/:pathMatch(.*)*', redirect: '/' },
]

export function createAppRouter(history: RouterHistory = createWebHistory()) {
  const router = createRouter({
    history,
    routes,
    scrollBehavior: () => ({ top: 0 }),
  })
  installBusinessSsoGuard(router)
  return router
}

export default createAppRouter()
