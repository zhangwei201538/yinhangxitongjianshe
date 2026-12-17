import { createRouter, createWebHistory, type RouteRecordRaw, type RouterHistory } from 'vue-router'
import { installBusinessSsoGuard } from '@/appBootstrap'

export const routes: RouteRecordRaw[] = [
  {
    path: '/',
    name: 'infra-home',
    component: () => import('@/views/InfraOpsView.vue'),
    meta: { label: '基础设施与运维中心' },
  },
  {
    path: '/cmdb',
    name: 'infra-cmdb',
    component: () => import('@/views/InfraOpsView.vue'),
    meta: { label: 'CMDB 资产台账' },
  },
  {
    path: '/batch',
    name: 'infra-batch',
    component: () => import('@/views/InfraOpsView.vue'),
    meta: { label: '批量运维' },
  },
  {
    path: '/ssh',
    name: 'infra-ssh',
    component: () => import('@/views/InfraOpsView.vue'),
    meta: { label: 'Web 终端' },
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
