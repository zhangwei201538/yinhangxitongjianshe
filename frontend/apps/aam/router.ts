import { createRouter, createWebHistory, type RouteRecordRaw, type RouterHistory } from 'vue-router'
import { installAamGuard } from '@/appBootstrap'
import type { Role } from '@/api/types'

export const routes: RouteRecordRaw[] = [
  {
    path: '/login',
    name: 'login',
    component: () => import('@/views/LoginView.vue'),
    meta: { public: true, label: 'AAM 控制台登录' },
  },
  {
    path: '/',
    name: 'aam-home',
    component: () => import('@/views/subsystems/AamPortalView.vue'),
    meta: { label: 'AAM 统一身份与认证中心' },
  },
  {
    path: '/permissions',
    name: 'aam-permissions',
    component: () => import('@/views/subsystems/AamPortalView.vue'),
    meta: { label: '权限申请审批与我的授权' },
  },
  {
    path: '/users',
    name: 'aam-users',
    component: () => import('@/views/subsystems/AamPortalView.vue'),
    meta: { label: '行员用户管理', minRole: 'admin' as Role },
  },
  { path: '/:pathMatch(.*)*', redirect: '/' },
]

export function createAppRouter(history: RouterHistory = createWebHistory()) {
  const router = createRouter({
    history,
    routes,
    scrollBehavior: () => ({ top: 0 }),
  })
  installAamGuard(router)
  return router
}

export default createAppRouter()
