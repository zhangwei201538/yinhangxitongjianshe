import { createRouter, createWebHistory, type RouteRecordRaw, type RouterHistory } from 'vue-router'
import { installBusinessSsoGuard } from '@/appBootstrap'

export const routes: RouteRecordRaw[] = [
  {
    path: '/',
    name: 'dev-release-home',
    component: () => import('@/views/subsystems/DevReleaseHubSubsystemView.vue'),
    meta: { label: '应用与研发交付中心' },
  },
  {
    path: '/apps',
    name: 'dev-release-apps',
    component: () => import('@/views/subsystems/DevReleaseHubSubsystemView.vue'),
    meta: { label: '应用中心' },
  },
  {
    path: '/dev-release',
    name: 'dev-release-workbench',
    component: () => import('@/views/subsystems/DevReleaseHubSubsystemView.vue'),
    meta: { label: '研发发布工作台' },
  },
  {
    path: '/registries',
    name: 'dev-release-registries',
    component: () => import('@/views/subsystems/DevReleaseHubSubsystemView.vue'),
    meta: { label: '镜像仓库晋级' },
  },
  {
    path: '/packages',
    name: 'dev-release-packages',
    component: () => import('@/views/subsystems/DevReleaseHubSubsystemView.vue'),
    meta: { label: '软件制品库' },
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
