import type { Component } from 'vue'
import {
  Activity,
  BellRing,
  BookOpenText,
  Boxes,
  ClipboardCheck,
  FileCheck2,
  Layers,
  Radio,
  Rocket,
  Server,
  ShieldCheck,
  SlidersHorizontal,
  Terminal,
  Users,
  Workflow,
} from '@lucide/vue'
import type { Role } from '@/api/types'

export interface NavItem {
  id: string
  label: string
  to: string
  icon: Component
  minRole: Role
  group: 'ops' | 'release'
}

export const NAV_ITEMS: NavItem[] = [
  { id: 'dashboard', label: '全局监控大屏', to: '/dashboard', icon: Activity, minRole: 'viewer', group: 'ops' },
  { id: 'cmdb', label: '集群资产 CMDB', to: '/cmdb', icon: Server, minRole: 'viewer', group: 'ops' },
  { id: 'observability', label: '指标与实时日志', to: '/observability', icon: Radio, minRole: 'viewer', group: 'ops' },
  { id: 'alerts', label: '告警规则中心', to: '/alerts', icon: BellRing, minRole: 'viewer', group: 'ops' },
  { id: 'batch', label: '批量自动化运维', to: '/batch', icon: Terminal, minRole: 'viewer', group: 'ops' },
  { id: 'ssh', label: 'Web SSH 终端', to: '/ssh', icon: Terminal, minRole: 'operator', group: 'ops' },
  { id: 'audit', label: '安全日志审计', to: '/audit', icon: ShieldCheck, minRole: 'viewer', group: 'ops' },
  { id: 'users', label: '用户与权限管理', to: '/users', icon: Users, minRole: 'admin', group: 'ops' },
  { id: 'release-pipelines', label: '发布流水线', to: '/release-audit/pipelines', icon: Rocket, minRole: 'viewer', group: 'release' },
  { id: 'release-standard-pipelines', label: '标准化流水线', to: '/release-audit/standard-pipelines', icon: Workflow, minRole: 'viewer', group: 'release' },
  { id: 'release-batch-deploy', label: '批量机部署', to: '/release-audit/batch-deploy', icon: Layers, minRole: 'viewer', group: 'release' },
  { id: 'release-assets', label: '发布环境资产', to: '/release-audit/assets', icon: Boxes, minRole: 'viewer', group: 'release' },
  { id: 'release-audit', label: '发布审核', to: '/release-audit/audit', icon: FileCheck2, minRole: 'viewer', group: 'release' },
  { id: 'release-history', label: '审核记录', to: '/release-audit/history', icon: ClipboardCheck, minRole: 'viewer', group: 'release' },
  { id: 'release-knowledge', label: '发布规范库', to: '/release-audit/knowledge', icon: BookOpenText, minRole: 'viewer', group: 'release' },
  { id: 'release-settings', label: '审核设置', to: '/release-audit/settings', icon: SlidersHorizontal, minRole: 'admin', group: 'release' },
]
