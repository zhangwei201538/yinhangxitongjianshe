import { createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router'
import { getNavMeta } from '@/navigation'
import { useAuthStore } from '@/stores/auth'
import type { Role } from '@/api/types'
import { safeNextPath } from '@/utils/auth'

export const routes: RouteRecordRaw[] = [
  {
    path: '/login',
    name: 'login',
    component: () => import('@/views/LoginView.vue'),
    meta: { public: true, label: '登录' },
  },
  {
    path: '/',
    component: () => import('@/layouts/AppLayout.vue'),
    children: [
      { path: '', redirect: '/dashboard' },
      // ---- 8 Core Bank Unified Platform Domains + Governance ----
      {
        path: 'dashboard',
        name: 'dashboard',
        component: () => import('@/views/DashboardView.vue'),
        meta: getNavMeta('dashboard'),
      },
      {
        path: 'apps',
        name: 'apps',
        component: () => import('@/views/AppCenterView.vue'),
        meta: getNavMeta('apps'),
      },
      {
        path: 'dev-release',
        name: 'dev-release',
        component: () => import('@/views/DevReleaseHubView.vue'),
        meta: getNavMeta('dev-release'),
      },
      {
        path: 'registries',
        name: 'registries',
        component: () => import('@/views/ImageRegistryView.vue'),
        meta: getNavMeta('registries'),
      },
      {
        path: 'monitor-collab',
        name: 'monitor-collab',
        component: () => import('@/views/MonitorCollabView.vue'),
        meta: getNavMeta('monitor-collab'),
      },
      {
        path: 'cmdb',
        name: 'cmdb',
        component: () => import('@/views/CmdbView.vue'),
        meta: getNavMeta('cmdb'),
      },
      {
        path: 'batch',
        name: 'batch',
        component: () => import('@/views/BatchView.vue'),
        meta: getNavMeta('batch'),
      },
      {
        path: 'ssh',
        name: 'ssh',
        component: () => import('@/views/SshView.vue'),
        meta: getNavMeta('ssh'),
      },
      {
        path: 'wiki',
        name: 'wiki',
        component: () => import('@/views/WikiView.vue'),
        meta: getNavMeta('wiki'),
      },
      {
        path: 'packages',
        name: 'packages',
        component: () => import('@/views/SoftwarePackagesView.vue'),
        meta: getNavMeta('packages'),
      },
      {
        path: 'governance',
        name: 'governance',
        component: () => import('@/views/GovernanceView.vue'),
        meta: getNavMeta('governance'),
      },

      // ---- Legacy Route Redirects (Consolidated into Unified 8 Domains + Governance) ----
      {
        path: 'observability',
        name: 'observability',
        redirect: (to) => ({ path: '/monitor-collab', query: { ...to.query, tab: 'observability' } }),
      },
      {
        path: 'alerts',
        name: 'alerts',
        redirect: (to) => ({ path: '/monitor-collab', query: { ...to.query, tab: 'alerts' } }),
      },
      {
        path: 'audit',
        name: 'audit',
        meta: { minRole: 'operator' as Role },
        redirect: (to) => ({ path: '/governance', query: { ...to.query, tab: 'audit' } }),
      },
      {
        path: 'users',
        name: 'users',
        meta: { minRole: 'admin' as Role },
        redirect: (to) => ({ path: '/governance', query: { ...to.query, tab: 'users' } }),
      },
      {
        path: 'release-audit/pipelines',
        name: 'release-pipelines',
        redirect: (to) => ({ path: '/dev-release', query: { ...to.query, tab: 'legacy', legacy: 'pipelines' } }),
      },
      {
        path: 'release-audit/standard-pipelines',
        name: 'release-standard-pipelines',
        redirect: (to) => ({ path: '/dev-release', query: { ...to.query, tab: 'legacy', legacy: 'standard' } }),
      },
      {
        path: 'release-audit/batch-deploy',
        name: 'release-batch-deploy',
        redirect: (to) => ({ path: '/dev-release', query: { ...to.query, tab: 'legacy', legacy: 'batch' } }),
      },
      {
        path: 'release-audit/assets',
        name: 'release-assets',
        redirect: (to) => ({ path: '/dev-release', query: { ...to.query, tab: 'legacy', legacy: 'assets' } }),
      },
      {
        path: 'release-audit/audit',
        name: 'release-audit',
        redirect: (to) => ({ path: '/dev-release', query: { ...to.query, tab: 'diff', mode: 'ai-audit' } }),
      },
      {
        path: 'release-audit/history',
        name: 'release-history',
        redirect: (to) => ({ path: '/dev-release', query: { ...to.query, tab: 'records', mode: 'audits' } }),
      },
      {
        path: 'release-audit/knowledge',
        name: 'release-knowledge',
        redirect: (to) => ({ path: '/dev-release', query: { ...to.query, tab: 'diff', mode: 'knowledge' } }),
      },
      {
        path: 'release-audit/settings',
        name: 'release-settings',
        meta: { minRole: 'admin' as Role },
        redirect: (to) => ({ path: '/governance', query: { ...to.query, tab: 'settings' } }),
      },
    ],
  },
  { path: '/:pathMatch(.*)*', redirect: '/dashboard' },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
  scrollBehavior: () => ({ top: 0 }),
})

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
    return { path: '/dashboard' }
  }
  return true
})

export default router
