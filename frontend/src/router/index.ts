import { createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import type { Role } from '@/api/types'
import { safeNextPath } from '@/utils/auth'

const routes: RouteRecordRaw[] = [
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
        meta: { label: '总览' },
      },
      {
        path: 'apps',
        name: 'apps',
        component: () => import('@/views/AppCenterView.vue'),
        meta: { label: '应用中心' },
      },
      {
        path: 'dev-release',
        name: 'dev-release',
        component: () => import('@/views/DevReleaseHubView.vue'),
        meta: { label: '研发发布' },
      },
      {
        path: 'registries',
        name: 'registries',
        component: () => import('@/views/ImageRegistryView.vue'),
        meta: { label: '镜像仓库' },
      },
      {
        path: 'monitor-collab',
        name: 'monitor-collab',
        component: () => import('@/views/MonitorCollabView.vue'),
        meta: { label: '监控协同' },
      },
      {
        path: 'cmdb',
        name: 'cmdb',
        component: () => import('@/views/CmdbView.vue'),
        meta: { label: '基础设施 · CMDB' },
      },
      {
        path: 'wiki',
        name: 'wiki',
        component: () => import('@/views/WikiView.vue'),
        meta: { label: '业务 Wiki' },
      },
      {
        path: 'packages',
        name: 'packages',
        component: () => import('@/views/SoftwarePackagesView.vue'),
        meta: { label: '软件制品库' },
      },
      {
        path: 'governance',
        name: 'governance',
        component: () => import('@/views/GovernanceView.vue'),
        meta: { label: '安全与治理', minRole: 'operator' as Role },
      },

      // ---- Legacy & Infrastructure Sub-routes (Backward Compatible) ----
      {
        path: 'observability',
        name: 'observability',
        component: () => import('@/views/ObservabilityView.vue'),
        meta: { label: '指标与实时日志' },
      },
      {
        path: 'alerts',
        name: 'alerts',
        component: () => import('@/views/AlertsView.vue'),
        meta: { label: '告警规则中心' },
      },
      {
        path: 'batch',
        name: 'batch',
        component: () => import('@/views/BatchView.vue'),
        meta: { label: '批量自动化运维' },
      },
      {
        path: 'ssh',
        name: 'ssh',
        component: () => import('@/views/SshView.vue'),
        meta: { label: 'Web SSH 终端', minRole: 'operator' as Role },
      },
      {
        path: 'audit',
        name: 'audit',
        component: () => import('@/views/AuditView.vue'),
        meta: { label: '安全日志审计' },
      },
      {
        path: 'users',
        name: 'users',
        component: () => import('@/views/UsersView.vue'),
        meta: { label: '用户与权限管理', minRole: 'admin' as Role },
      },
      {
        path: 'release-audit/pipelines',
        name: 'release-pipelines',
        component: () => import('@/views/ReleasePipelinesView.vue'),
        meta: { label: '发布流水线' },
      },
      {
        path: 'release-audit/standard-pipelines',
        name: 'release-standard-pipelines',
        component: () => import('@/views/ReleaseStandardPipelinesView.vue'),
        meta: { label: '标准化流水线' },
      },
      {
        path: 'release-audit/batch-deploy',
        name: 'release-batch-deploy',
        component: () => import('@/views/ReleaseBatchDeployView.vue'),
        meta: { label: '批量机部署' },
      },
      {
        path: 'release-audit/assets',
        name: 'release-assets',
        component: () => import('@/views/ReleaseAssetsView.vue'),
        meta: { label: '发布环境资产' },
      },
      {
        path: 'release-audit/audit',
        name: 'release-audit',
        component: () => import('@/views/ReleaseAuditView.vue'),
        meta: { label: '发布审核' },
      },
      {
        path: 'release-audit/history',
        name: 'release-history',
        component: () => import('@/views/ReleaseHistoryView.vue'),
        meta: { label: '审核记录' },
      },
      {
        path: 'release-audit/knowledge',
        name: 'release-knowledge',
        component: () => import('@/views/ReleaseKnowledgeView.vue'),
        meta: { label: '发布规范库' },
      },
      {
        path: 'release-audit/settings',
        name: 'release-settings',
        component: () => import('@/views/ReleaseSettingsView.vue'),
        meta: { label: '审核设置', minRole: 'admin' as Role },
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
