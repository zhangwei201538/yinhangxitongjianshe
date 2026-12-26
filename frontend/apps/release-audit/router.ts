import { createRouter, createWebHistory, type RouteRecordRaw, type RouterHistory } from 'vue-router'
import { installBusinessSsoGuard } from '@/appBootstrap'
import type { RoleRequirement } from '@/api/types'

export const routes: RouteRecordRaw[] = [
  {
    path: '/',
    name: 'release-audit-home',
    component: () => import('@/views/subsystems/ReleaseAuditSubsystemView.vue'),
    meta: { label: '发布审核与合规中心' },
  },
  {
    path: '/audit',
    name: 'release-audit-logs',
    component: () => import('@/views/subsystems/ReleaseAuditSubsystemView.vue'),
    meta: { label: '全局审计日志', minRole: 'auditor' as RoleRequirement },
  },
  {
    path: '/settings',
    name: 'release-audit-settings',
    component: () => import('@/views/subsystems/ReleaseAuditSubsystemView.vue'),
    meta: { label: '发布审核设置', minRole: 'admin' as RoleRequirement },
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
