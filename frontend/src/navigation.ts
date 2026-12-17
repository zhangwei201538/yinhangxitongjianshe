import type { Component } from 'vue'
import {
  Activity,
  BookOpen,
  Boxes,
  GitBranch,
  Layers,
  LayoutDashboard,
  Package,
  Server,
  ShieldCheck,
} from '@lucide/vue'
import type { Role } from '@/api/types'

export interface TopDomainItem {
  id: string
  label: string
  to: string
  icon: Component
  matchPrefixes: string[]
  minRole?: Role
}

export interface InfraSubtabItem {
  id: string
  label: string
  to: string
  minRole: Role
}

/**
 * Single source of truth for the 8 core top-level domains, Governance entry,
 * and Infrastructure sub-navigation. Consumed by AppLayout.vue and navigation tests.
 */
export const TOP_DOMAINS: TopDomainItem[] = [
  { id: 'dashboard', label: '总览', to: '/dashboard', icon: LayoutDashboard, matchPrefixes: ['/dashboard'] },
  { id: 'apps', label: '应用中心', to: '/apps', icon: Boxes, matchPrefixes: ['/apps'] },
  {
    id: 'dev-release',
    label: '研发发布',
    to: '/dev-release',
    icon: GitBranch,
    matchPrefixes: ['/dev-release', '/release-audit'],
  },
  { id: 'registries', label: '镜像仓库', to: '/registries', icon: Layers, matchPrefixes: ['/registries'] },
  {
    id: 'monitor-collab',
    label: '监控协同',
    to: '/monitor-collab',
    icon: Activity,
    matchPrefixes: ['/monitor-collab', '/observability', '/alerts'],
  },
  {
    id: 'infra',
    label: '基础设施',
    to: '/cmdb',
    icon: Server,
    matchPrefixes: ['/cmdb', '/ssh', '/batch'],
  },
  { id: 'wiki', label: '业务 Wiki', to: '/wiki', icon: BookOpen, matchPrefixes: ['/wiki'] },
  { id: 'packages', label: '软件制品库', to: '/packages', icon: Package, matchPrefixes: ['/packages'] },
]

export const GOVERNANCE_NAV: TopDomainItem = {
  id: 'governance',
  label: '安全与治理',
  to: '/governance',
  icon: ShieldCheck,
  matchPrefixes: ['/governance', '/users', '/audit'],
  minRole: 'operator',
}

export const INFRA_SUBTABS: InfraSubtabItem[] = [
  { id: 'cmdb', label: '基础设施 · CMDB', to: '/cmdb', minRole: 'viewer' },
  { id: 'batch', label: '批量自动化运维', to: '/batch', minRole: 'viewer' },
  { id: 'ssh', label: 'Web SSH 终端', to: '/ssh', minRole: 'operator' },
]

export function getNavMeta(id: string): { label: string; minRole?: Role } {
  const domain = TOP_DOMAINS.find((d) => d.id === id)
  if (domain) return { label: domain.label, minRole: domain.minRole }
  if (GOVERNANCE_NAV.id === id) return { label: GOVERNANCE_NAV.label, minRole: GOVERNANCE_NAV.minRole }
  const sub = INFRA_SUBTABS.find((t) => t.id === id)
  if (sub) return { label: sub.label, minRole: sub.minRole }
  return { label: id }
}
