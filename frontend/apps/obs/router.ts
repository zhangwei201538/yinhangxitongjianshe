import { createRouter, createWebHistory, type RouteRecordRaw, type RouterHistory } from 'vue-router'
import { installBusinessSsoGuard } from '@/appBootstrap'

export const routes: RouteRecordRaw[] = [
  {
    path: '/',
    name: 'obs-home',
    component: () => import('@/views/ObservabilityCollabView.vue'),
    meta: { label: '可观测性与协同中心' },
  },
  {
    path: '/dashboard',
    name: 'obs-dashboard',
    component: () => import('@/views/ObservabilityCollabView.vue'),
    meta: { label: '运营总览' },
  },
  {
    path: '/monitor-collab',
    name: 'obs-monitor-collab',
    component: () => import('@/views/ObservabilityCollabView.vue'),
    meta: { label: '监控协同' },
  },
  {
    path: '/observability',
    name: 'obs-observability',
    component: () => import('@/views/ObservabilityCollabView.vue'),
    meta: { label: '可观测性' },
  },
  {
    path: '/alerts',
    name: 'obs-alerts',
    component: () => import('@/views/ObservabilityCollabView.vue'),
    meta: { label: '告警中心' },
  },
  {
    path: '/wiki',
    name: 'obs-wiki',
    component: () => import('@/views/ObservabilityCollabView.vue'),
    meta: { label: '业务 Wiki' },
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
